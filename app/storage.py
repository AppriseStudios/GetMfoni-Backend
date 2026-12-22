"""File storage for uploaded audio and artwork.

Rotor imports media by downloading it from a public URL, so files are served
at PUBLIC_BASE_URL/media/<path>. File names are random UUIDs, so they cannot
be guessed.

MEDIA_STORAGE picks where the files live:
- "local" (default): a folder on this server's disk (MEDIA_DIR).
- "gridfs": MongoDB GridFS, in the app's own database. For hosts without a
  lasting, shared disk, such as Vercel.
"""

import mimetypes
import uuid
from collections.abc import Iterator
from pathlib import Path

from fastapi import HTTPException, UploadFile

from app.config import get_settings

AUDIO_EXTENSIONS = {".wav", ".mp3", ".m4a", ".aac", ".ogg", ".flac", ".aiff", ".aif"}
ARTWORK_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".tif", ".tiff"}

CHUNK = 1024 * 1024


def use_gridfs() -> bool:
    return get_settings().media_storage == "gridfs"


def media_root() -> Path:
    root = Path(get_settings().media_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def _bucket():
    import gridfs

    from app.db import get_database

    return gridfs.GridFSBucket(get_database(), bucket_name="media")


def _content_type(rel_path: str) -> str:
    return mimetypes.guess_type(rel_path)[0] or "application/octet-stream"


def save_upload(upload: UploadFile, folder: str, allowed: set[str], max_mb: int) -> str:
    ext = Path(upload.filename or "").suffix.lower()
    if ext not in allowed:
        raise HTTPException(400, f"Unsupported file type '{ext}'. Allowed: {', '.join(sorted(allowed))}")

    rel = f"{folder}/{uuid.uuid4().hex}{ext}"
    limit = max_mb * 1024 * 1024
    too_large = HTTPException(413, f"File is larger than {max_mb} MB")

    if use_gridfs():
        stream = _bucket().open_upload_stream(rel, metadata={"content_type": _content_type(rel)})
        written = 0
        while chunk := upload.file.read(CHUNK):
            written += len(chunk)
            if written > limit:
                stream.abort()
                raise too_large
            stream.write(chunk)
        stream.close()
        return rel

    dest = media_root() / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with dest.open("wb") as out:
        while chunk := upload.file.read(CHUNK):
            written += len(chunk)
            if written > limit:
                out.close()
                dest.unlink(missing_ok=True)
                raise too_large
            out.write(chunk)
    return rel


def size(rel_path: str) -> int:
    if use_gridfs():
        from app.db import get_database

        doc = get_database()["media.files"].find_one({"filename": rel_path}, {"length": 1})
        return doc["length"] if doc else 0
    return (media_root() / rel_path).stat().st_size


def open_gridfs(rel_path: str) -> tuple[Iterator[bytes], str, int] | None:
    """A stored file's chunks, content type and length, or None if there is no such file."""
    import gridfs

    try:
        grid_out = _bucket().open_download_stream_by_name(rel_path)
    except gridfs.errors.NoFile:
        return None

    def chunks() -> Iterator[bytes]:
        try:
            while chunk := grid_out.read(CHUNK):
                yield chunk
        finally:
            grid_out.close()

    return chunks(), _content_type(rel_path), grid_out.length


def public_url(rel_path: str) -> str:
    return f"{get_settings().public_base_url.rstrip('/')}/media/{rel_path}"


def delete(rel_path: str | None) -> None:
    if not rel_path:
        return
    if use_gridfs():
        from app.db import get_database

        # What GridFSBucket.delete does, for every version of the file.
        db = get_database()
        ids = [f["_id"] for f in db["media.files"].find({"filename": rel_path}, {"_id": 1})]
        if ids:
            db["media.chunks"].delete_many({"files_id": {"$in": ids}})
            db["media.files"].delete_many({"_id": {"$in": ids}})
        return
    (media_root() / rel_path).unlink(missing_ok=True)
