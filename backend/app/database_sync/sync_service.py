"""Encrypted GitHub database snapshot synchronization.

All persistent records are periodically (and on critical events) serialized,
encrypted with AES-256-GCM, and committed to the GitHub repository under
database/*.enc. Keys never leave Railway environment variables.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import orjson
from github import Github, GithubException, InputGitTreeElement
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.encryption import AESGCMEncryptor, EncryptionError, get_encryptor
from app.core.logging import get_logger
from app.models import (
    AutomationJob,
    AutomationSettings,
    Coupon,
    CouponRedemption,
    DeliveryLog,
    GeneratedLink,
    MediaRecord,
    Payment,
    Plan,
    Referral,
    SourcePost,
    Subscription,
    SystemLog,
    TelegramAccount,
    TelegramChannel,
    User,
)

logger = get_logger(__name__)

# Mapping of logical table name -> model class for snapshot export/import
TABLE_MODELS = {
    "users": User,
    "plans": Plan,
    "subscriptions": Subscription,
    "payments": Payment,
    "telegram_accounts": TelegramAccount,
    "telegram_channels": TelegramChannel,
    "source_posts": SourcePost,
    "generated_links": GeneratedLink,
    "media_records": MediaRecord,
    "referrals": Referral,
    "coupons": Coupon,
    "coupon_redemptions": CouponRedemption,
    "automation_settings": AutomationSettings,
    "automation_jobs": AutomationJob,
    "delivery_logs": DeliveryLog,
    "system_logs": SystemLog,
}

# Files that must exist in database/
REQUIRED_ENC_FILES = [
    "users.enc",
    "subscriptions.enc",
    "payments.enc",
    "telegram_accounts.enc",
    "telegram_channels.enc",
    "source_posts.enc",
    "extracted_links.enc",  # legacy / alias for generated
    "generated_links.enc",
    "media_records.enc",
    "referrals.enc",
    "coupons.enc",
    "automation_settings.enc",
    "delivery_logs.enc",
    "system_logs.enc",
    "database_manifest.enc",
]


class DatabaseSyncService:
    """Handles encrypted snapshot creation, GitHub push, and restore."""

    def __init__(self):
        self.settings = get_settings()
        self.encryptor = get_encryptor()
        self._github: Optional[Github] = None
        self._lock = asyncio.Lock()
        self._last_sync_version: int = 0
        self._last_sync_at: Optional[datetime] = None

    @property
    def github(self) -> Github:
        if self._github is None:
            if not self.settings.github_token:
                raise RuntimeError("GITHUB_TOKEN is not configured")
            self._github = Github(self.settings.github_token)
        return self._github

    def _repo(self):
        return self.github.get_repo(
            f"{self.settings.github_repo_owner}/{self.settings.github_repo_name}"
        )

    async def _serialize_table(self, session: AsyncSession, model) -> List[Dict[str, Any]]:
        """Dump all rows of a table to a list of dicts (JSON-serializable)."""
        result = await session.execute(select(model))
        rows = result.scalars().all()
        out = []
        for row in rows:
            data = {}
            for col in model.__table__.columns:
                val = getattr(row, col.name)
                if isinstance(val, datetime):
                    val = val.isoformat()
                elif hasattr(val, "__float__") and not isinstance(val, (int, float, bool)):
                    # Decimal
                    val = float(val)
                data[col.name] = val
            out.append(data)
        return out

    def _encrypt_payload(self, data: Any, table_name: str) -> bytes:
        """Encrypt a JSON-serializable payload. associated_data binds table name."""
        plaintext = orjson.dumps(data)
        return self.encryptor.encrypt(plaintext, associated_data=table_name.encode("utf-8"))

    def _decrypt_payload(self, blob: bytes, table_name: str) -> Any:
        plaintext = self.encryptor.decrypt(blob, associated_data=table_name.encode("utf-8"))
        return orjson.loads(plaintext)

    async def create_snapshot(self, session: AsyncSession) -> Dict[str, bytes]:
        """Create encrypted blobs for every table + manifest."""
        snapshot: Dict[str, bytes] = {}
        version = int(time.time())
        counts: Dict[str, int] = {}

        for name, model in TABLE_MODELS.items():
            rows = await self._serialize_table(session, model)
            counts[name] = len(rows)
            snapshot[f"{name}.enc"] = self._encrypt_payload(rows, name)

        # Legacy alias
        if "generated_links.enc" in snapshot:
            snapshot["extracted_links.enc"] = snapshot["generated_links.enc"]

        manifest = {
            "version": version,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "app_version": "1.0.0",
            "table_counts": counts,
            "checksum": self._compute_checksum(snapshot),
        }
        snapshot["database_manifest.enc"] = self._encrypt_payload(manifest, "database_manifest")

        logger.info(
            "snapshot_created",
            version=version,
            tables=len(counts),
            total_rows=sum(counts.values()),
        )
        return snapshot

    def _compute_checksum(self, snapshot: Dict[str, bytes]) -> str:
        h = hashlib.sha256()
        for name in sorted(snapshot.keys()):
            if name == "database_manifest.enc":
                continue
            h.update(name.encode())
            h.update(snapshot[name])
        return h.hexdigest()

    async def push_snapshot_to_github(
        self, snapshot: Dict[str, bytes], message: Optional[str] = None
    ) -> str:
        """Atomically commit all .enc files to the database/ folder."""
        async with self._lock:
            repo = self._repo()
            branch = self.settings.github_branch
            path_prefix = self.settings.github_database_path.rstrip("/")

            # Get current commit SHA of the branch
            ref = repo.get_git_ref(f"heads/{branch}")
            base_sha = ref.object.sha
            base_commit = repo.get_git_commit(base_sha)
            base_tree = base_commit.tree

            elements: List[InputGitTreeElement] = []
            for filename, content in snapshot.items():
                # GitHub Contents API wants base64 for binary
                b64 = base64.b64encode(content).decode("ascii")
                blob = repo.create_git_blob(b64, "base64")
                elements.append(
                    InputGitTreeElement(
                        path=f"{path_prefix}/{filename}",
                        mode="100644",
                        type="blob",
                        sha=blob.sha,
                    )
                )

            new_tree = repo.create_git_tree(elements, base_tree)
            commit_msg = message or f"Encrypted DB snapshot v{int(time.time())}"
            new_commit = repo.create_git_commit(commit_msg, new_tree, [base_commit])
            ref.edit(new_commit.sha)

            self._last_sync_version = int(time.time())
            self._last_sync_at = datetime.now(timezone.utc)

            logger.info(
                "github_snapshot_pushed",
                commit=new_commit.sha[:12],
                files=len(snapshot),
            )
            return new_commit.sha

    async def sync_now(self, session: AsyncSession, reason: str = "scheduled") -> str:
        """Full create + push cycle."""
        snapshot = await self.create_snapshot(session)
        sha = await self.push_snapshot_to_github(
            snapshot, message=f"DB sync ({reason}) @ {datetime.now(timezone.utc).isoformat()}"
        )
        return sha

    async def download_snapshot(self) -> Dict[str, bytes]:
        """Download current encrypted files from GitHub."""
        repo = self._repo()
        path_prefix = self.settings.github_database_path.rstrip("/")
        contents = repo.get_contents(path_prefix, ref=self.settings.github_branch)

        snapshot: Dict[str, bytes] = {}
        if not isinstance(contents, list):
            contents = [contents]

        for item in contents:
            if item.name.endswith(".enc") and item.type == "file":
                # content is base64
                data = base64.b64decode(item.content)
                snapshot[item.name] = data

        logger.info("github_snapshot_downloaded", files=len(snapshot))
        return snapshot

    def verify_snapshot(self, snapshot: Dict[str, bytes]) -> Dict[str, Any]:
        """Decrypt and verify manifest + checksum. Raises on failure."""
        if "database_manifest.enc" not in snapshot:
            raise EncryptionError("Missing database_manifest.enc")

        manifest = self._decrypt_payload(snapshot["database_manifest.enc"], "database_manifest")
        expected = manifest.get("checksum")
        actual = self._compute_checksum(snapshot)
        if expected and expected != actual:
            raise EncryptionError("Snapshot checksum mismatch – possible corruption or tampering")

        # Try decrypting a couple of tables to confirm key is correct
        for name in ("users", "generated_links"):
            key = f"{name}.enc"
            if key in snapshot:
                self._decrypt_payload(snapshot[key], name)

        return manifest

    async def restore_from_github(self, session: AsyncSession, dry_run: bool = False) -> Dict[str, Any]:
        """Download, verify, and (optionally) load snapshot into working DB.

        WARNING: This replaces working data. Use with extreme care.
        Version guard prevents older snapshots from overwriting newer data.
        """
        async with self._lock:
            snapshot = await self.download_snapshot()
            manifest = self.verify_snapshot(snapshot)
            remote_version = manifest.get("version", 0)

            if remote_version < self._last_sync_version:
                raise RuntimeError(
                    f"Remote snapshot version {remote_version} is older than "
                    f"last local sync {self._last_sync_version}. Aborting restore."
                )

            if dry_run:
                return {"manifest": manifest, "dry_run": True, "tables": list(snapshot.keys())}

            # Actual restore is intentionally conservative – implement table-by-table
            # upsert in a later phase. For now we only verify and report.
            logger.warning(
                "restore_requested",
                version=remote_version,
                note="Full restore not auto-applied; use admin tooling",
            )
            return {"manifest": manifest, "restored": False, "reason": "manual_confirmation_required"}

    def get_status(self) -> Dict[str, Any]:
        return {
            "last_sync_version": self._last_sync_version,
            "last_sync_at": self._last_sync_at.isoformat() if self._last_sync_at else None,
            "github_configured": bool(
                self.settings.github_token
                and self.settings.github_repo_owner
                and self.settings.github_repo_name
            ),
            "encryption_ready": True,
        }
