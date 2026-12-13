"""ReplayGain / R128 (T06): measured on short ffmpeg sine files."""

from __future__ import annotations

import math
import re
import shutil
import struct
import subprocess
from pathlib import Path

import pytest

from app import replaygain, tagging
from app.models import Format, LayoutMode
from app.replaygain import Loudness

# conftest sine: 1 kHz mono, lavfi default amplitude 1/8 (-18.06 dBFS) lowered by 20 dB.
SINE_PEAK_DB = 20 * math.log10(1 / 8) - 20  # -38.06 dBFS
# Mono sine RMS is peak - 3.01 dB; K-weighting adds ~+0.69 dB at 1 kHz; BS.1770 offset -0.691.
SINE_LUFS = SINE_PEAK_DB - 3.01 + 0.69 - 0.691  # about -41.1 LUFS
LUFS_TOL = 0.3
# Lossy encoders overshoot the true peak a little (AAC about +0.6 dB on this sine).
PEAK_REL_TOL = 0.12


def _db_to_linear(db: float) -> float:
    return 10 ** (db / 20)


def _sine(dst: Path, volume_db: float, duration: float = 2.0) -> Path:
    subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=1000:sample_rate=48000:duration={duration}",
            "-af",
            f"volume={volume_db}dB",
            "-c:a",
            "libopus",
            "-b:a",
            "96k",
            str(dst),
        ],
        check=True,
        timeout=60,
    )
    return dst


# --- Ogg/Opus header patching (to get a file with a non-zero output gain) ---


def _ogg_crc(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte << 24
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04C11DB7) if crc & 0x80000000 else (crc << 1)
            crc &= 0xFFFFFFFF
    return crc


def _set_opus_output_gain(path: Path, gain_q78: int) -> None:
    """Rewrite the OpusHead output gain (RFC 7845 5.1) and the first page's CRC."""
    data = bytearray(path.read_bytes())
    assert data[:4] == b"OggS"
    n_segments = data[26]
    page_len = 27 + n_segments + sum(data[27 : 27 + n_segments])
    head = data.find(b"OpusHead", 0, page_len)
    assert head > 0
    struct.pack_into("<h", data, head + 16, gain_q78)
    struct.pack_into("<I", data, 22, 0)
    struct.pack_into("<I", data, 22, _ogg_crc(bytes(data[:page_len])))
    path.write_bytes(bytes(data))


def test_ogg_crc_matches_ffmpeg_page(sine_files: dict[str, Path]) -> None:
    data = bytearray(sine_files["opus"].read_bytes())
    n_segments = data[26]
    page_len = 27 + n_segments + sum(data[27 : 27 + n_segments])
    stored = struct.unpack_from("<I", data, 22)[0]
    struct.pack_into("<I", data, 22, 0)
    assert _ogg_crc(bytes(data[:page_len])) == stored


# --- measurement ---


@pytest.mark.parametrize("fmt", ["opus", "m4a", "mp3"])
def test_measure_track_sine(sine_files: dict[str, Path], fmt: str) -> None:
    result = replaygain.measure_track(sine_files[fmt])
    assert result.lufs == pytest.approx(SINE_LUFS, abs=LUFS_TOL)
    assert result.peak == pytest.approx(_db_to_linear(SINE_PEAK_DB), rel=PEAK_REL_TOL)


def test_measure_track_missing_file(tmp_path: Path) -> None:
    with pytest.raises(replaygain.MeasurementError):
        replaygain.measure_track(tmp_path / "missing.opus")


def test_missing_ffmpeg_is_a_measurement_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_ffmpeg(*args, **kwargs):
        raise FileNotFoundError(2, "No such file or directory", "ffmpeg")

    monkeypatch.setattr(replaygain.subprocess, "run", no_ffmpeg)
    with pytest.raises(replaygain.MeasurementError, match="ffmpeg"):
        replaygain.measure_track(tmp_path / "track.opus")


def test_opus_output_gain_is_applied_by_decoder_and_not_doubled(
    sine_files: dict[str, Path], tmp_path: Path
) -> None:
    plain = sine_files["opus"]
    boosted = Path(shutil.copy2(plain, tmp_path / "boosted.opus"))
    _set_opus_output_gain(boosted, 6 * 256)  # +6 dB

    base = replaygain.measure_track(plain)
    louder = replaygain.measure_track(boosted)
    # ffmpeg's decoder applies the header gain, so the measurement already contains it.
    assert louder.lufs - base.lufs == pytest.approx(6.0, abs=0.2)

    r128_base = replaygain.tag_values(Format.OPUS, base, None)["R128_TRACK_GAIN"]
    r128_louder = replaygain.tag_values(Format.OPUS, louder, None)["R128_TRACK_GAIN"]
    assert isinstance(r128_base, int) and isinstance(r128_louder, int)
    # Header gain + R128 gain must land at the same playback loudness: R128 drops by the
    # 6 dB the header adds (not by 12 dB, which would mean it was counted twice).
    assert r128_base - r128_louder == pytest.approx(6 * 256, abs=0.2 * 256)
    assert r128_louder == round((-23 - louder.lufs) * 256)


def test_album_is_energy_weighted_over_all_blocks(tmp_path: Path) -> None:
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not installed")
    quiet = _sine(tmp_path / "quiet.opus", -26, duration=1.0)
    loud = _sine(tmp_path / "loud.opus", -20, duration=3.0)
    t_quiet = replaygain.measure_track(quiet)
    t_loud = replaygain.measure_track(loud)

    album = replaygain.measure_album([quiet, loud])

    mean = (t_quiet.lufs + t_loud.lufs) / 2
    assert abs(album.lufs - mean) > 1.5
    # Energy-weighted (1 s quiet + 3 s loud, 6 dB apart, both above the -10 LU gate)
    # is about -0.9 dB from the loud track, while the mean of the tracks is -3 dB.
    expected = 10 * math.log10((1 * 10 ** (t_quiet.lufs / 10) + 3 * 10 ** (t_loud.lufs / 10)) / 4)
    assert album.lufs == pytest.approx(expected, abs=0.3)
    assert album.peak == pytest.approx(max(t_quiet.peak, t_loud.peak))


def test_album_mixed_formats(sine_files: dict[str, Path]) -> None:
    album = replaygain.measure_album([sine_files["opus"], sine_files["m4a"]])
    assert album.lufs == pytest.approx(SINE_LUFS, abs=LUFS_TOL)


def _concat_album_lufs(paths: list[Path]) -> float:
    """Reference: ebur128 integrated loudness of all tracks concatenated into one stream."""
    chains = [
        f"[{i}:a:0]aformat=sample_rates=48000:channel_layouts=stereo[a{i}]"
        for i in range(len(paths))
    ]
    joined = "".join(f"[a{i}]" for i in range(len(paths)))
    graph = ";".join(
        [
            *chains,
            f"{joined}concat=n={len(paths)}:v=0:a=1,asetnsamples=n=4800,"
            "ebur128=framelog=quiet:metadata=1,ametadata=mode=print:key=lavfi.r128.I",
        ]
    )
    log = replaygain._run_ebur128(list(paths), graph)
    return float(re.findall(r"lavfi\.r128\.I=(-?\d+(?:\.\d+)?)", log)[-1])


def test_album_matches_concatenated_stream_within_0_1_db(
    sine_files: dict[str, Path], tmp_path: Path
) -> None:
    # Different lengths and levels (one below the relative gate) and codecs. Tracks are tens
    # of seconds long like real ones: the pooled blocks leave out the few concat blocks that
    # straddle two tracks, which only matters for tracks a few seconds long.
    tracks = [
        _sine(tmp_path / "a.opus", -14, duration=30.0),
        _sine(tmp_path / "b.opus", -32, duration=20.0),
        _sine(tmp_path / "c.opus", -20, duration=25.0),
        sine_files["m4a"],
    ]
    _results, album = replaygain.measure(tracks, album=True)
    assert album is not None
    assert album.lufs == pytest.approx(_concat_album_lufs(tracks), abs=0.1)


def test_measure_decodes_each_file_once(
    sine_files: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[list[str]] = []
    real_run = subprocess.run

    def counting_run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        return real_run(args, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr(replaygain.subprocess, "run", counting_run)
    files = list(sine_files.values())
    results, album = replaygain.measure(files, album=True)

    assert len(calls) == len(files)
    assert all(args.count("-i") == 1 for args in calls)
    assert set(results) == {str(f) for f in files}
    assert album is not None
    assert album.peak == max(r.peak for r in results.values())
    # Same values as measuring one track on its own.
    assert results[str(files[0])] == replaygain.measure_track(files[0])


def test_measure_without_album(sine_files: dict[str, Path]) -> None:
    results, album = replaygain.measure([sine_files["opus"]], album=False)
    assert album is None
    assert results[str(sine_files["opus"])].lufs == pytest.approx(SINE_LUFS, abs=LUFS_TOL)
    assert replaygain.measure([], album=False) == ({}, None)


def test_gated_loudness_bs1770() -> None:
    # Blocks below -70 LUFS (incl. ebur128's -120.691 for a not yet full window) are dropped.
    assert replaygain._gated_loudness([-120.691, -120.691]) == replaygain._SILENCE_LUFS
    assert replaygain._gated_loudness([-120.691, -20.0, -20.0]) == pytest.approx(-20.0)
    # Two equal-length levels 6 dB apart are energy-averaged, not averaged in dB.
    energy = (10 ** (-20 / 10) + 10 ** (-26 / 10)) / 2
    assert replaygain._gated_loudness([-20.0, -26.0]) == pytest.approx(10 * math.log10(energy))
    # A block more than 10 LU under the ungated mean is removed by the relative gate.
    assert replaygain._gated_loudness([-20.0, -20.0, -45.0]) == pytest.approx(-20.0)


# --- tag values ---


def test_tag_values_mp3_m4a() -> None:
    track = Loudness(lufs=-41.1, peak=0.0125)
    album = Loudness(lufs=-10.25, peak=0.987654321)
    for fmt in (Format.MP3, Format.M4A):
        assert replaygain.tag_values(fmt, track, album) == {
            "REPLAYGAIN_TRACK_GAIN": "23.10 dB",
            "REPLAYGAIN_TRACK_PEAK": "0.012500",
            "REPLAYGAIN_ALBUM_GAIN": "-7.75 dB",
            "REPLAYGAIN_ALBUM_PEAK": "0.987654",
        }


def test_tag_values_opus_q78() -> None:
    values = replaygain.tag_values(
        Format.OPUS, Loudness(lufs=-41.1, peak=0.01), Loudness(lufs=-14.0, peak=0.9)
    )
    assert values == {
        "R128_TRACK_GAIN": round(18.1 * 256),  # 4634
        "R128_ALBUM_GAIN": -9 * 256,
    }
    assert all(isinstance(v, int) for v in values.values())


def test_tag_values_without_album() -> None:
    track = Loudness(lufs=-20.0, peak=0.5)
    assert set(replaygain.tag_values(Format.MP3, track, None)) == {
        "REPLAYGAIN_TRACK_GAIN",
        "REPLAYGAIN_TRACK_PEAK",
    }
    assert replaygain.tag_values(Format.OPUS, track, None) == {"R128_TRACK_GAIN": -3 * 256}


def test_tag_values_from_measured_sine(sine_files: dict[str, Path]) -> None:
    track = replaygain.measure_track(sine_files["mp3"])
    values = replaygain.tag_values(Format.MP3, track, None)
    gain = str(values["REPLAYGAIN_TRACK_GAIN"])
    assert gain.endswith(" dB")
    assert float(gain.removesuffix(" dB")) == pytest.approx(-18 - SINE_LUFS, abs=LUFS_TOL)
    assert float(values["REPLAYGAIN_TRACK_PEAK"]) == pytest.approx(
        _db_to_linear(SINE_PEAK_DB), rel=PEAK_REL_TOL
    )


def test_silence_gets_zero_gain() -> None:
    silent = Loudness(lufs=-70.0, peak=0.0)
    assert replaygain.tag_values(Format.OPUS, silent, None) == {"R128_TRACK_GAIN": 0}
    assert replaygain.tag_values(Format.MP3, silent, None)["REPLAYGAIN_TRACK_GAIN"] == "0.00 dB"


# --- apply ---


@pytest.fixture
def written(monkeypatch: pytest.MonkeyPatch) -> dict[str, dict[str, str | int]]:
    calls: dict[str, dict[str, str | int]] = {}

    def fake_write(path: str | Path, values: dict[str, str | int]) -> None:
        calls[str(path)] = values

    monkeypatch.setattr(tagging, "write_replaygain", fake_write)
    return calls


RESULTS = {"/m/a.opus": Loudness(-20.0, 0.5), "/m/b.opus": Loudness(-26.0, 0.25)}
ALBUM = Loudness(-21.0, 0.5)


def test_apply_album_writes_album_tags(written: dict[str, dict[str, str | int]]) -> None:
    replaygain.apply(list(RESULTS), RESULTS, Format.OPUS, LayoutMode.ALBUM, ALBUM)
    assert written == {
        "/m/a.opus": {"R128_TRACK_GAIN": -3 * 256, "R128_ALBUM_GAIN": -2 * 256},
        "/m/b.opus": {"R128_TRACK_GAIN": 3 * 256, "R128_ALBUM_GAIN": -2 * 256},
    }


@pytest.mark.parametrize("layout", [LayoutMode.SINGLE, LayoutMode.PLAYLIST])
def test_apply_non_album_has_no_album_tags(
    written: dict[str, dict[str, str | int]], layout: LayoutMode
) -> None:
    paths = [Path("/m/a.mp3")]
    results = {"/m/a.mp3": Loudness(-20.0, 0.5)}
    replaygain.apply(paths, results, Format.MP3, layout, ALBUM)
    assert written == {
        "/m/a.mp3": {"REPLAYGAIN_TRACK_GAIN": "2.00 dB", "REPLAYGAIN_TRACK_PEAK": "0.500000"}
    }
