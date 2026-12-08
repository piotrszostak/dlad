"""ReplayGain / R128 measurement with ffmpeg ebur128 (T06).

Checked 2026-12-08 against the installed ffmpeg n9.1 (`ffmpeg -h filter=ebur128`) and
https://ffmpeg.org/ffmpeg-filters.html#ebur128 and #concat: `peak=true` enables true-peak
mode, `framelog=quiet` silences per-frame lines, and at uninit the filter logs a "Summary:"
block with `I: <x> LUFS` (integrated loudness) and, under "True peak:", `Peak: <x> dBFS`.
`concat=n=N:v=0:a=1` joins N audio streams into one.
"""

from __future__ import annotations

import math
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from app import tagging
from app.models import Format, LayoutMode

RG_REFERENCE_LUFS = -18.0
R128_REFERENCE_LUFS = -23.0

FFMPEG_TIMEOUT_S = 600
# The summary keeps a floor value for silence; treat anything at or below it as silent.
_SILENCE_LUFS = -70.0

_INTEGRATED_RE = re.compile(r"^\s*I:\s*(-?inf|-?\d+(?:\.\d+)?)\s*LUFS", re.MULTILINE)
_TRUE_PEAK_RE = re.compile(
    r"True peak:\s*\n\s*Peak:\s*(-?inf|-?\d+(?:\.\d+)?)\s*dBFS", re.MULTILINE
)


class MeasurementError(RuntimeError):
    """ffmpeg failed or its ebur128 summary could not be parsed."""


@dataclass
class Loudness:
    lufs: float  # integrated loudness
    peak: float  # true peak, linear (1.0 = 0 dBTP)


def _run_ebur128(inputs: list[str | Path], filter_complex: str) -> str:
    args = ["ffmpeg", "-hide_banner", "-nostats", "-nostdin"]
    for path in inputs:
        args += ["-i", str(path)]
    args += ["-filter_complex", filter_complex, "-f", "null", "-"]
    try:
        proc = subprocess.run(
            args, capture_output=True, text=True, timeout=FFMPEG_TIMEOUT_S, check=False
        )
    except subprocess.TimeoutExpired as exc:
        raise MeasurementError("Pomiar głośności przekroczył limit czasu.") from exc
    if proc.returncode != 0:
        tail = proc.stderr.strip().splitlines()[-1:] or [""]
        raise MeasurementError(f"ffmpeg nie zmierzył głośności: {tail[0]}")
    return proc.stderr


def _parse_number(text: str) -> float:
    return -math.inf if text.endswith("inf") else float(text)


def _parse_summary(log: str) -> Loudness:
    summary = log.rsplit("Summary:", 1)
    if len(summary) != 2:
        raise MeasurementError("Brak podsumowania ebur128 w wyjściu ffmpeg.")
    integrated = _INTEGRATED_RE.search(summary[1])
    true_peak = _TRUE_PEAK_RE.search(summary[1])
    if integrated is None or true_peak is None:
        raise MeasurementError("Nie udało się odczytać podsumowania ebur128.")
    peak_db = _parse_number(true_peak.group(1))
    peak = 0.0 if math.isinf(peak_db) else 10 ** (peak_db / 20)
    return Loudness(lufs=_parse_number(integrated.group(1)), peak=peak)


def measure_track(path: str | Path) -> Loudness:
    log = _run_ebur128([path], "[0:a:0]ebur128=peak=true:framelog=quiet")
    return _parse_summary(log)


def measure_album(paths: list[str | Path]) -> Loudness:
    """Loudness of all tracks concatenated into one stream; peak = max track peak."""
    if not paths:
        raise ValueError("measure_album needs at least one track")
    # Inputs may differ in rate/layout; stereo upmix of mono keeps ebur128 loudness
    # (FC goes to L and R at -3 dB, so the summed channel power is unchanged).
    chains = [
        f"[{i}:a:0]aformat=sample_rates=48000:channel_layouts=stereo[a{i}]"
        for i in range(len(paths))
    ]
    joined = "".join(f"[a{i}]" for i in range(len(paths)))
    graph = ";".join(
        [*chains, f"{joined}concat=n={len(paths)}:v=0:a=1,ebur128=peak=true:framelog=quiet"]
    )
    album = _parse_summary(_run_ebur128(list(paths), graph))
    # The upmix lowers per-channel peaks, so the album peak comes from the tracks themselves.
    album.peak = max(measure_track(p).peak for p in paths)
    return album


def _rg_gain(lufs: float) -> str:
    gain = 0.0 if lufs <= _SILENCE_LUFS else RG_REFERENCE_LUFS - lufs
    return f"{gain:.2f} dB"


def _rg_peak(peak: float) -> str:
    return f"{peak:.6f}"


def _r128_gain(lufs: float) -> int:
    # Q7.8 fixed point, clamped to int16; ffmpeg's opus decoder already applies the header
    # output gain, so the measured loudness includes it and it must not be added again.
    gain = 0.0 if lufs <= _SILENCE_LUFS else R128_REFERENCE_LUFS - lufs
    return max(-32768, min(32767, round(gain * 256)))


def tag_values(fmt: Format, track: Loudness, album: Loudness | None) -> dict[str, str | int]:
    """Tag values for one file (R128_* for opus, REPLAYGAIN_* for mp3/m4a)."""
    if fmt == Format.OPUS:
        values: dict[str, str | int] = {"R128_TRACK_GAIN": _r128_gain(track.lufs)}
        if album is not None:
            values["R128_ALBUM_GAIN"] = _r128_gain(album.lufs)
        return values
    values = {
        "REPLAYGAIN_TRACK_GAIN": _rg_gain(track.lufs),
        "REPLAYGAIN_TRACK_PEAK": _rg_peak(track.peak),
    }
    if album is not None:
        values["REPLAYGAIN_ALBUM_GAIN"] = _rg_gain(album.lufs)
        values["REPLAYGAIN_ALBUM_PEAK"] = _rg_peak(album.peak)
    return values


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
    album_for_tags = album if layout == LayoutMode.ALBUM else None
    for path in paths:
        values = tag_values(fmt, results[str(path)], album_for_tags)
        tagging.write_replaygain(path, values)
