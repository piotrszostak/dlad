"""Basic tags and cover art with mutagen (T05).

Only the fields of models.BasicTags, the embedded cover and ReplayGain stay in
a file; everything else is removed on write.
"""

from __future__ import annotations

from pathlib import Path

from app.models import BasicTags, LayoutMode, ReleaseMeta, TrackMeta


def basic_tags_for(track: TrackMeta, release: ReleaseMeta | None, layout: LayoutMode) -> BasicTags:
    """Build the tag set for a track (layout rules: SINGLE, PLAYLIST, compilations)."""
    raise NotImplementedError


def write_tags(path: str | Path, tags: BasicTags, cover_jpeg: bytes | None) -> None:
    """Replace all tags with `tags` (+ cover). Keeps existing ReplayGain tags."""
    raise NotImplementedError


def write_replaygain(path: str | Path, values: dict[str, str | int]) -> None:
    """Write only ReplayGain/R128 fields (keys as in replaygain.py), leave others intact."""
    raise NotImplementedError


def read_tags(path: str | Path) -> dict:
    """Basic fields + duration_s + format + MusicBrainz ids if another program wrote them.

    Keys: title, artist, album, album_artist, track_number, total_tracks, disc_number,
    total_discs, release_year, compilation, duration_s, format, has_cover,
    mb_release_id, mb_release_group_id, mb_recording_id, replaygain (dict).
    """
    raise NotImplementedError


def write_cover_file(album_dir: str | Path, jpeg: bytes, layout: LayoutMode) -> Path | None:
    """Write cover.jpg only for LayoutMode.ALBUM (via paths.py). Returns the path or None."""
    raise NotImplementedError
