"""Local file storage for uploaded audio and artwork.

Rotor imports media by downloading it from a public URL, so files are served
at PUBLIC_BASE_URL/media/<path>. File names are random UUIDs, so they cannot
be guessed. Swap this module for S3 or similar later if needed.
"""

import uuid
from pathlib import Path

from fastapi import HTTPException, UploadFile

from app.config import get_settings

AUDIO_EXTENSIONS = {".wav", ".mp3", ".m4a", ".aac", ".ogg", ".flac", ".aiff", ".aif"}
ARTWORK_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".tif", ".tiff"}


def media_root() -> Path:
    root = Path(get_settings().media_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def save_upload(upload: UploadFile, folder: str, allowed: set[str], max_mb: int) -> str:
    ext = Path(upload.filename or "").suffix.lower()
    if ext not in allowed:
        raise HTTPException(400, f"Unsupported file type '{ext}'. Allowed: {', '.join(sorted(allowed))}")

    rel = f"{folder}/{uuid.uuid4().hex}{ext}"
    dest = media_root() / rel
    dest.parent.mkdir(parents=True, exist_ok=True)

    limit = max_mb * 1024 * 1024
    written = 0
    with dest.open("wb") as out:
        while chunk := upload.file.read(1024 * 1024):
            written += len(chunk)
            if written > limit:
                out.close()
                dest.unlink(missing_ok=True)
                raise HTTPException(413, f"File is larger than {max_mb} MB")
            out.write(chunk)
    return rel


def size(rel_path: str) -> int:
    return (media_root() / rel_path).stat().st_size


def public_url(rel_path: str) -> str:
    return f"{get_settings().public_base_url.rstrip('/')}/media/{rel_path}"


def delete(rel_path: str | None) -> None:
    if rel_path:
        (media_root() / rel_path).unlink(missing_ok=True)

