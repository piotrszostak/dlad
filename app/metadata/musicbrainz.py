"""MusicBrainz search and match scoring (T12). Budget: usually 2, at most 4 requests."""

from __future__ import annotations

from app.models import MatchResult, ReleaseMeta

API_ROOT = "https://musicbrainz.org/ws/2"
DURATION_TOLERANCE_S = 3.0
MAX_REQUESTS_PER_ALBUM = 4


async def match_release(reference: ReleaseMeta) -> tuple[MatchResult, ReleaseMeta | None]:
    """Find the release matching `reference` (from YT Music / Deezer).

    Durations of reference tracks are compared after subtracting sponsorblock_cut_s.
    Returns (match, release as ReleaseMeta when confident or best candidate, else None).
    MatchResult.chosen is MUSICBRAINZ only when status == "confident".
    """
    raise NotImplementedError


async def fetch_release(mbid: str) -> ReleaseMeta:
    """One release with recordings (for refresh / completeness / chosen candidate)."""
    raise NotImplementedError
