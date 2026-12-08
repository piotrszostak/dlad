"""YouTube Music via ytmusicapi (T10). Synchronous calls run in threads.

ytmusicapi has its own HTTP client (exception from CLAUDE.md rule 4); results are
cached in the app cache.
"""

from __future__ import annotations

from app.links import ParsedLink
from app.models import MatchResult, ReleaseMeta, TrackMeta


async def album(link: ParsedLink) -> ReleaseMeta:
    """Album from a YT Music album link (browse id or OLAK5uy playlist id).

    Tracks have origin OFFICIAL, track_number, duration_s; cover_url in the largest size.
    """
    raise NotImplementedError


async def find_official(
    artist: str, title: str, duration_s: float | None, *, original_title: str | None = None
) -> tuple[TrackMeta | None, ReleaseMeta | None, MatchResult]:
    """Search a "song" result matching artist, title and duration (±3 s).

    Skips live/remix/sped up/cover/lyric video unless present in the original title.
    Returns the matched track (origin OFFICIAL), its album (if known) and the match result.
    """
    raise NotImplementedError


async def track_release(video_id: str) -> ReleaseMeta | None:
    """The real album of a track (basic fields only), None when unknown."""
    raise NotImplementedError


def max_thumbnail_url(url: str) -> str:
    """Rewrite a googleusercontent thumbnail URL to the largest size."""
    raise NotImplementedError
