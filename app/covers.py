"""Cover images: cache, thumbnails, square crop (T11, contract 4.7).

Every cover has a stable id (sha256 of the source URL, or of the bytes for uploads) and two
files under <cache_dir>/covers/: the full image as JPEG and a square WebP thumbnail.
The browser only ever sees /api/covers/{id}/thumb and /api/covers/{id}/full.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import os
import re
import sqlite3
import tempfile
import time
import warnings
from pathlib import Path

from PIL import Image, ImageOps

from app import config, db, fetch, paths
from app.models import CoverCandidate, Source

THUMB_PX = 300
THUMB_QUALITY = 80
JPEG_QUALITY = 92
COVER_ID_RE = re.compile(r"^[0-9a-f]{32}$")


def covers_dir() -> Path:
    return config.get_config().cache_dir / "covers"


def thumb_url(cover_id: str) -> str:
    return f"/api/covers/{cover_id}/thumb"


def full_url(cover_id: str) -> str:
    return f"/api/covers/{cover_id}/full"


def _id_for_url(url: str) -> str:
    return hashlib.sha256(b"url:" + url.encode("utf-8")).hexdigest()[:32]


def _id_for_bytes(data: bytes) -> str:
    return hashlib.sha256(b"bytes:" + data).hexdigest()[:32]


# --------------------------------------------------------------------------- images


def _open_image(data: bytes) -> Image.Image:
    """Decode with the same limits as fetch.py (formats, pixel count). Raises FetchError."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            img = Image.open(io.BytesIO(data), formats=fetch.ALLOWED_IMAGE_FORMATS)
            width, height = img.size
            if width <= 0 or height <= 0 or width * height > fetch.MAX_IMAGE_PIXELS:
                raise fetch.FetchError("Obraz ma za dużo pikseli.", detail=f"{width}x{height}")
            img.load()
            return img
    except fetch.FetchError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise fetch.FetchError("Obraz ma za dużo pikseli.", detail=str(exc)) from exc
    except Exception as exc:  # Pillow raises many types for broken input
        raise fetch.FetchError("Plik nie jest obrazem.", detail=type(exc).__name__) from exc


def _to_rgb(img: Image.Image) -> Image.Image:
    if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    return img.convert("RGB")


def _square(img: Image.Image, max_px: int) -> Image.Image:
    """Upright RGB image cropped to the centre square, scaled down to at most max_px."""
    img = _to_rgb(ImageOps.exif_transpose(img))
    width, height = img.size
    side = min(width, height)
    left = (width - side) // 2
    top = (height - side) // 2
    img = img.crop((left, top, left + side, top + side))
    if side > max_px:
        img = img.resize((max_px, max_px), Image.Resampling.LANCZOS)
    return img


def _encode(img: Image.Image, fmt: str, quality: int) -> bytes:
    out = io.BytesIO()
    img.save(out, format=fmt, quality=quality)
    return out.getvalue()


def _write_file(dst: Path, data: bytes) -> None:
    """Atomic write inside the data folder (temp file next to dst, then paths.atomic_move)."""
    dst = paths.ensure_allowed(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dst.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        paths.atomic_move(tmp, dst, overwrite=True)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def square_jpeg(src: Path, dst: Path, *, max_px: int = 1400) -> None:
    """Center-crop to a square and save as JPEG (at most max_px)."""
    source = paths.ensure_allowed(src)
    img = _open_image(source.read_bytes())
    _write_file(Path(dst), _encode(_square(img, max_px), "JPEG", JPEG_QUALITY))


# --------------------------------------------------------------------------- storage


def _rel_full(cover_id: str) -> str:
    return f"{cover_id[:2]}/{cover_id}.jpg"


def _rel_thumb(cover_id: str) -> str:
    return f"{cover_id[:2]}/{cover_id}.thumb.webp"


def _path(rel: str) -> Path:
    return paths.safe_join(covers_dir(), rel)


def _row(cover_id: str) -> sqlite3.Row | None:
    if not COVER_ID_RE.match(cover_id or ""):
        return None
    return db.query_one("SELECT * FROM covers WHERE id = ?", (cover_id,))


def _candidate(row: sqlite3.Row) -> CoverCandidate:
    return CoverCandidate(
        id=row["id"],
        source=Source(row["source"]),
        width=int(row["width"]),
        height=int(row["height"]),
        thumb_url=thumb_url(row["id"]),
        full_url=full_url(row["id"]),
    )


def _store(cover_id: str, source: Source, url: str | None, data: bytes) -> CoverCandidate:
    """Decode, write full JPEG + WebP thumbnail, upsert the row. Runs in a thread."""
    img = _open_image(data)
    width, height = img.size
    full = data if img.format == "JPEG" else fetch.verify_uploaded_image(data)
    thumb = _encode(_square(img, THUMB_PX), "WEBP", THUMB_QUALITY)
    _write_file(_path(_rel_full(cover_id)), full)
    _write_file(_path(_rel_thumb(cover_id)), thumb)
    db.execute(
        "INSERT INTO covers (id, source, source_url, width, height, full_path, thumb_path,"
        " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(id) DO UPDATE SET source = excluded.source,"
        " source_url = COALESCE(excluded.source_url, covers.source_url),"
        " width = excluded.width, height = excluded.height,"
        " full_path = excluded.full_path, thumb_path = excluded.thumb_path",
        (
            cover_id,
            str(source),
            url,
            width,
            height,
            _rel_full(cover_id),
            _rel_thumb(cover_id),
            time.time(),
        ),
    )
    row = _row(cover_id)
    assert row is not None
    return _candidate(row)


def _cached(cover_id: str, source: Source) -> CoverCandidate | None:
    """Existing registration with both files present (source updated if it changed)."""
    row = _row(cover_id)
    if row is None:
        return None
    if not (_path(row["full_path"]).is_file() and _path(row["thumb_path"]).is_file()):
        return None
    if row["source"] != str(source):
        db.execute("UPDATE covers SET source = ? WHERE id = ?", (str(source), cover_id))
        row = _row(cover_id)
        assert row is not None
    return _candidate(row)


# --------------------------------------------------------------------------- public API


async def register_remote(url: str, source: Source) -> CoverCandidate:
    """Register a cover from a trusted source URL (fetched via fetch.py, cached, thumbnail)."""
    cover_id = _id_for_url(url)
    found = await asyncio.to_thread(_cached, cover_id, source)
    if found is not None:
        return found
    data = await fetch.get_bytes(url, kind="cover")
    return await asyncio.to_thread(_store, cover_id, source, url, data)


async def register_bytes(data: bytes, source: Source) -> CoverCandidate:
    """Register an already verified image (fetch.verify_uploaded_image / fetch_untrusted_image)."""
    cover_id = _id_for_bytes(data)
    found = await asyncio.to_thread(_cached, cover_id, source)
    if found is not None:
        return found
    return await asyncio.to_thread(_store, cover_id, source, None, data)


async def _ensure_files(cover_id: str) -> sqlite3.Row:
    """Row of a known cover with both files present; downloads again when needed."""
    row = await asyncio.to_thread(_row, cover_id)
    if row is None:
        raise KeyError(cover_id)
    full = _path(row["full_path"])
    thumb = _path(row["thumb_path"])
    if full.is_file() and thumb.is_file():
        return row
    if full.is_file():
        data = await asyncio.to_thread(full.read_bytes)
    elif row["source_url"]:
        data = await fetch.get_bytes(row["source_url"], kind="cover")
    else:
        raise KeyError(cover_id)  # uploaded bytes are gone from the cache
    await asyncio.to_thread(_store, cover_id, Source(row["source"]), row["source_url"], data)
    row = await asyncio.to_thread(_row, cover_id)
    assert row is not None
    return row


async def full_image(cover_id: str) -> Path:
    """Full image in cache (downloads it when missing). Raises KeyError for unknown id."""
    row = await _ensure_files(cover_id)
    return _path(row["full_path"])


async def thumb_image(cover_id: str) -> Path:
    """WebP thumbnail in cache (rebuilt when missing). Raises KeyError for unknown id."""
    row = await _ensure_files(cover_id)
    return _path(row["thumb_path"])


def get_candidate(cover_id: str) -> CoverCandidate | None:
    row = _row(cover_id)
    return _candidate(row) if row is not None else None
