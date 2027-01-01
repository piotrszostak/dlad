"""Tests for app/tagging.py (T05) on real sine files in every format."""

from __future__ import annotations

import base64
import errno
import os
import shutil
import stat
from pathlib import Path

import mutagen
import pytest
from mutagen import apev2
from mutagen.flac import Picture
from mutagen.id3 import COMM, ID3, TCON, TSRC, TXXX, UFID, USLT
from mutagen.mp4 import MP4, AtomDataType, MP4FreeForm
from mutagen.oggopus import OggOpus

from app import config, paths, tagging
from app.models import VARIOUS_ARTISTS, BasicTags, LayoutMode, ReleaseMeta, TrackMeta

FORMATS = ("opus", "m4a", "mp3")
JPEG = b"\xff\xd8\xff\xe0" + b"fake-jpeg-cover" * 10 + b"\xff\xd9"

# Tag keys each format may carry after write_tags (basic fields, cover, ReplayGain).
ALLOWED_KEYS = {
    "opus": {
        "TITLE",
        "ARTIST",
        "ALBUM",
        "ALBUMARTIST",
        "TRACKNUMBER",
        "TRACKTOTAL",
        "DISCNUMBER",
        "DISCTOTAL",
        "DATE",
        "COMPILATION",
        "METADATA_BLOCK_PICTURE",
        "R128_TRACK_GAIN",
        "R128_ALBUM_GAIN",
    },
    "m4a": {
        "\xa9nam",
        "\xa9ART",
        "\xa9alb",
        "aART",
        "trkn",
        "disk",
        "\xa9day",
        "cpil",
        "covr",
        "----:com.apple.iTunes:REPLAYGAIN_TRACK_GAIN",
        "----:com.apple.iTunes:REPLAYGAIN_TRACK_PEAK",
        "----:com.apple.iTunes:REPLAYGAIN_ALBUM_GAIN",
        "----:com.apple.iTunes:REPLAYGAIN_ALBUM_PEAK",
    },
    "mp3": {
        "TIT2",
        "TPE1",
        "TALB",
        "TPE2",
        "TRCK",
        "TPOS",
        "TDRC",
        "TCMP",
        "APIC:",
        "TXXX:REPLAYGAIN_TRACK_GAIN",
        "TXXX:REPLAYGAIN_TRACK_PEAK",
        "TXXX:REPLAYGAIN_ALBUM_GAIN",
        "TXXX:REPLAYGAIN_ALBUM_PEAK",
    },
}


# ---------------------------------------------------------------- fixtures


@pytest.fixture(autouse=True)
def fallback_paths(app_env: config.Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """Minimal paths.* while T01 is not merged; the real module is used once it exists."""
    try:
        paths.ensure_allowed(app_env.library)
        return
    except NotImplementedError:
        pass

    roots = [r.resolve() for r in (*app_env.allowed_roots, app_env.data_dir)]

    def ensure_allowed(path: str | Path, *, allow_data_dir: bool = True) -> Path:
        resolved = Path(path).resolve()
        if not any(resolved.is_relative_to(r) for r in roots):
            raise paths.PathError("Folder poza dozwolonymi.", str(path))
        return resolved

    def atomic_move(src: str | Path, dst: str | Path, *, overwrite: bool = False) -> Path:
        s, d = ensure_allowed(src), ensure_allowed(dst)
        if d.exists() and not overwrite:
            raise paths.PathError("Plik już istnieje.", str(dst))
        d.parent.mkdir(parents=True, exist_ok=True)
        os.replace(s, d)
        return d

    def safe_unlink(path: str | Path) -> bool:
        p = ensure_allowed(path)
        existed = p.exists()
        p.unlink(missing_ok=True)
        return existed

    monkeypatch.setattr(paths, "ensure_allowed", ensure_allowed)
    monkeypatch.setattr(paths, "atomic_move", atomic_move)
    monkeypatch.setattr(paths, "safe_unlink", safe_unlink)


@pytest.fixture
def files(sine_files: dict[str, Path], app_env: config.Config) -> dict[str, Path]:
    """Sine files copied into the library (an allowed folder)."""
    dst = app_env.library / "Artist" / "Album"
    dst.mkdir(parents=True)
    return {fmt: Path(shutil.copy2(src, dst / src.name)) for fmt, src in sine_files.items()}


def _album_tags(**kw: object) -> BasicTags:
    base: dict[str, object] = {
        "title": "Zażółć gęślą",
        "artist": "Artysta feat. Gość",
        "album": "Płyta",
        "album_artist": "Artysta",
        "track_number": 3,
        "total_tracks": 12,
        "disc_number": None,
        "total_discs": None,
        "release_year": 1999,
    }
    base.update(kw)
    return BasicTags(**base)  # type: ignore[arg-type]


def _keys(fmt: str, path: Path) -> list[str]:
    if fmt == "opus":
        return [k.upper() for k, _ in OggOpus(path).tags]
    if fmt == "m4a":
        return list(MP4(path).tags or {})
    return list(ID3(path).keys())


def _track(**kw: object) -> TrackMeta:
    base: dict[str, object] = {
        "key": "vid1",
        "video_id": "vid1",
        "chapter_index": None,
        "title": "Utwór",
        "artist": "A feat. B",
        "duration_s": 3.0,
        "track_number": 2,
        "disc_number": 1,
    }
    base.update(kw)
    return TrackMeta(**base)  # type: ignore[arg-type]


def _release(**kw: object) -> ReleaseMeta:
    base: dict[str, object] = {
        "album": "Album",
        "album_artist": "A, B",
        "release_year": 2001,
        "total_tracks": 10,
        "total_discs": 1,
        "compilation": False,
        "mb_release_id": "rel-id",
        "mb_release_group_id": "rg-id",
        "tracks": [],
    }
    base.update(kw)
    return ReleaseMeta(**base)  # type: ignore[arg-type]


# ---------------------------------------------------------------- basic_tags_for


@pytest.mark.parametrize(
    ("credit", "expected"),
    [
        ("A feat. B", "A"),
        ("A (feat. B)", "A"),
        ("A ft. B", "A"),
        ("A Featuring B", "A"),
        ("A, B", "A"),
        ("Simon & Garfunkel", "Simon & Garfunkel"),
        ("Daft Punk", "Daft Punk"),
        ("Little Feat", "Little Feat"),
    ],
)
def test_first_artist(credit: str, expected: str) -> None:
    assert tagging.first_artist(credit) == expected


def test_basic_tags_single() -> None:
    tags = tagging.basic_tags_for(_track(), _release(), LayoutMode.SINGLE)
    assert (tags.album, tags.album_artist, tags.artist) == ("Utwór", "A", "A feat. B")
    assert tags.track_number is None and tags.total_tracks is None
    assert tags.disc_number is None and tags.release_year is None and not tags.compilation


def test_basic_tags_album_first_artist_and_single_disc() -> None:
    tags = tagging.basic_tags_for(_track(), _release(), LayoutMode.ALBUM)
    assert (tags.album, tags.album_artist, tags.release_year) == ("Album", "A", 2001)
    assert (tags.track_number, tags.total_tracks) == (2, 10)
    assert tags.disc_number is None and tags.total_discs is None


def test_basic_tags_album_multi_disc_and_compilation() -> None:
    rel = _release(total_discs=2, compilation=True)
    tags = tagging.basic_tags_for(_track(disc_number=2), rel, LayoutMode.ALBUM)
    assert (tags.disc_number, tags.total_discs) == (2, 2)
    assert tags.album_artist == VARIOUS_ARTISTS and tags.compilation


def _two_discs(first: int, second: int, **kw: object) -> ReleaseMeta:
    tracks = [_track(key=f"a{i}", track_number=i, disc_number=1) for i in range(1, first + 1)]
    tracks += [_track(key=f"b{i}", track_number=i, disc_number=2) for i in range(1, second + 1)]
    return _release(**{"total_discs": 2, "total_tracks": first + second, "tracks": tracks, **kw})


def test_basic_tags_multi_disc_counts_tracks_of_the_disc() -> None:
    rel = _two_discs(3, 5)
    one = tagging.basic_tags_for(_track(disc_number=1), rel, LayoutMode.ALBUM)
    two = tagging.basic_tags_for(_track(disc_number=2), rel, LayoutMode.ALBUM)
    assert (one.total_tracks, two.total_tracks) == (3, 5)


def test_basic_tags_multi_disc_counts_from_the_full_release() -> None:
    partial = _two_discs(3, 5, tracks=[_track(disc_number=2)])
    track = _track(disc_number=2)
    full = tagging.basic_tags_for(track, partial, LayoutMode.ALBUM, full=_two_discs(3, 5))
    assert full.total_tracks == 5
    # Without a complete list the count is unknown: no number is better than a wrong one.
    assert tagging.basic_tags_for(track, partial, LayoutMode.ALBUM).total_tracks is None


def test_basic_tags_playlist_uses_track_release() -> None:
    real = _release(album="Prawdziwy album", album_artist="X")
    tags = tagging.basic_tags_for(
        _track(release=real), _release(album="Playlista"), LayoutMode.PLAYLIST
    )
    assert (tags.album, tags.album_artist) == ("Prawdziwy album", "X")

    bare = tagging.basic_tags_for(_track(), _release(album="Playlista"), LayoutMode.PLAYLIST)
    assert (bare.title, bare.artist) == ("Utwór", "A feat. B")
    assert bare.album == "" and bare.album_artist == "" and bare.track_number is None


# ---------------------------------------------------------------- write / read


@pytest.mark.parametrize("fmt", FORMATS)
def test_write_and_read_roundtrip(files: dict[str, Path], fmt: str) -> None:
    path = files[fmt]
    tagging.write_tags(path, _album_tags(), JPEG)
    got = tagging.read_tags(path)
    assert got["title"] == "Zażółć gęślą"
    assert got["artist"] == "Artysta feat. Gość"
    assert (got["album"], got["album_artist"]) == ("Płyta", "Artysta")
    assert (got["track_number"], got["total_tracks"]) == (3, 12)
    assert got["disc_number"] is None and got["total_discs"] is None
    assert got["release_year"] == 1999
    assert got["compilation"] is False and got["has_cover"] is True
    assert got["format"] == fmt and got["duration_s"] == pytest.approx(3.0, abs=0.2)
    assert got["mb_release_id"] is None and got["replaygain"] == {}
    assert set(_keys(fmt, path)) <= ALLOWED_KEYS[fmt]


def test_cover_embedded_as_expected(files: dict[str, Path]) -> None:
    for path in files.values():
        tagging.write_tags(path, _album_tags(), JPEG)
    pic = Picture(base64.b64decode(OggOpus(files["opus"]).tags["METADATA_BLOCK_PICTURE"][0]))
    assert (pic.type, pic.mime, pic.data) == (3, "image/jpeg", JPEG)
    assert bytes(MP4(files["m4a"]).tags["covr"][0]) == JPEG
    apic = ID3(files["mp3"]).getall("APIC")
    assert len(apic) == 1 and apic[0].data == JPEG and apic[0].type == 3
    assert ID3(files["mp3"]).version == (2, 4, 0)


@pytest.mark.parametrize("fmt", FORMATS)
def test_compilation_multi_disc(files: dict[str, Path], fmt: str) -> None:
    tags = _album_tags(album_artist=VARIOUS_ARTISTS, compilation=True, disc_number=2, total_discs=3)
    tagging.write_tags(files[fmt], tags, None)
    got = tagging.read_tags(files[fmt])
    assert got["album_artist"] == VARIOUS_ARTISTS and got["compilation"] is True
    assert (got["disc_number"], got["total_discs"]) == (2, 3)
    assert got["has_cover"] is False


@pytest.mark.parametrize("fmt", FORMATS)
def test_disc_not_written_for_single_disc(files: dict[str, Path], fmt: str) -> None:
    tagging.write_tags(files[fmt], _album_tags(disc_number=1, total_discs=1), None)
    got = tagging.read_tags(files[fmt])
    assert got["disc_number"] is None and got["total_discs"] is None


@pytest.mark.parametrize("fmt", FORMATS)
def test_overwrite_has_no_duplicates(files: dict[str, Path], fmt: str) -> None:
    path = files[fmt]
    tagging.write_tags(path, _album_tags(), JPEG)
    tagging.write_tags(path, _album_tags(title="Nowy", compilation=True), JPEG)
    keys = _keys(fmt, path)
    assert len(keys) == len(set(keys))
    if fmt == "opus":
        assert OggOpus(path).tags["TITLE"] == ["Nowy"]
    elif fmt == "m4a":
        assert MP4(path).tags["\xa9nam"] == ["Nowy"]
    else:
        assert len(ID3(path).getall("APIC")) == 1
    assert tagging.read_tags(path)["title"] == "Nowy"


def _add_foreign_tags(fmt: str, path: Path) -> None:
    """Tags another program (or the source container) might leave behind."""
    if fmt == "opus":
        audio = OggOpus(path)
        audio.tags["GENRE"] = ["Rock"]
        audio.tags["COMMENT"] = ["komentarz"]
        audio.tags["ISRC"] = ["PLA019900001"]
        audio.tags["LYRICS"] = ["la la la"]
        audio.tags["REPLAYGAIN_TRACK_GAIN"] = ["-1.00 dB"]  # not allowed in opus
        audio.tags["MUSICBRAINZ_ALBUMID"] = ["mbid"]
        audio.save()
    elif fmt == "m4a":
        audio = MP4(path)
        audio.tags["\xa9gen"] = ["Rock"]
        audio.tags["\xa9cmt"] = ["komentarz"]
        audio.tags["\xa9lyr"] = ["la la la"]
        audio.tags["----:com.apple.iTunes:ISRC"] = [MP4FreeForm(b"PLA019900001", AtomDataType.UTF8)]
        audio.save()
    else:
        id3 = ID3(path)
        id3.add(TCON(encoding=3, text=["Rock"]))
        id3.add(COMM(encoding=3, lang="pol", desc="", text=["komentarz"]))
        id3.add(TSRC(encoding=3, text=["PLA019900001"]))
        id3.add(USLT(encoding=3, lang="pol", desc="", text="la la la"))
        id3.add(TXXX(encoding=3, desc="LYRICS", text=["la la la"]))
        id3.save(path, v1=2)
        ape = apev2.APEv2()
        ape["Genre"] = "Rock"
        ape.save(path)


@pytest.mark.parametrize("fmt", FORMATS)
def test_foreign_tags_removed(files: dict[str, Path], fmt: str) -> None:
    path = files[fmt]
    _add_foreign_tags(fmt, path)
    tagging.write_tags(path, _album_tags(), JPEG)
    assert set(_keys(fmt, path)) <= ALLOWED_KEYS[fmt]
    if fmt == "mp3":
        with path.open("rb") as fh:
            fh.seek(-128, os.SEEK_END)
            assert fh.read(3) != b"TAG"  # no ID3v1
        with pytest.raises(apev2.APENoHeaderError):
            apev2.APEv2(path)
    assert tagging.read_tags(path)["replaygain"] == {}


# ---------------------------------------------------------------- ReplayGain

RG_VALUES = {
    "opus": {"R128_TRACK_GAIN": -1234, "R128_ALBUM_GAIN": "-1000"},
    "m4a": {"REPLAYGAIN_TRACK_GAIN": "-2.50 dB", "REPLAYGAIN_TRACK_PEAK": "0.100000"},
    "mp3": {"REPLAYGAIN_TRACK_GAIN": "-2.50 dB", "REPLAYGAIN_ALBUM_PEAK": "0.200000"},
}


@pytest.mark.parametrize("fmt", FORMATS)
def test_replaygain_written_and_kept(files: dict[str, Path], fmt: str) -> None:
    path = files[fmt]
    tagging.write_tags(path, _album_tags(), JPEG)
    tagging.write_replaygain(path, RG_VALUES[fmt])
    expected = {k: str(v) for k, v in RG_VALUES[fmt].items()}
    got = tagging.read_tags(path)
    assert got["replaygain"] == expected
    assert got["title"] == "Zażółć gęślą" and got["has_cover"]

    # rewrite tags: ReplayGain survives; rewrite RG: no duplicates
    tagging.write_tags(path, _album_tags(title="Inny"), None)
    tagging.write_replaygain(path, RG_VALUES[fmt])
    got = tagging.read_tags(path)
    assert got["replaygain"] == expected and got["title"] == "Inny" and not got["has_cover"]
    keys = _keys(fmt, path)
    assert len(keys) == len(set(keys))
    assert set(keys) <= ALLOWED_KEYS[fmt]


def test_replaygain_rejects_wrong_keys(files: dict[str, Path]) -> None:
    with pytest.raises(ValueError):
        tagging.write_replaygain(files["opus"], {"REPLAYGAIN_TRACK_GAIN": "-1 dB"})
    with pytest.raises(ValueError):
        tagging.write_replaygain(files["mp3"], {"R128_TRACK_GAIN": 1})
    with pytest.raises(ValueError):
        tagging.write_replaygain(files["m4a"], {"GENRE": "Rock"})


def test_replaygain_lowercase_from_other_program_kept(files: dict[str, Path]) -> None:
    path = files["mp3"]
    id3 = ID3(path)
    id3.add(TXXX(encoding=3, desc="replaygain_track_gain", text=["-3.00 dB"]))
    id3.save(path)
    tagging.write_tags(path, _album_tags(), None)
    assert tagging.read_tags(path)["replaygain"] == {"REPLAYGAIN_TRACK_GAIN": "-3.00 dB"}


# ---------------------------------------------------------------- MusicBrainz ids (read only)


def test_read_musicbrainz_ids_from_other_program(files: dict[str, Path]) -> None:
    opus = OggOpus(files["opus"])
    opus.tags["MUSICBRAINZ_ALBUMID"] = ["rel-1"]
    opus.tags["MUSICBRAINZ_RELEASEGROUPID"] = ["rg-1"]
    opus.tags["MUSICBRAINZ_TRACKID"] = ["rec-1"]
    opus.save()

    m4a = MP4(files["m4a"])
    for name, value in (
        ("MusicBrainz Album Id", b"rel-2"),
        ("MusicBrainz Release Group Id", b"rg-2"),
        ("MusicBrainz Track Id", b"rec-2"),
    ):
        m4a.tags["----:com.apple.iTunes:" + name] = [MP4FreeForm(value, AtomDataType.UTF8)]
    m4a.save()

    id3 = ID3(files["mp3"])
    id3.add(TXXX(encoding=3, desc="MusicBrainz Album Id", text=["rel-3"]))
    id3.add(TXXX(encoding=3, desc="MusicBrainz Release Group Id", text=["rg-3"]))
    id3.add(UFID(owner="http://musicbrainz.org", data=b"rec-3"))
    id3.save(files["mp3"])

    for n, fmt in enumerate(FORMATS, start=1):
        got = tagging.read_tags(files[fmt])
        assert (got["mb_release_id"], got["mb_release_group_id"], got["mb_recording_id"]) == (
            f"rel-{n}",
            f"rg-{n}",
            f"rec-{n}",
        )
        # writing basic tags removes them again (ids live only in the app database)
        tagging.write_tags(files[fmt], _album_tags(), None)
        assert tagging.read_tags(files[fmt])["mb_release_id"] is None


# ---------------------------------------------------------------- cover.jpg


def test_cover_file_only_for_album(app_env: config.Config) -> None:
    album_dir = app_env.library / "A" / "Album"
    single_dir = app_env.library / "A" / "Single"
    playlist_dir = app_env.library / "Playlisty" / "Moja"
    assert tagging.write_cover_file(single_dir, JPEG, LayoutMode.SINGLE) is None
    assert tagging.write_cover_file(playlist_dir, JPEG, LayoutMode.PLAYLIST) is None
    assert not single_dir.exists() and not playlist_dir.exists()

    out = tagging.write_cover_file(album_dir, JPEG, LayoutMode.ALBUM)
    assert out == (album_dir / "cover.jpg").resolve()
    assert out.read_bytes() == JPEG
    # overwrite with a new cover, no temp files left behind
    tagging.write_cover_file(album_dir, b"new", LayoutMode.ALBUM)
    assert sorted(p.name for p in album_dir.iterdir()) == ["cover.jpg"]
    assert (album_dir / "cover.jpg").read_bytes() == b"new"


def test_cover_file_gets_default_permissions(app_env: config.Config) -> None:
    # Like the audio files (0o666 minus umask), so other programs can read the cover too.
    old = os.umask(0o022)
    try:
        out = tagging.write_cover_file(app_env.library / "A" / "Album", JPEG, LayoutMode.ALBUM)
    finally:
        os.umask(old)
    assert out is not None and stat.S_IMODE(out.stat().st_mode) == 0o644


def test_cover_file_outside_allowed_rejected(tmp_path: Path) -> None:
    with pytest.raises(paths.PathError):
        tagging.write_cover_file(tmp_path / "elsewhere", JPEG, LayoutMode.ALBUM)
    assert not (tmp_path / "elsewhere").exists()


def test_write_tags_outside_allowed_rejected(sine_files: dict[str, Path]) -> None:
    with pytest.raises(paths.PathError):
        tagging.write_tags(sine_files["mp3"], _album_tags(), None)


# ---------------------------------------------------------------- interrupted writes


BIG_JPEG = b"\xff\xd8\xff\xe0" + os.urandom(200_000) + b"\xff\xd9"


def _clean(path: Path, app_env: config.Config) -> bool:
    tmp = app_env.tmp_dir
    return not (tmp.is_dir() and any(tmp.iterdir())) and not list(path.parent.glob(".*"))


@pytest.mark.parametrize("fmt", FORMATS)
def test_write_interrupted_in_mutagen_leaves_the_old_file(
    files: dict[str, Path], app_env: config.Config, monkeypatch: pytest.MonkeyPatch, fmt: str
) -> None:
    path = files[fmt]
    tagging.write_tags(path, _album_tags(), JPEG)
    before = path.read_bytes()

    def half(fobj, dest: int, src: int, count: int, *_a: object) -> None:  # noqa: ANN001
        fobj.seek(0)
        fobj.write(b"half")
        fobj.flush()
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(mutagen._util, "move_bytes", half)
    with pytest.raises(OSError) as caught:
        tagging.write_tags(path, _album_tags(), BIG_JPEG)

    assert caught.value.errno == errno.ENOSPC
    assert path.read_bytes() == before
    assert _clean(path, app_env)


@pytest.mark.parametrize("fails", ["copy", "replace"])
@pytest.mark.parametrize("fmt", FORMATS)
def test_write_interrupted_on_the_disk_leaves_the_old_file(
    files: dict[str, Path],
    app_env: config.Config,
    monkeypatch: pytest.MonkeyPatch,
    fmt: str,
    fails: str,
) -> None:
    path = files[fmt]
    before = path.read_bytes()

    def full(src, dst, *_a: object) -> None:  # noqa: ANN001
        if fails == "copy":
            dst.write(src.read(1000))
        raise OSError(errno.ENOSPC, "No space left on device")

    if fails == "copy":
        monkeypatch.setattr(shutil, "copyfileobj", full)
    else:
        monkeypatch.setattr(os, "replace", full)
    with pytest.raises(OSError) as caught:
        tagging.write_tags(path, _album_tags(), BIG_JPEG)

    assert caught.value.errno == errno.ENOSPC
    assert path.read_bytes() == before
    assert _clean(path, app_env)


@pytest.mark.parametrize("fmt", FORMATS)
def test_write_keeps_permissions_and_leaves_no_copies(
    files: dict[str, Path], app_env: config.Config, fmt: str
) -> None:
    path = files[fmt]
    path.chmod(0o640)
    tagging.write_tags(path, _album_tags(), BIG_JPEG)
    assert stat.S_IMODE(path.stat().st_mode) == 0o640
    tagging.write_replaygain(path, RG_VALUES[fmt])
    tagging.drop_album_gain(path)
    assert tagging.read_tags(path)["title"] == "Zażółć gęślą"
    assert _clean(path, app_env)


@pytest.mark.parametrize("fmt", FORMATS)
def test_tags_of_the_same_size_are_patched_only_in_mp3(files: dict[str, Path], fmt: str) -> None:
    """A half-written tag does no harm in mp3, and a USB stick writes 2 MB/s."""
    path = files[fmt]
    tagging.write_tags(path, _album_tags(), JPEG)
    before = path.stat()
    tail = path.read_bytes()[-before.st_size // 2 :]

    tagging.write_tags(path, _album_tags(title="Inny"), JPEG)

    after = path.stat()
    assert after.st_size == before.st_size
    assert (after.st_ino == before.st_ino) == (fmt == "mp3")
    assert tagging.read_tags(path)["title"] == "Inny"
    if fmt == "mp3":
        assert path.read_bytes()[-before.st_size // 2 :] == tail


def test_failed_patch_restores_the_old_tags(
    files: dict[str, Path], app_env: config.Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = files["mp3"]
    tagging.write_tags(path, _album_tags(), JPEG)
    before = path.read_bytes()
    fsync, calls = os.fsync, []

    def broken(fd: int) -> None:
        calls.append(fd)
        if len(calls) == 1:
            raise OSError(errno.ENOSPC, "No space left on device")
        fsync(fd)

    monkeypatch.setattr(os, "fsync", broken)
    with pytest.raises(OSError):
        tagging.write_tags(path, _album_tags(title="Inny"), JPEG)

    assert path.read_bytes() == before
    assert _clean(path, app_env)


@pytest.mark.parametrize("fmt", FORMATS)
def test_nothing_is_written_when_nothing_changes(files: dict[str, Path], fmt: str) -> None:
    path = files[fmt]
    tagging.write_tags(path, _album_tags(), JPEG)
    before = path.stat()
    tagging.write_tags(path, _album_tags(), JPEG)
    tagging.drop_album_gain(path)
    after = path.stat()
    assert (after.st_ino, after.st_mtime_ns) == (before.st_ino, before.st_mtime_ns)
