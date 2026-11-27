"""Private photo storage on local disk. Paths stored in DB are relative to MEDIA_DIR."""

import io
import shutil
import uuid
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageOps

from app.core.config import get_settings


def _root() -> Path:
    return get_settings().media_dir.resolve()


def save(kind: str, user_id: int, data: bytes) -> str:
    rel = Path(kind) / str(user_id) / f"{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}.jpg"
    path = _root() / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return rel.as_posix()


def _jpeg(data: bytes, max_side: int, quality: int = 85) -> bytes | None:
    """Re-encode as a downscaled JPEG; None if the bytes are not a readable image."""
    try:
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
        img.thumbnail((max_side, max_side))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=quality)
        return buf.getvalue()
    except Exception:  # noqa: BLE001
        return None


def save_selfie(user_id: int, data: bytes) -> str:
    """Clock-in selfies are kept for review, downscaled so repeated attempts cannot fill
    the disk (an 8 MB upload becomes ~100 KB)."""
    return save("selfies", user_id, _jpeg(data, 800, 80) or data)


def thumbnail(rel: str, size: int = 128) -> bytes | None:
    """Small preview of a stored photo, too small to be replayed as a clock-in photo."""
    path = resolve(rel)
    return _jpeg(path.read_bytes(), size, 70) if path else None


def resolve(rel: str) -> Path | None:
    """Absolute path for a stored file, or None if outside MEDIA_DIR / missing."""
    root = _root()
    path = (root / rel).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        return None
    return path


def delete_user_files(user_id: int) -> None:
    for kind in ("faces", "selfies"):
        shutil.rmtree(_root() / kind / str(user_id), ignore_errors=True)


def delete_file(rel: str) -> None:
    p = resolve(rel)
    if p:
        p.unlink(missing_ok=True)
