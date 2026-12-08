"""File naming with yt-dlp templates (T03). Runs ONLY in the helper process.

Imports yt_dlp, so the server process must never import this module; it is
called through `pool.helper("naming.build_paths", payload)`.
"""

from __future__ import annotations

from typing import Literal

from app.models import LayoutMode, PathResult, ReleaseMeta, TrackMeta

MAX_COMPONENT_BYTES = 255
MAX_REL_PATH_CHARS = 200


def build_paths(
    *,
    layout: LayoutMode,
    release: ReleaseMeta | None,
    tracks: list[TrackMeta],
    template: str,
    ext: str,
    playlist_name: str | None,
    folder_override: str | None,
    existing: set[str],
    collision_policy: Literal["skip", "overwrite", "number"] = "skip",
) -> dict[str, PathResult]:
    """Relative target paths for `tracks` (key -> PathResult).

    "number": picks a free "… (2).ext" name within the length limits.
    SINGLE: album_artist = first artist of the track; PLAYLIST: fixed layout,
    number = playlist_position.
    """
    raise NotImplementedError


def preview_template(template: str) -> list[str]:
    """Examples for the settings screen: 1-disc album, 2-disc album, album without year."""
    raise NotImplementedError


def sanitize_component(text: str) -> str:
    """Windows-safe single path component (yt-dlp rules, byte limit)."""
    raise NotImplementedError
