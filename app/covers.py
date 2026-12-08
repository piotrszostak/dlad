"""Cover images: cache, thumbnails, square crop (T11, contract 4.7)."""

from __future__ import annotations

from pathlib import Path

from app.models import CoverCandidate, Source

THUMB_PX = 300


async def register_remote(url: str, source: Source) -> CoverCandidate:
    """Register a cover from a trusted source URL (fetched via fetch.py, cached, thumbnail)."""
    raise NotImplementedError


async def register_bytes(data: bytes, source: Source) -> CoverCandidate:
    """Register an already verified image (fetch.verify_uploaded_image / fetch_untrusted_image)."""
    raise NotImplementedError


async def full_image(cover_id: str) -> Path:
    """Full image in cache (downloads it when missing). Raises KeyError for unknown id."""
    raise NotImplementedError


def get_candidate(cover_id: str) -> CoverCandidate | None:
    raise NotImplementedError


def square_jpeg(src: Path, dst: Path, *, max_px: int = 1400) -> None:
    """Center-crop to a square and save as JPEG (at most max_px)."""
    raise NotImplementedError
