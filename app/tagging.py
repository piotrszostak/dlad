"""Basic tags and cover art with mutagen (T05).

Only the fields of models.BasicTags, the embedded cover and ReplayGain stay in
a file; everything else is removed on write.

mutagen API checked against the installed mutagen 1.48.1 (docstrings/signatures)
and https://mutagen.readthedocs.io/en/latest/api/ (ID3, MP4, OggOpus, FLAC Picture),
2026-12-08:
- ID3.save(v1=0, v2_version=4) removes ID3v1 and writes ID3v2.4; apev2.delete() drops APEv2.
- MP4 atoms: ©nam ©ART ©alb aART trkn disk ©day cpil covr; freeform "----:mean:name"
  values are MP4FreeForm(bytes, dataformat=AtomDataType.UTF8).
- Opus: Vorbis comments; the cover is METADATA_BLOCK_PICTURE = base64(FLAC Picture.write()).
Opus ReplayGain: only R128_TRACK_GAIN / R128_ALBUM_GAIN (RFC 7845 5.2.1: Opus files
SHOULD NOT carry REPLAYGAIN_* tags), so REPLAYGAIN_* in opus files is dropped.
"""

from __future__ import annotations

import base64
import functools
import os
import re
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from mutagen import MutagenError, apev2
from mutagen.flac import Picture
from mutagen.id3 import (
    APIC,
    ID3,
    TALB,
    TCMP,
    TDRC,
    TIT2,
    TPE1,
    TPE2,
    TPOS,
    TRCK,
    TXXX,
    ID3NoHeaderError,
)
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4, AtomDataType, MP4Cover, MP4FreeForm
from mutagen.oggopus import OggOpus

from app import paths
from app.models import VARIOUS_ARTISTS, BasicTags, Format, LayoutMode, ReleaseMeta, TrackMeta

COVER_FILE_NAME = "cover.jpg"

RG_KEYS_RG = frozenset(
    {
        "REPLAYGAIN_TRACK_GAIN",
        "REPLAYGAIN_TRACK_PEAK",
        "REPLAYGAIN_ALBUM_GAIN",
        "REPLAYGAIN_ALBUM_PEAK",
    }
)
RG_KEYS_R128 = frozenset({"R128_TRACK_GAIN", "R128_ALBUM_GAIN"})
_MP4_FREEFORM = "----:com.apple.iTunes:"

# "A feat. B", "A (feat. B)", "A ft. B", "A featuring B", "A, B" -> "A".
# "&", "and", "x" are not split: too many real names use them ("Simon & Garfunkel").
_ARTIST_SPLIT = re.compile(
    r"\s*(?:,|;|\(?\b(?:feat\.?|ft\.?|featuring)\s)",
    re.IGNORECASE,
)


def first_artist(artist: str) -> str:
    """Primary artist from a credit like "A feat. B" or "A, B"."""
    head = _ARTIST_SPLIT.split(artist, maxsplit=1)[0].strip()
    return head or artist.strip()


# ---------------------------------------------------------------- basic_tags_for


def disc_track_total(release: ReleaseMeta, disc: int | None) -> int | None:
    """Tracks on one disc, None when the release does not list all its tracks."""
    if disc is None or len(release.tracks) < release.total_tracks:
        return None
    return sum(t.disc_number == disc for t in release.tracks) or None


def basic_tags_for(
    track: TrackMeta,
    release: ReleaseMeta | None,
    layout: LayoutMode,
    *,
    full: ReleaseMeta | None = None,
) -> BasicTags:
    """Build the tag set for a track (layout rules: SINGLE, PLAYLIST, compilations).

    On a multi-disc album the track total is that of the disc (user decision 2026-12-21),
    counted in `full` when `release` may lack some tracks of the album.
    """
    if layout is LayoutMode.SINGLE:
        return BasicTags(
            title=track.title,
            artist=track.artist,
            album=track.title,
            album_artist=first_artist(track.artist),
            track_number=None,
            total_tracks=None,
            disc_number=None,
            total_discs=None,
            release_year=None,
        )
    # PLAYLIST: the real album of each track; ALBUM: the album itself.
    rel = track.release if layout is LayoutMode.PLAYLIST else (release or track.release)
    if rel is None:
        return BasicTags(
            title=track.title,
            artist=track.artist,
            album="",
            album_artist="",
            track_number=None,
            total_tracks=None,
            disc_number=None,
            total_discs=None,
            release_year=None,
        )
    multi_disc = rel.total_discs > 1
    return BasicTags(
        title=track.title,
        artist=track.artist,
        album=rel.album,
        album_artist=VARIOUS_ARTISTS if rel.compilation else first_artist(rel.album_artist),
        track_number=track.track_number,
        total_tracks=disc_track_total(full or rel, track.disc_number)
        if multi_disc
        else rel.total_tracks or None,
        disc_number=track.disc_number if multi_disc else None,
        total_discs=rel.total_discs if multi_disc else None,
        release_year=rel.release_year,
        compilation=rel.compilation,
    )


# ---------------------------------------------------------------- helpers


def _open(path: Path) -> tuple[Format, Any]:
    audio = None
    suffix = path.suffix.lower()
    if suffix == ".opus":
        audio = OggOpus(path)
    elif suffix in (".m4a", ".mp4", ".aac"):
        audio = MP4(path)
    elif suffix == ".mp3":
        audio = MP3(path)
    if isinstance(audio, OggOpus):
        return Format.OPUS, audio
    if isinstance(audio, MP4):
        return Format.M4A, audio
    if isinstance(audio, MP3):
        return Format.MP3, audio
    raise ValueError(f"unsupported audio file: {path.name}")


def _load_id3(path: Path) -> ID3:
    try:
        return ID3(path)
    except ID3NoHeaderError:
        return ID3()


def _num_pair(number: int | None, total: int | None) -> str | None:
    if not number:
        return None
    return f"{number}/{total}" if total else str(number)


def _parse_pair(text: str | None) -> tuple[int | None, int | None]:
    if not text:
        return None, None
    left, _, right = str(text).partition("/")
    return _to_int(left), _to_int(right)


def _to_int(text: Any) -> int | None:
    m = re.match(r"\s*(\d+)", str(text)) if text is not None else None
    return int(m.group(1)) if m else None


def _year(text: Any) -> int | None:
    m = re.match(r"\s*(\d{4})", str(text)) if text is not None else None
    return int(m.group(1)) if m else None


def _cover_picture_b64(jpeg: bytes) -> str:
    pic = Picture()
    pic.type = 3  # front cover
    pic.mime = "image/jpeg"
    pic.desc = ""
    pic.data = jpeg
    return base64.b64encode(pic.write()).decode("ascii")


_WRITE_LOCK = threading.Lock()


def _one_writer[**P, T](fn: Callable[P, T]) -> Callable[P, T]:
    """A job and the Library may tag the same album file at once, each in its own thread.
    Each replaces the file with its own changed copy, so one of two writers would be lost."""

    @functools.wraps(fn)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> T:
        with _WRITE_LOCK:
            return fn(*args, **kwargs)

    return wrapper


@contextmanager
def _edit(path: str | Path) -> Iterator[Path]:
    """Copy of the file for mutagen, which rewrites files in place: an interrupted write would
    break the audio. Only mp3 takes a half-written tag without harm (checked 2027-01-01 with
    ffmpeg and mutagen): opus may not open then, m4a tags cannot be read."""
    with paths.edited(path, patch=Path(path).suffix.lower() == ".mp3") as copy:
        try:
            yield copy
        except MutagenError as exc:
            if exc.args and isinstance(exc.args[0], OSError):  # e.g. a full disk
                raise exc.args[0] from exc
            raise


# ---------------------------------------------------------------- write_tags


@_one_writer
def write_tags(path: str | Path, tags: BasicTags, cover_jpeg: bytes | None) -> None:
    """Replace all tags with `tags` (+ cover). Keeps existing ReplayGain tags."""
    with _edit(path) as copy:
        fmt, audio = _open(copy)
        if fmt is Format.OPUS:
            _write_opus(audio, tags, cover_jpeg)
        elif fmt is Format.M4A:
            _write_mp4(audio, tags, cover_jpeg)
        else:
            _write_mp3(copy, tags, cover_jpeg)


def _vorbis_fields(tags: BasicTags) -> dict[str, str]:
    fields = {
        "TITLE": tags.title,
        "ARTIST": tags.artist,
        "ALBUM": tags.album,
        "ALBUMARTIST": tags.album_artist,
        "TRACKNUMBER": str(tags.track_number) if tags.track_number else "",
        "TRACKTOTAL": str(tags.total_tracks) if tags.track_number and tags.total_tracks else "",
        "DATE": str(tags.release_year) if tags.release_year else "",
    }
    if tags.total_discs and tags.total_discs > 1 and tags.disc_number:
        fields["DISCNUMBER"] = str(tags.disc_number)
        fields["DISCTOTAL"] = str(tags.total_discs)
    if tags.compilation:
        fields["COMPILATION"] = "1"
    return {k: v for k, v in fields.items() if v}


def _write_opus(audio: OggOpus, tags: BasicTags, cover_jpeg: bytes | None) -> None:
    kept = [(k.upper(), v) for k, v in (audio.tags or []) if k.upper() in RG_KEYS_R128]
    audio.tags.clear()
    for key, value in _vorbis_fields(tags).items():
        audio.tags[key] = [value]
    if cover_jpeg:
        audio.tags["METADATA_BLOCK_PICTURE"] = [_cover_picture_b64(cover_jpeg)]
    for key, value in kept:
        audio.tags[key] = [value]
    audio.save()


def _write_mp4(audio: MP4, tags: BasicTags, cover_jpeg: bytes | None) -> None:
    if audio.tags is None:
        audio.add_tags()
    kept = {
        k: v
        for k, v in audio.tags.items()
        if k.startswith(_MP4_FREEFORM) and k[len(_MP4_FREEFORM) :].upper() in RG_KEYS_RG
    }
    audio.tags.clear()
    for atom, value in (
        ("\xa9nam", tags.title),
        ("\xa9ART", tags.artist),
        ("\xa9alb", tags.album),
        ("aART", tags.album_artist),
    ):
        if value:
            audio.tags[atom] = [value]
    if tags.track_number:
        audio.tags["trkn"] = [(tags.track_number, tags.total_tracks or 0)]
    if tags.total_discs and tags.total_discs > 1 and tags.disc_number:
        audio.tags["disk"] = [(tags.disc_number, tags.total_discs)]
    if tags.release_year:
        audio.tags["\xa9day"] = [str(tags.release_year)]
    if tags.compilation:
        audio.tags["cpil"] = True
    if cover_jpeg:
        audio.tags["covr"] = [MP4Cover(cover_jpeg, imageformat=MP4Cover.FORMAT_JPEG)]
    audio.tags.update(kept)
    audio.save()


def _write_mp3(path: Path, tags: BasicTags, cover_jpeg: bytes | None) -> None:
    id3 = _load_id3(path)
    kept = [
        f for f in id3.getall("TXXX") if f.desc.upper() in RG_KEYS_RG
    ]  # ReplayGain written by us or another program
    id3.clear()
    for frame_cls, value in (
        (TIT2, tags.title),
        (TPE1, tags.artist),
        (TALB, tags.album),
        (TPE2, tags.album_artist),
    ):
        if value:
            id3.add(frame_cls(encoding=3, text=[value]))
    trck = _num_pair(tags.track_number, tags.total_tracks)
    if trck:
        id3.add(TRCK(encoding=3, text=[trck]))
    if tags.total_discs and tags.total_discs > 1 and tags.disc_number:
        id3.add(TPOS(encoding=3, text=[f"{tags.disc_number}/{tags.total_discs}"]))
    if tags.release_year:
        id3.add(TDRC(encoding=3, text=[str(tags.release_year)]))
    if tags.compilation:
        id3.add(TCMP(encoding=3, text=["1"]))
    if cover_jpeg:
        id3.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="", data=cover_jpeg))
    for frame in kept:
        id3.add(TXXX(encoding=3, desc=frame.desc.upper(), text=list(frame.text)))
    apev2.delete(path)  # before the ID3 save: APEv2 may sit in front of an ID3v1 tag
    id3.save(path, v1=0, v2_version=4)


# ---------------------------------------------------------------- write_replaygain


@_one_writer
def write_replaygain(path: str | Path, values: dict[str, str | int]) -> None:
    """Write only ReplayGain/R128 fields (keys as in replaygain.py), leave others intact."""
    with _edit(path) as p:
        fmt, audio = _open(p)
        allowed = RG_KEYS_R128 if fmt is Format.OPUS else RG_KEYS_RG
        norm = {k.upper(): str(v) for k, v in values.items()}
        bad = sorted(set(norm) - allowed)
        if bad:
            raise ValueError(f"ReplayGain keys not allowed for {fmt.value}: {', '.join(bad)}")
        if not norm:
            return
        if fmt is Format.OPUS:
            for key, value in norm.items():
                audio.tags[key] = [value]
            audio.save()
        elif fmt is Format.M4A:
            if audio.tags is None:
                audio.add_tags()
            for key, value in norm.items():
                for old in [k for k in audio.tags if k.upper() == (_MP4_FREEFORM + key).upper()]:
                    del audio.tags[old]
                audio.tags[_MP4_FREEFORM + key] = [
                    MP4FreeForm(value.encode("utf-8"), dataformat=AtomDataType.UTF8)
                ]
            audio.save()
        else:
            id3 = _load_id3(p)
            for key, value in norm.items():
                for frame in id3.getall("TXXX"):
                    if frame.desc.upper() == key:
                        del id3[frame.HashKey]
                id3.add(TXXX(encoding=3, desc=key, text=[value]))
            id3.save(p, v1=0, v2_version=4)


@_one_writer
def drop_album_gain(path: str | Path) -> None:
    """Remove the album ReplayGain: a copy of an album track saved outside its album."""
    with _edit(path) as p:
        fmt, audio = _open(p)
        if fmt is Format.MP3:
            tags: Any = _load_id3(p)
            gone = [f.HashKey for f in tags.getall("TXXX") if "_ALBUM_" in f.desc.upper()]
        else:
            tags = audio.tags or {}
            gone = [k for k in tags.keys() if "_ALBUM_" in k.upper()]  # noqa: SIM118
        if not gone:
            return
        for key in gone:
            del tags[key]
        if fmt is Format.MP3:
            tags.save(p, v1=0, v2_version=4)
        else:
            audio.save()


# ---------------------------------------------------------------- read_tags


def read_tags(path: str | Path) -> dict:
    """Basic fields + duration_s + format + MusicBrainz ids if another program wrote them.

    Keys: title, artist, album, album_artist, track_number, total_tracks, disc_number,
    total_discs, release_year, compilation, duration_s, format, has_cover,
    mb_release_id, mb_release_group_id, mb_recording_id, replaygain (dict).
    """
    p = paths.ensure_allowed(path)
    fmt, audio = _open(p)
    if fmt is Format.OPUS:
        out = _read_vorbis(audio)
    elif fmt is Format.M4A:
        out = _read_mp4(audio)
    else:
        out = _read_id3(_load_id3(p))
    out["duration_s"] = float(audio.info.length) if audio.info else None
    out["format"] = fmt.value
    return out


def _result(**kw: Any) -> dict:
    keys = (
        "title",
        "artist",
        "album",
        "album_artist",
        "track_number",
        "total_tracks",
        "disc_number",
        "total_discs",
        "release_year",
        "mb_release_id",
        "mb_release_group_id",
        "mb_recording_id",
    )
    out: dict[str, Any] = {k: kw.get(k) for k in keys}
    out["compilation"] = bool(kw.get("compilation"))
    out["has_cover"] = bool(kw.get("has_cover"))
    out["replaygain"] = kw.get("replaygain") or {}
    return out


def _read_vorbis(audio: OggOpus) -> dict:
    t: dict[str, str] = {}
    for key, value in audio.tags or []:
        t.setdefault(key.upper(), value)
    track, track_total = _parse_pair(t.get("TRACKNUMBER"))
    disc, disc_total = _parse_pair(t.get("DISCNUMBER"))
    return _result(
        title=t.get("TITLE"),
        artist=t.get("ARTIST"),
        album=t.get("ALBUM"),
        album_artist=t.get("ALBUMARTIST") or t.get("ALBUM ARTIST"),
        track_number=track,
        total_tracks=track_total or _to_int(t.get("TRACKTOTAL") or t.get("TOTALTRACKS")),
        disc_number=disc,
        total_discs=disc_total or _to_int(t.get("DISCTOTAL") or t.get("TOTALDISCS")),
        release_year=_year(t.get("DATE") or t.get("YEAR")),
        compilation=t.get("COMPILATION", "").strip() == "1",
        has_cover="METADATA_BLOCK_PICTURE" in t or "COVERART" in t,
        mb_release_id=t.get("MUSICBRAINZ_ALBUMID"),
        mb_release_group_id=t.get("MUSICBRAINZ_RELEASEGROUPID"),
        mb_recording_id=t.get("MUSICBRAINZ_TRACKID"),
        replaygain={k: v for k, v in t.items() if k in RG_KEYS_R128 | RG_KEYS_RG},
    )


def _read_mp4(audio: MP4) -> dict:
    tags = audio.tags or {}

    def text(atom: str) -> str | None:
        value = tags.get(atom)
        return str(value[0]) if value else None

    free: dict[str, str] = {}
    for key, value in tags.items():
        if key.startswith("----:") and value:
            name = key.split(":", 2)[2]
            free[name.upper()] = bytes(value[0]).decode("utf-8", "replace")
    trkn = tags.get("trkn") or [(None, None)]
    disk = tags.get("disk") or [(None, None)]
    return _result(
        title=text("\xa9nam"),
        artist=text("\xa9ART"),
        album=text("\xa9alb"),
        album_artist=text("aART"),
        track_number=trkn[0][0] or None,
        total_tracks=trkn[0][1] or None,
        disc_number=disk[0][0] or None,
        total_discs=disk[0][1] or None,
        release_year=_year(text("\xa9day")),
        compilation=bool(tags.get("cpil")),
        has_cover=bool(tags.get("covr")),
        mb_release_id=free.get("MUSICBRAINZ ALBUM ID"),
        mb_release_group_id=free.get("MUSICBRAINZ RELEASE GROUP ID"),
        mb_recording_id=free.get("MUSICBRAINZ TRACK ID"),
        replaygain={k: v for k, v in free.items() if k in RG_KEYS_RG},
    )


def _read_id3(id3: ID3) -> dict:
    def text(frame_id: str) -> str | None:
        frame = id3.get(frame_id)
        return str(frame.text[0]) if frame is not None and frame.text else None

    txxx = {f.desc.upper(): str(f.text[0]) for f in id3.getall("TXXX") if f.text}
    ufid = id3.get("UFID:http://musicbrainz.org")
    track, track_total = _parse_pair(text("TRCK"))
    disc, disc_total = _parse_pair(text("TPOS"))
    return _result(
        title=text("TIT2"),
        artist=text("TPE1"),
        album=text("TALB"),
        album_artist=text("TPE2"),
        track_number=track,
        total_tracks=track_total,
        disc_number=disc,
        total_discs=disc_total,
        release_year=_year(text("TDRC") or text("TYER")),
        compilation=(text("TCMP") or "").strip() == "1",
        has_cover=bool(id3.getall("APIC")),
        mb_release_id=txxx.get("MUSICBRAINZ ALBUM ID"),
        mb_release_group_id=txxx.get("MUSICBRAINZ RELEASE GROUP ID"),
        mb_recording_id=ufid.data.decode("ascii", "replace") if ufid is not None else None,
        replaygain={k: v for k, v in txxx.items() if k in RG_KEYS_RG},
    )


# ---------------------------------------------------------------- cover.jpg


def write_cover_file(album_dir: str | Path, jpeg: bytes, layout: LayoutMode) -> Path | None:
    """Write cover.jpg only for LayoutMode.ALBUM (via paths.py). Returns the path or None."""
    if layout is not LayoutMode.ALBUM:
        return None
    folder = paths.ensure_allowed(album_dir)
    folder.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = paths.create_temp_file(folder, ".cover-", ".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(jpeg)
        return paths.atomic_move(tmp_name, folder / COVER_FILE_NAME, overwrite=True)
    except BaseException:
        paths.safe_unlink(tmp_name)
        raise
