"""In-memory live progress of the running batch (read by /automation/batch-status)."""

from __future__ import annotations

import time
from typing import Any, Dict, Optional

_state: Dict[str, Any] = {}


def reset(total_limit: int = 0) -> None:
    _state.clear()
    _state.update(
        stage="starting", post=None, posts_done=0, posts_failed=0, posts_total=total_limit,
        file=None, file_index=0, file_count=0, current=0, total=0, percent=0,
        message="", errors=[], updated=time.time(),
    )


def update(**kw: Any) -> None:
    _state.update(kw)
    if "current" in kw or "total" in kw:
        t = _state.get("total") or 0
        _state["percent"] = int(_state.get("current", 0) * 100 / t) if t else 0
    _state["updated"] = time.time()


def add_error(msg: str) -> None:
    _state.setdefault("errors", []).append(msg[:300])
    _state["errors"] = _state["errors"][-10:]


def callback(stage: str, file: Optional[str] = None):
    """Telethon progress_callback(current, total) -> updates percent."""

    def _cb(current: int, total: int) -> None:
        update(stage=stage, file=file or _state.get("file"), current=current, total=total)

    return _cb


def snapshot() -> Dict[str, Any]:
    return dict(_state)


reset()
