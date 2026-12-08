"""Library: scan, move, refresh, completeness (T20, priority P)."""

from __future__ import annotations


async def scan(*, full: bool = False) -> dict:
    raise NotImplementedError


def folder_suggestions(q: str, limit: int = 20) -> list[dict]:
    raise NotImplementedError


def find_duplicate(album_artist: str, album: str, mb_release_id: str | None) -> dict | None:
    raise NotImplementedError
