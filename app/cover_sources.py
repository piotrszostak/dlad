"""Cover search in several sources (T18, priority P)."""

from __future__ import annotations

from app.models import CoverCandidate


async def search(
    artist: str,
    album: str,
    *,
    mb_release_id: str | None = None,
    order: list[str] | None = None,
) -> list[CoverCandidate]:
    raise NotImplementedError


def default_choice(candidates: list[CoverCandidate], order: list[str]) -> str | None:
    raise NotImplementedError
