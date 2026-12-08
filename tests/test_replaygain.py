"""ReplayGain / R128 (T06): measured on short ffmpeg sine files."""

from __future__ import annotations

import math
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


def test_album_is_measured_on_concatenated_stream(tmp_path: Path) -> None:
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
