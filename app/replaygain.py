"""ReplayGain / R128 measurement with ffmpeg ebur128 (T06)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.models import Format, LayoutMode

RG_REFERENCE_LUFS = -18.0
R128_REFERENCE_LUFS = -23.0


@dataclass
class Loudness:
    lufs: float  # integrated loudness
    peak: float  # true peak, linear (1.0 = 0 dBTP)


def measure_track(path: str | Path) -> Loudness:
    raise NotImplementedError


def measure_album(paths: list[str | Path]) -> Loudness:
    """Loudness of all tracks concatenated into one stream; peak = max track peak."""
    raise NotImplementedError


def tag_values(fmt: Format, track: Loudness, album: Loudness | None) -> dict[str, str | int]:
    """Tag values for one file (R128_* for opus, REPLAYGAIN_* for mp3/m4a)."""
    raise NotImplementedError


def apply(
    paths: list[str | Path],
    results: dict[str, Loudness],
    fmt: Format,
    layout: LayoutMode,
    album: Loudness | None = None,
) -> None:
    """Write tags via tagging.write_replaygain. Album tags only for LayoutMode.ALBUM.

    `results` maps str(path) -> track loudness.
    """
    raise NotImplementedError
