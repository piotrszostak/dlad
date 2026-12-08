"""Merging basic fields from several sources (T14). Priority: MusicBrainz -> Deezer -> YT Music."""

from __future__ import annotations

from app.models import MatchResult, ReleaseMeta, Source


def merge(
    sources: dict[Source, ReleaseMeta | None], match: MatchResult
) -> tuple[ReleaseMeta | None, list[dict]]:
    """Merged release and a list of mismatches.

    Mismatch: {"field": str, "track_key": str|None, "values": {source: value}, "chosen": source}
    """
    raise NotImplementedError
