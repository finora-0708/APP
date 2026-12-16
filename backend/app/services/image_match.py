"""Find out whether an image is one of the 'skip' images (perceptual hash, survives recompression)."""

from __future__ import annotations

import io
from typing import List, Optional, Tuple

from PIL import Image
from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.models.skip_image import SkipImage

MAX_DISTANCE = 6  # of 64 bits: same picture after Telegram recompression / resizing


def dhash(img: Image.Image) -> int:
    g = img.convert("L").resize((9, 8), Image.LANCZOS)
    px = list(g.getdata())
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | (1 if px[row * 9 + col] > px[row * 9 + col + 1] else 0)
    return bits


def hash_bytes(data: bytes) -> int:
    return dhash(Image.open(io.BytesIO(data)))


def hash_file(path: str) -> Optional[int]:
    try:
        with Image.open(path) as im:
            return dhash(im)
    except Exception:  # noqa: BLE001 - not an image PIL can read
        return None


def thumb_bytes(data: bytes) -> bytes:
    im = Image.open(io.BytesIO(data)).convert("RGB")
    im.thumbnail((240, 240))
    out = io.BytesIO()
    im.save(out, format="JPEG", quality=80)
    return out.getvalue()


async def match_skip_image(paths: List[str]) -> Optional[Tuple[int, str]]:
    """(id, name) of the skip image that one of these files matches, else None."""
    async with AsyncSessionLocal() as s:
        refs = (await s.execute(select(SkipImage))).scalars().all()
    if not refs:
        return None
    for p in paths:
        h = hash_file(p)
        if h is None:
            continue
        for r in refs:
            if bin(h ^ int(r.phash, 16)).count("1") <= MAX_DISTANCE:
                return r.id, r.name or f"#{r.id}"
    return None
