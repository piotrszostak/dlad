"""iTunes Search API — covers only (T18, priority P). Exactly 1 request per album."""

from __future__ import annotations


async def cover_urls(artist: str, album: str) -> list[str]:
    raise NotImplementedError
