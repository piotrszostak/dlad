"""Deezer public API (T11): year, discs, cover_xl. 2–3 requests per album."""

from __future__ import annotations

from app.models import ReleaseCandidate, ReleaseMeta


async def search_albums(artist: str, album: str) -> list[ReleaseCandidate]:
    raise NotImplementedError


async def get_album(album_id: str) -> ReleaseMeta:
    raise NotImplementedError


async def find_album(
    artist: str, album: str, total_tracks: int | None = None
) -> ReleaseMeta | None:
    """Search + fetch the best match (≤ 3 requests). None when not found."""
    raise NotImplementedError
