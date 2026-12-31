"""ReplayGain / R128 measurement with ffmpeg ebur128 (T06).

Checked 2026-12-08 against the installed ffmpeg n9.1 (`ffmpeg -h filter=ebur128`) and
https://ffmpeg.org/ffmpeg-filters.html#ebur128 : `peak=true` enables true-peak mode,
`framelog=quiet` silences per-frame lines, and at uninit the filter logs a "Summary:"
block with `I: <x> LUFS` (integrated loudness) and, under "True peak:", `Peak: <x> dBFS`.

Each file is decoded exactly once (checked 2026-12-11, same ffmpeg n9.1 and docs, plus
https://ffmpeg.org/ffmpeg-filters.html#asetnsamples and #metadata_002c-ametadata):
`ebur128=metadata=1` puts the momentary loudness `lavfi.r128.M` (one 400 ms block) on every
output frame, `asetnsamples=n=4800` (padding the last frame with silence) makes each frame
exactly one 100 ms step at 48 kHz, and `ametadata=mode=print` logs the value with three
decimals. ebur128 only accepts 48 kHz, so the explicit `aresample=48000` is the converter
ffmpeg would insert anyway; the track summary is unchanged by it. While the first window is
not yet full the filter reports -120.691, which the absolute gate drops.

Album loudness is not an average of track values: BS.1770-4 integrated loudness (gates at
-70 LUFS and -10 LU relative) is computed once over the pooled 400 ms blocks of all tracks.
This is how libebur128's `ebur128_loudness_global_multiple` works and what rsgain uses for
ReplayGain 2 album gain (checked 2026-12-11: https://github.com/jiixyj/libebur128 ebur128.c,
https://github.com/complexlogic/rsgain src/scan.cpp). The previous single ffmpeg `concat`
run differed only by the three blocks per track boundary that straddle two tracks; on a
10-track synthetic album (2.5-4 min per track) the two agree within 0.01 dB.
Tracks are measured in parallel, at most MAX_PARALLEL ffmpeg processes at a time.

An album saved in parts (one track first, the rest later) has one album loudness too: after
the new files are in place, level_album() pools their blocks with those of the older files.
"""

from __future__ import annotations

import math
import os
import re
import subprocess
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from app import tagging
from app.i18n import tr
from app.models import Format, LayoutMode

RG_REFERENCE_LUFS = -18.0
R128_REFERENCE_LUFS = -23.0

FFMPEG_TIMEOUT_S = 600
MAX_PARALLEL = 4
# The summary keeps a floor value for silence; treat anything at or below it as silent.
_SILENCE_LUFS = -70.0
# BS.1770-4 gating.
_ABSOLUTE_GATE_LUFS = -70.0
_RELATIVE_GATE_LU = -10.0
_LUFS_OFFSET = -0.691

_TRACK_GRAPH = (
    "[0:a:0]aresample=48000,asetnsamples=n=4800,"
    "ebur128=peak=true:framelog=quiet:metadata=1,"
    "ametadata=mode=print:key=lavfi.r128.M"
)

_INTEGRATED_RE = re.compile(r"^\s*I:\s*(-?inf|-?\d+(?:\.\d+)?)\s*LUFS", re.MULTILINE)
_TRUE_PEAK_RE = re.compile(
    r"True peak:\s*\n\s*Peak:\s*(-?inf|-?\d+(?:\.\d+)?)\s*dBFS", re.MULTILINE
)
_BLOCK_RE = re.compile(r"lavfi\.r128\.M=(-?inf|-?\d+(?:\.\d+)?)")


class MeasurementError(RuntimeError):
    """ffmpeg failed or its ebur128 summary could not be parsed."""


@dataclass
class Loudness:
    lufs: float  # integrated loudness
    peak: float  # true peak, linear (1.0 = 0 dBTP)


@dataclass
class Measurement:
    loudness: Loudness
    blocks: list[float] = field(default_factory=list)  # momentary loudness per 100 ms step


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
        raise MeasurementError(tr("Pomiar głośności przekroczył limit czasu.")) from exc
    except OSError as exc:  # ffmpeg not installed or not executable
        raise MeasurementError(
            tr("Nie udało się uruchomić ffmpeg: {strerror}", strerror=exc.strerror)
        ) from exc
    if proc.returncode != 0:
        tail = proc.stderr.strip().splitlines()[-1:] or [""]
        raise MeasurementError(tr("ffmpeg nie zmierzył głośności: {tail}", tail=tail[0]))
    return proc.stderr


def _parse_number(text: str) -> float:
    return -math.inf if text.endswith("inf") else float(text)


def _parse_summary(log: str) -> Loudness:
    summary = log.rsplit("Summary:", 1)
    if len(summary) != 2:
        raise MeasurementError(tr("Brak podsumowania ebur128 w wyjściu ffmpeg."))
    integrated = _INTEGRATED_RE.search(summary[1])
    true_peak = _TRUE_PEAK_RE.search(summary[1])
    if integrated is None or true_peak is None:
        raise MeasurementError(tr("Nie udało się odczytać podsumowania ebur128."))
    peak_db = _parse_number(true_peak.group(1))
    peak = 0.0 if math.isinf(peak_db) else 10 ** (peak_db / 20)
    return Loudness(lufs=_parse_number(integrated.group(1)), peak=peak)


def _measure_one(path: str | Path) -> Measurement:
    log = _run_ebur128([path], _TRACK_GRAPH)
    blocks = [_parse_number(m) for m in _BLOCK_RE.findall(log)]
    return Measurement(loudness=_parse_summary(log), blocks=blocks)


def _gated_loudness(blocks: list[float]) -> float:
    """BS.1770-4 integrated loudness of 400 ms block loudness values (LUFS)."""

    def mean_lufs(values: list[float]) -> float:
        energy = sum(10 ** ((v - _LUFS_OFFSET) / 10) for v in values) / len(values)
        return _LUFS_OFFSET + 10 * math.log10(energy)

    above_absolute = [b for b in blocks if b > _ABSOLUTE_GATE_LUFS]
    if not above_absolute:
        return _SILENCE_LUFS
    relative_gate = mean_lufs(above_absolute) + _RELATIVE_GATE_LU
    gated = [b for b in above_absolute if b > relative_gate]
    return mean_lufs(gated)


def _pool(jobs: int) -> ThreadPoolExecutor:
    return ThreadPoolExecutor(max_workers=max(1, min(MAX_PARALLEL, jobs, os.cpu_count() or 1)))


def measure_files(paths: list[str | Path]) -> dict[str, Measurement]:
    """Every file decoded once, keyed by str(path)."""
    with _pool(len(paths)) as pool:
        return {str(p): m for p, m in zip(paths, pool.map(_measure_one, paths), strict=True)}


def album_loudness(measured: Iterable[Measurement]) -> Loudness:
    """Loudness over all tracks' blocks; peak = the highest track peak."""
    measured = list(measured)
    # Rounded like the ebur128 summary, so tag values keep the same precision as before.
    lufs = round(_gated_loudness([b for m in measured for b in m.blocks]), 1)
    return Loudness(lufs=lufs, peak=max(m.loudness.peak for m in measured))


def measure(paths: list[str | Path], *, album: bool) -> tuple[dict[str, Loudness], Loudness | None]:
    """Track loudness for every file (keyed by str(path)) and, if `album`, album loudness.

    Album peak is the maximum track true peak (per channel, without any upmix).
    """
    if album and not paths:
        raise ValueError("album measurement needs at least one track")
    measured = measure_files(paths)
    tracks = {path: m.loudness for path, m in measured.items()}
    return tracks, album_loudness(measured.values()) if album else None


def measure_track(path: str | Path) -> Loudness:
    return _measure_one(path).loudness


def measure_album(paths: list[str | Path]) -> Loudness:
    """Album loudness over all tracks' blocks; peak = max track peak."""
    if not paths:
        raise ValueError("measure_album needs at least one track")
    album = measure(paths, album=True)[1]
    assert album is not None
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


def level_album(new: dict[Path, Measurement], older: list[Path], fmt: Format) -> list[str]:
    """One album loudness for files just saved and `older` files of the same album.

    Only ReplayGain fields change, and only in files where they differ; an existing track gain
    stays. A file that cannot be measured is left out, one that cannot be written keeps its
    old value. Returns what went wrong.
    """
    errors: list[str] = []

    def failed(path: Path, exc: Exception) -> None:
        errors.append(f"{path.name}: {type(exc).__name__}: {exc}")

    def measured_or_none(path: Path) -> Measurement | None:
        try:
            return _measure_one(path)
        except MeasurementError as exc:
            failed(path, exc)
            return None

    with _pool(len(older)) as pool:
        found = zip(older, pool.map(measured_or_none, older), strict=True)
        measured = new | {path: m for path, m in found if m is not None}
    album = album_loudness(measured.values())
    for path, m in measured.items():
        try:
            present = tagging.read_tags(path)["replaygain"]
            values = {
                key: value
                for key, value in tag_values(fmt, m.loudness, album).items()
                if key not in present or ("_ALBUM_" in key and present[key] != str(value))
            }
            if values:
                tagging.write_replaygain(path, values)
        except Exception as exc:  # broken tags, permissions, a file moved meanwhile
            failed(path, exc)
    return errors
