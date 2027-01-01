"""Library: scan, folder hints, duplicates, move, refresh, completeness (T20, priority P).

One folder = one `library_albums` row, also when it holds several formats. Files are
touched only through app/paths.py, tags only through app/tagging.py; MusicBrainz data
comes from app/metadata/musicbrainz.py (fetch_release / match_release, documented there).
File names for "Odśwież metadane" come from naming.build_paths in the helper process.

Opening a folder (native mode only), checked 2026-12-10:
- https://wiki.freedesktop.org/Specifications/file-manager-interface/ : bus name and object
  path /org/freedesktop/FileManager1, interface org.freedesktop.FileManager1, method
  ShowFolders(in as URIs, in s StartupId),
- gdbus(1) https://manpages.debian.org/testing/libglib2.0-bin/gdbus.1.en.html :
  `gdbus call --session --dest NAME --object-path PATH --method IFACE.METHOD ARG...`, each
  argument a serialized GVariant (array of strings: "['file:///x']"; a string may be bare),
- fallback `xdg-open <folder>` (xdg-utils: opens a file or URL in the preferred app).
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import dataclasses
import errno
import functools
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable, Iterable, Iterator
from pathlib import Path
from typing import Any

from mutagen.flac import Picture
from mutagen.id3 import ID3
from mutagen.mp4 import MP4
from mutagen.oggopus import OggOpus

from app import config, covers, db, fetch, links, paths, pool, preview, settings, tagging
from app.i18n import N_, begins_like, localize, plural, tr
from app.metadata import musicbrainz, ytmusic
from app.models import (
    PLAYLISTS_FOLDERS,
    SINGLES_FOLDER,
    BasicTags,
    LayoutMode,
    ReleaseCandidate,
    ReleaseMeta,
    Source,
    TrackMeta,
    error_message,
    to_dict,
)

log = logging.getLogger(__name__)

AUDIO_FORMATS = {".opus": "opus", ".m4a": "m4a", ".mp3": "mp3"}
FORMAT_ORDER = ("opus", "m4a", "mp3")
MEDIA_TYPES = {"opus": "audio/ogg", "m4a": "audio/mp4", "mp3": "audio/mpeg"}
COVER_FILE = tagging.COVER_FILE_NAME
# review reason written by "Sprawdź kompletność"
MISSING_REASON = N_("Brakuje {missing} {word} z wydania w MusicBrainz.")
PAGE_SIZE = 48
MAX_PAGE_SIZE = 200
OPEN_TIMEOUT_S = 10
FETCH_MISSING_WAIT_S = 90.0


class LibraryError(Exception):
    """Error for the API: `code` (machine), `message_pl` (UI), HTTP `status`."""

    def __init__(self, code: str, message_pl: str, status: int = 400) -> None:
        super().__init__(message_pl)
        self.code = code
        self.message_pl = message_pl
        self.status = status


class ChooseRelease(LibraryError):
    """Editions of different sizes fit the files: the user picks one (`choose_release`).

    `releases`: [{"mb_release_id", "release_year", "total_tracks", "total_discs"}].
    """

    def __init__(self, releases: list[dict]) -> None:
        super().__init__(
            "choose_release", tr("Pasuje kilka wydań o różnej liczbie utworów. Wybierz swoje."), 409
        )
        self.releases = releases


# --------------------------------------------------------------------------- helpers


def _now() -> float:
    return time.time()


def _norm(text: str | None) -> str:
    """Comparison key: case/accent/punctuation-insensitive."""
    return musicbrainz.normalize(text or "")


_FEAT_CREDIT = re.compile(
    r"\s*[(\[]\s*(?:feat|ft|featuring)\b[^)\]]*[)\]]|\s+(?:feat|ft|featuring)\b.*$", re.IGNORECASE
)


def _norm_title(text: str | None) -> str:
    """Like _norm, and "DON (feat. X)" (YouTube Music) == "DON" (MusicBrainz)."""
    return _norm(_FEAT_CREDIT.sub("", text or "")) or _norm(text)


def _norm_artist(text: str | None) -> str:
    """Like _norm, and "The Beatles" == "Beatles"."""
    key = _norm(text)
    return key[4:] if key.startswith("the ") else key


def same_album_key(album_artist: str | None, album: str | None) -> tuple[str, str] | None:
    """Equal for two files of one album, by the same rule as find_duplicate(). None when a
    name is missing. Names made of signs only ("+", "÷") are compared as they are."""
    artist_key = _norm_artist(album_artist) or (album_artist or "").strip()
    album_key = _norm(album) or (album or "").strip()
    return (artist_key, album_key) if artist_key and album_key else None


def _root_of(folder: Path) -> Path | None:
    for root in paths.allowed_roots():
        if folder == root or folder.is_relative_to(root):
            return root
    return None


def _disconnected(root: Path) -> LibraryError:
    return LibraryError(
        "disconnected",
        tr(
            "Folder {folder} jest odłączony albo niedostępny. Podłącz dysk i spróbuj ponownie.",
            folder=root,
        ),
        409,
    )


def _lost_root(album_folder: Path) -> Path | None:
    """The music folder of an album when its disk is gone. An empty one counts, as the album
    is there otherwise."""
    root = _root_of(album_folder)
    return None if root is None or _connected(root) else root


def _target_lost(root: Path, *, failed: bool) -> bool:
    """A missing target: its disk is gone, as the folder was there when it was added. An empty
    one may be a formatted disk, so it counts only after a failure and when it held music."""
    try:
        with os.scandir(root):
            pass
    except OSError:
        return True
    if not failed or _connected(root):
        return False
    prefix = f"{str(root).rstrip('/')}/"
    sql = "SELECT 1 FROM library_tracks WHERE substr(path, 1, ?) = ? LIMIT 1"
    return db.query_one(sql, (len(prefix), prefix)) is not None


def _rel_folder(folder_path: str) -> str:
    folder = Path(folder_path)
    root = _root_of(folder)
    if root is None or folder == root:
        return folder.name
    return folder.relative_to(root).as_posix()


def _sorted_formats(formats: Iterable[str]) -> list[str]:
    found = set(formats)
    return [f for f in FORMAT_ORDER if f in found] + sorted(found - set(FORMAT_ORDER))


_files_changing = 0
_CHANGE_LOCK = asyncio.Lock()


@contextlib.contextmanager
def changing_files() -> Iterator[None]:
    """Around moving or tagging album files: the music folder cannot change meanwhile."""
    global _files_changing
    _files_changing += 1
    try:
        yield
    finally:
        _files_changing -= 1


def files_changing() -> bool:
    return _files_changing > 0


def _changes_files[**P, T](fn: Callable[P, Awaitable[T]]) -> Callable[P, Awaitable[T]]:
    """One such operation at a time: a move to a USB stick takes minutes, and another one would
    take its hidden copies for leftovers or work on files that are about to go."""

    @functools.wraps(fn)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> T:
        with changing_files():
            async with _CHANGE_LOCK:
                return await fn(*args, **kwargs)

    return wrapper


def _album_row(album_id: int) -> Any:
    here, params = paths.in_roots_sql("folder_path")
    row = db.query_one(f"SELECT * FROM library_albums WHERE id = ? AND {here}", (album_id, *params))
    if row is None:
        raise LibraryError("not_found", tr("Nie ma takiego albumu w Bibliotece."), 404)
    return row


def _track_rows(album_id: int) -> list[Any]:
    return db.query(
        "SELECT * FROM library_tracks WHERE album_id = ? "
        "ORDER BY COALESCE(disc, 1), COALESCE(track, 9999), path",
        (album_id,),
    )


def _is_audio(path: Path) -> bool:
    return path.suffix.lower() in AUDIO_FORMATS


# --------------------------------------------------------------------------- scan

_scan_task: asyncio.Task | None = None
_scan_stop = threading.Event()
_scan_progress: dict[str, int] | None = None  # {"done", "total"} files of the running scan


def scan_status() -> dict | None:
    """Row of `library_scan`; `progress` is {"done", "total"} once a running scan knows its files."""
    row = db.query_one("SELECT * FROM library_scan WHERE id = 1")
    if row is None:
        return None
    return {k: row[k] for k in row.keys() if k != "id"} | {
        "full": bool(row["full"]),
        "progress": _scan_progress,
    }


def _set_scan(**fields: Any) -> None:
    cols = ", ".join(f"{k} = ?" for k in fields)
    db.execute(f"UPDATE library_scan SET {cols} WHERE id = 1", tuple(fields.values()))


async def scan(*, full: bool = False) -> dict:
    """Read tags of files already in the allowed folders into the library (mutagen).

    Incremental by default: only files not yet in `library_tracks` are read; `full` re-reads
    every file. Files that disappeared are removed, empty albums too, except those of a
    disconnected disk. `.dlad-tmp` and hidden folders are skipped. Returns the stats row
    (as in scan_status()).
    """
    global _scan_progress
    if not scan_running():  # start_scan() cleared it, and a stop may have come since
        _scan_stop.clear()
    db.execute(
        "INSERT INTO library_scan (id, state, full, started_at) VALUES (1, 'running', ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET state = 'running', full = excluded.full, "
        "started_at = excluded.started_at, finished_at = NULL, files = 0, added = 0, "
        "removed = 0, unreadable = 0, error = NULL",
        (int(full), _now()),
    )
    try:
        stats = await asyncio.to_thread(_scan_sync, full)
    except Exception as exc:
        log.exception("Library scan failed")
        _set_scan(state="error", finished_at=_now(), error=f"{type(exc).__name__}: {exc}")
        raise
    finally:
        _scan_progress = None
    state = "cancelled" if _scan_stop.is_set() else "done"
    _set_scan(state=state, finished_at=_now(), **stats)
    return scan_status() or {}


def start_scan(*, full: bool = False) -> dict:
    """Start a scan in the background (no-op when one is running). Returns the status."""
    global _scan_task
    if _scan_task is None or _scan_task.done():
        _scan_stop.clear()
        _scan_task = asyncio.get_running_loop().create_task(_scan_quiet(full))
    return scan_status() or {"state": "running", "full": full}


async def _scan_quiet(full: bool) -> None:
    with contextlib.suppress(Exception):  # logged and stored by scan()
        await scan(full=full)


def scan_running() -> bool:
    return _scan_task is not None and not _scan_task.done()


def cancel_scan() -> dict:
    """Ask a running scan to stop after the folder it is reading. Returns the status."""
    _scan_stop.set()
    return scan_status() or {}


async def stop_scan() -> None:
    """Ask a running scan to stop and wait for it (app shutdown)."""
    _scan_stop.set()
    if _scan_task is not None and not _scan_task.done():
        with contextlib.suppress(Exception, asyncio.CancelledError):
            await _scan_task


def needs_first_scan() -> bool:
    status = scan_status()
    return status is None or status["state"] in ("running", "error", "cancelled")


def _walk_root(root: Path) -> dict[Path, list[Path]]:
    """Audio files per folder below `root` (not directly in it), without hidden/tmp folders."""
    found: dict[Path, list[Path]] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(
            d for d in dirnames if not d.startswith(".") and d != paths.TMP_DIR_NAME
        )
        folder = Path(dirpath)
        # exFAT loses ctime, so a long move could see its own copies taken for old ones.
        if not files_changing():
            paths.remove_stale_copies(folder, filenames)
        if folder == root:
            continue  # loose files in the root are not an album
        files = sorted(folder / f for f in filenames if not f.startswith("."))
        # os.path, not Path: before Python 3.14 Path.is_file() raises on a failing disk.
        audio = [f for f in files if _is_audio(f) and not os.path.islink(f) and os.path.isfile(f)]
        if audio:
            found[folder] = audio
        if _scan_stop.is_set():
            break
    return found


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:  # removed during the scan
        return 0.0


def _layout_for(folder: Path, root: Path) -> str:
    rel = folder.relative_to(root).parts
    if rel and rel[0] in PLAYLISTS_FOLDERS.values():
        return LayoutMode.PLAYLIST.value
    if folder.name == SINGLES_FOLDER:
        return LayoutMode.SINGLE.value
    return LayoutMode.ALBUM.value


def _most_common(values: Iterable[Any]) -> Any:
    counted = Counter(v for v in values if v not in (None, ""))
    return counted.most_common(1)[0][0] if counted else None


def _connected(root: Path) -> bool:
    """False also for an empty folder: that is what an unplugged or unmounted disk leaves.

    The app itself may have made its temporary folder there since."""
    try:
        with os.scandir(root) as entries:
            return any(e.name != paths.TMP_DIR_NAME for e in entries)
    except OSError:
        return False


def _gone(path: Path) -> bool:
    """Not on the disk, or only under another letter case (then the scan has added that file).

    A file that cannot be checked is not gone: its row holds what the files do not (the source
    link, the chosen edition)."""
    try:
        path.stat()
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:
        return False
    try:
        return paths.spelled_on_disk(path) != path
    except (OSError, paths.PathError):  # PathError: a link to a folder outside the library
        return False


def _scan_sync(full: bool) -> dict:
    global _scan_progress
    stats = {"files": 0, "added": 0, "removed": 0, "unreadable": 0}
    roots = paths.allowed_roots()
    offline = {r for r in roots if not _connected(r)}
    known = {r["path"]: r for r in db.query("SELECT id, path, album_id FROM library_tracks")}
    seen: set[str] = set()
    touched: set[int] = set()
    folders = [
        (root, folder, files)
        for root in roots
        if root not in offline
        for folder, files in _walk_root(root).items()
    ]
    total = sum(len(files) for _root, _folder, files in folders)
    for root, folder, files in folders:
        if _scan_stop.is_set():
            break
        _scan_progress = {"done": stats["files"], "total": total}
        stats["files"] += len(files)
        seen.update(str(f) for f in files)
        todo = [f for f in files if full or str(f) not in known]
        read: list[tuple[Path, dict]] = []
        for f in todo:
            try:
                tags = tagging.read_tags(f)
            except Exception as exc:  # broken file, permission, symlink out
                stats["unreadable"] += 1
                log.info("Scan: cannot read %s: %s", f, exc)
                continue
            read.append((f, tags))
        album_id = _scan_store_folder(folder, root, files, read)
        if album_id is not None:
            touched.add(album_id)
            stats["added"] += len(read)
    # Files that disappeared from the scanned roots.
    gone = [
        r
        for p, r in known.items()
        if p not in seen and _root_of(Path(p)) in roots and _gone(Path(p))
    ]
    # Checked again after the files: the disk may have been unplugged during the scan.
    offline |= {r for r in roots if not _connected(r)}
    for root in offline:
        # Any folder holding the file counts, as one music folder may lie inside another.
        kept = [r for r in gone if not Path(r["path"]).is_relative_to(root)]
        if len(kept) < len(gone):
            log.warning("Scan: %s is empty or unavailable, its albums stay in the library", root)
        gone = kept
    if gone and not _scan_stop.is_set():
        with db.tx() as conn:
            for r in gone:
                conn.execute("DELETE FROM library_tracks WHERE id = ?", (r["id"],))
                touched.add(r["album_id"])
        stats["removed"] = len(gone)
    _refresh_albums(touched)
    return stats


def _scan_store_folder(
    folder: Path, root: Path, files: list[Path], read: list[tuple[Path, dict]]
) -> int | None:
    row = db.query_one(
        "SELECT id, origin FROM library_albums WHERE folder_path = ?", (str(folder),)
    )
    if row is None and not read:
        return None
    cover = folder / COVER_FILE
    newest = max((_mtime(f) for f in files), default=0.0) or _now()
    tag_list = [t for _f, t in read]
    album_artist = _most_common(
        t.get("album_artist") or tagging.first_artist(t.get("artist") or "") for t in tag_list
    )
    fields = {
        "album_artist": album_artist,
        "album": _most_common(t.get("album") for t in tag_list),
        "release_year": _most_common(t.get("release_year") for t in tag_list),
        "mb_release_id": _most_common(t.get("mb_release_id") for t in tag_list),
        "mb_release_group_id": _most_common(t.get("mb_release_group_id") for t in tag_list),
    }
    with db.tx() as conn:
        if row is None:
            cur = conn.execute(
                "INSERT INTO library_albums (folder_path, layout, album_artist, album, "
                "release_year, mb_release_id, mb_release_group_id, formats, cover_path, origin, "
                "needs_review, review_reasons, downloaded_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, '[]', ?, 'scan', 0, '[]', ?)",
                (
                    str(folder),
                    _layout_for(folder, root),
                    fields["album_artist"],
                    fields["album"],
                    fields["release_year"],
                    fields["mb_release_id"],
                    fields["mb_release_group_id"],
                    str(cover) if os.path.isfile(cover) else None,
                    newest,
                ),
            )
            album_id = int(cur.lastrowid or 0)
        else:
            album_id = int(row["id"])
            if row["origin"] == "scan" and tag_list:
                conn.execute(
                    "UPDATE library_albums SET album_artist = COALESCE(?, album_artist), "
                    "album = COALESCE(?, album), release_year = COALESCE(?, release_year), "
                    # The user may have picked another edition than the one in the tags.
                    "mb_release_id = COALESCE(mb_release_id, ?), "
                    "mb_release_group_id = COALESCE(mb_release_group_id, ?) WHERE id = ?",
                    (*fields.values(), album_id),
                )
        for f, t in read:
            conn.execute(
                "INSERT INTO library_tracks (album_id, path, format, disc, track, title, artist, "
                "duration_s, mb_recording_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(path) DO UPDATE SET album_id = excluded.album_id, "
                "format = excluded.format, disc = excluded.disc, track = excluded.track, "
                "title = excluded.title, artist = excluded.artist, "
                "duration_s = excluded.duration_s, "
                "mb_recording_id = COALESCE(library_tracks.mb_recording_id, "
                "excluded.mb_recording_id)",
                (
                    album_id,
                    str(f),
                    t["format"],
                    t.get("disc_number"),
                    t.get("track_number"),
                    t.get("title") or f.stem,
                    t.get("artist"),
                    t.get("duration_s"),
                    t.get("mb_recording_id"),
                ),
            )
    return album_id


def _refresh_albums(album_ids: Iterable[int]) -> None:
    """Recompute formats and cover_path; drop albums without tracks."""
    with db.tx() as conn:
        for album_id in album_ids:
            row = conn.execute(
                "SELECT folder_path FROM library_albums WHERE id = ?", (album_id,)
            ).fetchone()
            if row is None:
                continue
            formats = [
                r["format"]
                for r in conn.execute(
                    "SELECT DISTINCT format FROM library_tracks WHERE album_id = ?", (album_id,)
                )
            ]
            if not formats:
                conn.execute("DELETE FROM library_albums WHERE id = ?", (album_id,))
                continue
            cover = Path(row["folder_path"]) / COVER_FILE
            conn.execute(
                "UPDATE library_albums SET formats = ?, cover_path = ? WHERE id = ?",
                (
                    db.dumps(_sorted_formats(formats)),
                    str(cover) if os.path.isfile(cover) else None,
                    album_id,
                ),
            )


# --------------------------------------------------------------------------- hints


def folder_suggestions(q: str, limit: int = 20) -> list[dict]:
    """Existing folders (relative to their root) and exact artist spellings for `q`.

    Items: {"path": "The Beatles/Abbey Road", "kind": "artist"|"folder"}. An "artist" item
    replaces the first segment of `q` with the spelling already in the library
    ("beatles/Abbey Road" -> "The Beatles/Abbey Road").
    """
    q = (q or "").strip().strip("/")
    if not q:
        return []
    folders: list[str] = []
    artists: dict[str, str] = {}
    here, params = paths.in_roots_sql("folder_path")
    for row in db.query(
        f"SELECT folder_path, layout FROM library_albums WHERE {here} "
        "ORDER BY downloaded_at DESC, id DESC",
        params,
    ):
        rel = _rel_folder(row["folder_path"])
        folders.append(rel)
        if row["layout"] != LayoutMode.PLAYLIST.value and "/" in rel:
            artists.setdefault(_norm_artist(rel.split("/", 1)[0]), rel.split("/", 1)[0])
    head, sep, rest = q.partition("/")
    key = _norm_artist(head)
    out: list[dict] = []

    def add(path: str, kind: str) -> None:
        if path != q and all(o["path"] != path for o in out):
            out.append({"path": path, "kind": kind})

    if key:
        exact = artists.get(key)
        if exact is not None and exact != head:
            add(f"{exact}/{rest}" if sep else exact, "artist")
        if not sep:
            for norm, name in sorted(artists.items()):
                if norm != key and norm.startswith(key):
                    add(name, "artist")
    needle = q.casefold()
    for rel in folders:
        if needle in rel.casefold() or (key and _norm_artist(rel).startswith(_norm_artist(q))):
            add(rel, "folder")
    return out[: max(0, limit)]


def _duplicate_info(row: Any) -> dict:
    return {
        "id": row["id"],
        "folder_path": row["folder_path"],
        "formats": db.loads(row["formats"], []),
        "album_artist": row["album_artist"],
        "album": row["album"],
        "origin": row["origin"],
    }


def find_duplicate(album_artist: str, album: str, mb_release_id: str | None) -> dict | None:
    """Album already in the library: same MusicBrainz release, else same artist and title
    (case/accent/punctuation-insensitive, "The X" == "X"). Albums (layout ALBUM) only.

    Returns {"id", "folder_path", "formats", "album_artist", "album", "origin"} or None.
    """
    artist_key = _norm_artist(album_artist)
    album_key = _norm(album)
    here, params = paths.in_roots_sql("folder_path")
    rows = db.query(
        "SELECT id, folder_path, album_artist, album, mb_release_id, formats, origin "
        f"FROM library_albums WHERE layout = 'album' AND {here} ORDER BY id",
        params,
    )

    if mb_release_id:
        for row in rows:
            if row["mb_release_id"] == mb_release_id:
                return _duplicate_info(row)
    if not artist_key or not album_key:
        return None
    for row in rows:
        if _norm_artist(row["album_artist"]) == artist_key and _norm(row["album"]) == album_key:
            return _duplicate_info(row)
    return None


def find_chapter_album(video_id: str | None) -> dict | None:
    """Album cut from this one video (a track per chapter); result as in find_duplicate."""
    if not video_id:
        return None
    here, params = paths.in_roots_sql("folder_path")
    rows = db.query(
        "SELECT id, folder_path, album_artist, album, formats, origin FROM library_albums "
        "WHERE layout = 'album' AND id IN (SELECT album_id FROM library_tracks "
        f"WHERE video_id = ? AND chapter_index >= 0) AND {here} ORDER BY id LIMIT 1",
        (video_id, *params),
    )
    return _duplicate_info(rows[0]) if rows else None


# Fields that differ between tracks of one album: a folder built from them is not the album's.
_TRACK_FIELD_RE = re.compile(r"%\((?:artist|title|track_number|disc_number)\b")


def existing_album_folder(
    album_artist: str,
    album: str,
    mb_release_id: str | None,
    target_root: str | Path,
    template: str,
) -> str | None:
    """Folder (relative to `target_root`) of this album when the library already has it.

    New files join it even when a source spelled the title differently this time. None when
    the folder is gone or in another root, or when the template has no single album folder.
    """
    if not _single_album_folder(template):
        return None
    found = find_duplicate(album_artist, album, mb_release_id)
    if found is None:
        return None
    return _folder_in_root(Path(found["folder_path"]), target_root)


def _single_album_folder(template: str) -> bool:
    dirs, slash, _name = template.rpartition("/")
    return bool(slash) and not _TRACK_FIELD_RE.search(dirs)


def _folder_in_root(folder: Path, target_root: str | Path) -> str | None:
    root = Path(target_root).resolve()
    if folder == root or not folder.is_relative_to(root) or not folder.is_dir():
        return None
    return folder.relative_to(root).as_posix()


# --------------------------------------------------------------------------- listing


def _encode_cursor(downloaded_at: float | None, album_id: int) -> str:
    return f"{downloaded_at or 0!r}_{album_id}"


def _decode_cursor(cursor: str) -> tuple[float, int]:
    try:
        ts, _, ident = cursor.rpartition("_")
        return float(ts), int(ident)
    except ValueError as exc:
        raise LibraryError("bad_cursor", tr("Nieprawidłowy kursor listy.")) from exc


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def list_albums(
    *, q: str = "", review: bool = False, cursor: str | None = None, limit: int = PAGE_SIZE
) -> dict:
    """{"items": [...], "next_cursor": str|None, "total": albums matching `q` and `review`,
    "review_count": int, "scan": scan_status()} newest first."""
    limit = max(1, min(int(limit), MAX_PAGE_SIZE))
    here, here_params = paths.in_roots_sql("folder_path")
    where = [here]
    params: list[Any] = [*here_params]
    if q.strip():
        like = f"%{_escape_like(q.strip())}%"
        where.append(
            "(album_artist LIKE ? ESCAPE '\\' OR album LIKE ? ESCAPE '\\' "
            "OR folder_path LIKE ? ESCAPE '\\')"
        )
        params += [like, like, like]
    if review:
        where.append("needs_review = 1")
    total = db.query_one(
        f"SELECT COUNT(*) AS n FROM library_albums WHERE {' AND '.join(where)}", tuple(params)
    )
    if cursor:
        ts, ident = _decode_cursor(cursor)
        where.append(
            "(COALESCE(downloaded_at, 0) < ? OR (COALESCE(downloaded_at, 0) = ? AND id < ?))"
        )
        params += [ts, ts, ident]
    rows = db.query(
        f"SELECT * FROM library_albums WHERE {' AND '.join(where)} "
        "ORDER BY COALESCE(downloaded_at, 0) DESC, id DESC LIMIT ?",
        (*params, limit + 1),
    )
    more = len(rows) > limit
    rows = rows[:limit]
    counts = await asyncio.to_thread(_track_counts, [r["id"] for r in rows])
    items = [{**await _album_summary(r), "track_count": counts.get(r["id"], 0)} for r in rows]
    last = rows[-1] if rows else None
    return {
        "items": items,
        "next_cursor": _encode_cursor(last["downloaded_at"], last["id"]) if more and last else None,
        "total": int(total["n"]) if total else 0,
        "scan": scan_status(),
        "review_count": int(
            (
                db.query_one(
                    f"SELECT COUNT(*) AS n FROM library_albums WHERE needs_review = 1 AND {here}",
                    here_params,
                )
                or {"n": 0}
            )["n"]
        ),
    }


def _track_identity(t: Any) -> tuple:
    """Same for one track kept in several formats; a file without a title stands for itself."""
    return (t["disc"], t["track"], t["title"] or t["path"], t["artist"])


def _track_counts(album_ids: list[int]) -> dict[int, int]:
    marks = ",".join("?" * len(album_ids))
    seen: dict[int, set[tuple]] = {}
    for t in db.query(
        "SELECT album_id, disc, track, title, artist, path FROM library_tracks "
        f"WHERE album_id IN ({marks})",
        tuple(album_ids),
    ):
        seen.setdefault(t["album_id"], set()).add(_track_identity(t))
    return {album_id: len(tracks) for album_id, tracks in seen.items()}


async def _album_summary(row: Any) -> dict:
    root = _root_of(Path(row["folder_path"]))
    cover_id = await _cover_id(row)
    reasons = db.loads(row["review_reasons"], [])
    return {
        "id": row["id"],
        "folder_path": row["folder_path"],
        "folder": _rel_folder(row["folder_path"]),
        "root": str(root) if root else None,
        "layout": row["layout"],
        "album_artist": row["album_artist"],
        "album": row["album"],
        "release_year": row["release_year"],
        "formats": db.loads(row["formats"], []),
        "origin": row["origin"],
        "needs_review": bool(row["needs_review"]),
        "review_reasons": [localize(r) for r in reasons],
        "incomplete": any(begins_like(r, MISSING_REASON) for r in reasons),
        "downloaded_at": row["downloaded_at"],
        "has_mb": bool(row["mb_release_id"]),
        "cover_thumb_url": covers.thumb_url(cover_id) if cover_id else None,
        "cover_full_url": covers.full_url(cover_id) if cover_id else None,
    }


def _source_url(album_id: int) -> str | None:
    """Link the album was downloaded from (newest job that placed one of its tracks)."""
    row = db.query_one(
        "SELECT p.url FROM job_tracks jt JOIN jobs j ON j.id = jt.job_id "
        "JOIN previews p ON p.id = j.preview_id WHERE jt.final_path IN "
        "(SELECT path FROM library_tracks WHERE album_id = ?) OR jt.track_key IN "
        "(SELECT video_id FROM library_tracks WHERE album_id = ? AND video_id IS NOT NULL) "
        "ORDER BY j.created_at DESC LIMIT 1",
        (album_id, album_id),
    )
    return row["url"] if row else None


async def get_album(album_id: int) -> dict:
    row = _album_row(album_id)
    out = await _album_summary(row)
    tracks = _track_rows(album_id)
    out["track_count"] = len({_track_identity(t) for t in tracks})
    out["mb_release_id"] = row["mb_release_id"]
    out["source_url"] = _source_url(album_id)
    out["tracks"] = [
        {
            "id": t["id"],
            "format": t["format"],
            "disc": t["disc"],
            "track": t["track"],
            "title": t["title"],
            "artist": t["artist"],
            "duration_s": t["duration_s"],
            "file": Path(t["path"]).name,
            "exists": Path(t["path"]).is_file(),
            "audio_url": f"/api/library/{album_id}/tracks/{t['id']}/audio",
        }
        for t in tracks
    ]
    return out


# --------------------------------------------------------------------------- covers


def _embedded_cover(path: Path) -> bytes | None:
    """Picture embedded in an audio file (read-only, mutagen)."""
    try:
        p = paths.ensure_allowed(path)
        suffix = p.suffix.lower()
        if suffix == ".opus":
            tags = OggOpus(p).tags or {}
            pictures = tags.get("METADATA_BLOCK_PICTURE") or []
            return Picture(base64.b64decode(pictures[0])).data if pictures else None
        if suffix == ".m4a":
            covr = (MP4(p).tags or {}).get("covr") or []
            return bytes(covr[0]) if covr else None
        if suffix == ".mp3":
            apic = ID3(p).getall("APIC")
            return apic[0].data if apic else None
    except Exception as exc:
        log.info("Cannot read embedded cover of %s: %s", path, exc)
    return None


def _cover_source(row: Any) -> Path | None:
    if row["cover_path"] and Path(row["cover_path"]).is_file():
        return Path(row["cover_path"])
    first = db.query_one(
        "SELECT path FROM library_tracks WHERE album_id = ? "
        "ORDER BY COALESCE(disc, 1), COALESCE(track, 9999), path LIMIT 1",
        (row["id"],),
    )
    if first and Path(first["path"]).is_file():
        return Path(first["path"])
    return None


async def _cover_id(row: Any) -> str | None:
    """Cover id (app/covers.py) for the grid; cached in library_covers by file stamp."""
    src = await asyncio.to_thread(_cover_source, row)
    if src is None:
        return None
    try:
        st = src.stat()
    except OSError:
        return None
    cached = db.query_one("SELECT * FROM library_covers WHERE album_id = ?", (row["id"],))
    if (
        cached is not None
        and cached["source_path"] == str(src)
        and cached["source_size"] == st.st_size
        and cached["source_mtime"] == st.st_mtime
    ):
        return cached["cover_id"]
    cover_id: str | None = None
    try:
        if _is_audio(src):
            data = await asyncio.to_thread(_embedded_cover, src)
        else:
            data = await asyncio.to_thread(paths.ensure_allowed(src).read_bytes)
        if data:
            jpeg = await asyncio.to_thread(fetch.verify_uploaded_image, data)
            cover_id = (await covers.register_bytes(jpeg, Source.USER)).id
    except Exception as exc:
        log.info("Library cover of album %s unusable: %s", row["id"], exc)
    db.execute(
        "INSERT OR REPLACE INTO library_covers (album_id, source_path, source_size, "
        "source_mtime, cover_id) VALUES (?, ?, ?, ?, ?)",
        (row["id"], str(src), st.st_size, st.st_mtime, cover_id),
    )
    return cover_id


def _basic_from_file(path: Path) -> BasicTags:
    t = tagging.read_tags(path)
    return BasicTags(
        title=t.get("title") or path.stem,
        artist=t.get("artist") or "",
        album=t.get("album") or "",
        album_artist=t.get("album_artist") or "",
        track_number=t.get("track_number"),
        total_tracks=t.get("total_tracks"),
        disc_number=t.get("disc_number"),
        total_discs=t.get("total_discs"),
        release_year=t.get("release_year"),
        compilation=bool(t.get("compilation")),
    )


def _apply_cover_sync(
    row: Any, tracks: list[Any], jpeg: bytes
) -> tuple[str | None, list[str], Path | None]:
    """(path of a written cover.jpg, errors of single files, the music folder whose disk is gone)"""
    errors: list[str] = []
    cover_path: str | None = None
    folder = Path(row["folder_path"])
    if (root := _lost_root(folder)) is not None:
        return None, errors, root
    if row["layout"] == LayoutMode.ALBUM.value:
        try:
            written = tagging.write_cover_file(folder, jpeg, LayoutMode.ALBUM)
        except (OSError, paths.PathError):
            if (root := _lost_root(folder)) is not None:
                return None, errors, root
            raise
        cover_path = str(written) if written else None
    for t in tracks:
        try:
            tagging.write_tags(t["path"], _basic_from_file(Path(t["path"])), jpeg)
        except Exception as exc:
            if (root := _lost_root(folder)) is not None:
                return cover_path, errors, root
            text = _disk_error(exc) if isinstance(exc, OSError) else exc
            errors.append(f"{Path(t['path']).name}: {text}")
    return cover_path, errors, None


@_changes_files
async def set_cover(album_id: int, cover_id: str) -> dict:
    """Use a registered cover: cover.jpg (ALBUM only) + embedded in every track."""
    row = _album_row(album_id)
    if covers.get_candidate(cover_id) is None:
        raise LibraryError("cover_not_found", tr("Nie ma takiej okładki."), 404)
    src = await covers.full_image(cover_id)
    tmp = config.get_config().tmp_dir
    await asyncio.to_thread(tmp.mkdir, parents=True, exist_ok=True)
    dst = tmp / f"library-cover-{album_id}-{os.getpid()}.jpg"
    try:
        await asyncio.to_thread(covers.square_jpeg, src, dst)
        jpeg = await asyncio.to_thread(dst.read_bytes)
    finally:
        await asyncio.to_thread(paths.safe_unlink, dst)
    try:
        cover_path, errors, lost = await asyncio.to_thread(
            _apply_cover_sync, row, _track_rows(album_id), jpeg
        )
    except paths.PathError as exc:
        raise LibraryError("folder_denied", exc.message_pl) from exc
    except OSError as exc:
        raise LibraryError(
            "cover_failed",
            tr("Nie udało się zmienić okładki: {exc}", exc=_disk_error(exc)),
            500,
        ) from exc
    if cover_path:
        db.execute("UPDATE library_albums SET cover_path = ? WHERE id = ?", (cover_path, album_id))
    db.execute("DELETE FROM library_covers WHERE album_id = ?", (album_id,))
    for e in errors:
        log.warning("Cover for album %s: %s", album_id, e)
    if lost is not None:  # only now: cover.jpg may have changed before the disk went
        raise _disconnected(lost)
    out = await get_album(album_id)
    out["errors"] = errors
    return out


# --------------------------------------------------------------------------- move


async def _sanitize_folder(folder: str) -> str:
    """Each segment of a user folder made Windows-safe by naming.sanitize_component."""
    if not isinstance(folder, str) or not folder.strip() or "\x00" in folder:
        raise LibraryError("bad_folder", tr("Podaj nazwę folderu."))
    parts = [p.strip() for p in folder.replace("\\", "/").split("/") if p.strip()]
    if any(p in (".", "..") for p in parts) or not parts:
        raise LibraryError("bad_folder", tr("Folder nie może zawierać „..”."))
    clean: list[str] = []
    for part in parts:
        result = await pool.get_pool().helper("naming.sanitize_component", {"text": part})
        text = result.get("text") if isinstance(result, dict) else None
        if not text:
            raise LibraryError("bad_folder", tr("Nieprawidłowa nazwa: {part}", part=part))
        clean.append(text)
    return "/".join(clean)


def _folder_files(folder: Path) -> list[Path]:
    """Audio files (all formats) and cover.jpg directly in `folder`."""
    if not folder.is_dir():
        return []
    return sorted(
        f
        for f in folder.iterdir()
        if f.is_file() and not f.is_symlink() and (_is_audio(f) or f.name == COVER_FILE)
    )


def _remove_empty_dirs(folder: Path, stop: Path) -> None:
    """Remove `folder` and its empty parents up to (not including) `stop`."""
    current = folder
    while current != stop and current.is_relative_to(stop):
        try:
            paths.ensure_allowed(current)
            with contextlib.suppress(FileNotFoundError):  # mkdir stopped halfway on a full disk
                current.rmdir()  # only when empty
        except (OSError, paths.PathError):
            return
        current = current.parent


def _update_paths(conn: Any, moved: dict[str, str]) -> None:
    """Point library_tracks, archive and job_tracks at the new file paths."""
    # Two steps, as `path` is unique and two files may have swapped their names.
    steps = [(old, f"moving:{old}") for old in moved]
    steps += [(f"moving:{old}", new) for old, new in moved.items()]
    for old, new in steps:
        conn.execute("UPDATE library_tracks SET path = ? WHERE path = ?", (new, old))
        conn.execute("UPDATE archive SET path = ? WHERE path = ?", (new, old))
        conn.execute("UPDATE job_tracks SET final_path = ? WHERE final_path = ?", (new, old))


def _nearest_existing(folder: Path) -> Path:
    while not os.path.lexists(folder):
        folder = folder.parent
    return folder


def _move_files(
    pairs: list[tuple[Path, Path]],
    store: Callable[[], None],
    there: Iterable[tuple[Path, Path]] = (),
) -> None:
    """Move all or nothing: on error moves already done are reverted and the folders made for
    them are removed. `store` saves the new paths; when it fails, the files go back too.

    Files for another filesystem are first all copied under hidden names, and the sources go
    last: when a disk vanishes halfway, nothing has to be brought back from it. What stays there
    is invisible, and the next move into that folder removes it. `there`: pairs whose target
    already holds the same bytes, only the source goes."""
    there = list(there)
    renamed: list[tuple[Path, Path]] = []
    copies: list[tuple[Path, Path, Path]] = []  # source, hidden copy, final name
    placed: list[Path] = []
    existing = {dst.parent: _nearest_existing(dst.parent) for _src, dst in (*pairs, *there)}
    try:
        # Never make a music folder itself, nor any folder later on: it would appear in place of
        # a disk that vanished.
        for folder, stop in existing.items():
            if _root_of(stop) is None:
                raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), str(folder))
            paths.make_folder(folder)
            paths.remove_move_leftovers(folder)
        for src, dst in pairs:
            try:
                paths.rename_file(src, dst)
                renamed.append((src, dst))
            except OSError as exc:
                if exc.errno != errno.EXDEV:
                    raise
                copies.append((src, paths.copy_for_move(src, dst), dst))
        for _src, tmp, dst in copies:
            paths.rename_file(tmp, dst)
            placed.append(dst)
        for folder in dict.fromkeys(dst.parent for dst in (*placed, *(d for _s, d in there))):
            for made in (folder, *folder.parents):
                paths.sync_folder(made)
                if made == existing[folder]:
                    break
        store()
    except BaseException:
        for left in (*placed, *(tmp for _src, tmp, _dst in copies)):
            with contextlib.suppress(Exception):
                paths.safe_unlink(left)
        for src, dst in reversed(renamed):
            with contextlib.suppress(Exception):
                paths.rename_file(dst, src)
        for folder, stop in existing.items():
            _remove_empty_dirs(folder, stop)
        raise
    for src in (*(s for s, _tmp, _dst in copies), *(s for s, _dst in there)):
        try:
            paths.safe_unlink(src)
        except (OSError, paths.PathError) as exc:
            log.warning("Moved, but the old file stays: %s: %s", src, exc)


def _store_move(row: Any, dst: Path, moved: dict[str, str]) -> None:
    with db.tx() as conn:
        _update_paths(conn, moved)
        cover = dst / COVER_FILE
        conn.execute(
            "UPDATE library_albums SET folder_path = ?, cover_path = ? WHERE id = ?",
            (str(dst), str(cover) if cover.is_file() else None, row["id"]),
        )
        conn.execute("DELETE FROM library_covers WHERE album_id = ?", (row["id"],))


def _respell_folder(row: Any, src: Path, name: str) -> Path:
    """Change only the letter case of the album folder on a disk that ignores it."""
    dst = src.with_name(name)
    moved = {str(f): str(dst / f.name) for f in _folder_files(src)}
    paths.rename_dir(src, dst)
    try:
        _store_move(row, dst, moved)
    except BaseException:
        paths.rename_dir(dst, src)
        raise
    return dst


def _disk_error(exc: OSError) -> str:
    return error_message("no_space") if exc.errno == errno.ENOSPC else str(exc)


def _move_sync(row: Any, target_root: Path, rel: str) -> Path:
    src = paths.ensure_allowed(row["folder_path"], allow_data_dir=False)
    if (lost := _lost_root(src)) is not None:
        raise _disconnected(lost)
    if _target_lost(target_root, failed=False):
        raise _disconnected(target_root)
    dst = paths.safe_join(target_root, rel)
    typed_name = dst.name
    dst = paths.spelled_on_disk(dst)
    if dst == src:
        # The disk ignores letter case and only that differs. Files and albums in subfolders
        # would keep the old spelling in the database, so a folder with them stays as it is.
        if typed_name != src.name and not any(e.is_dir() for e in src.iterdir()):
            return _respell_folder(row, src, typed_name)
        raise LibraryError("same_folder", tr("Album już leży w tym folderze."))
    if dst.is_relative_to(src):
        raise LibraryError("bad_folder", tr("Nie można przenieść albumu do jego podfolderu."))
    other = db.query_one(
        "SELECT id FROM library_albums WHERE folder_path = ? AND id != ?", (str(dst), row["id"])
    )
    if other is not None:
        raise LibraryError(
            "folder_taken", tr("Ten folder jest już innym albumem w Bibliotece."), 409
        )
    files = _folder_files(src)
    if not files:
        raise LibraryError("no_files", tr("W folderze albumu nie ma plików do przeniesienia."), 409)
    pairs = [(f, dst / f.name) for f in files]
    # The same file in the new folder: a disk that vanished at the very end of an earlier move
    # left it there.
    there = [(s, d) for s, d in pairs if paths.identical(s, d)]
    if there and paths.same_folder(src, dst):
        there = []
    taken = [d.name for s, d in pairs if (s, d) not in there and os.path.lexists(d)]
    if taken:
        raise LibraryError(
            "collision",
            tr("W nowym folderze są już pliki: {items}.", items=", ".join(taken[:5])),
            409,
        )
    moved = {str(s): str(d) for s, d in pairs}
    missing = [p for p in pairs if p not in there]
    _move_files(missing, lambda: _store_move(row, dst, moved), there)
    old_root = _root_of(src)
    if old_root is not None:
        _remove_empty_dirs(src, old_root)
    return dst


@_changes_files
async def move_album(album_id: int, folder: str, target_root: str | None = None) -> dict:
    """Move every audio file (all formats) and cover.jpg to `folder` (relative to the root)."""
    row = _album_row(album_id)
    current_root = _root_of(Path(row["folder_path"]))
    root_raw = target_root or (str(current_root) if current_root else None)
    if root_raw is None:
        raise LibraryError("folder_denied", tr("Album leży poza dozwolonymi folderami."), 409)
    try:
        root = paths.ensure_allowed(root_raw, allow_data_dir=False)
    except paths.PathError as exc:
        raise LibraryError("folder_denied", exc.message_pl) from exc
    if root not in paths.allowed_roots():
        raise LibraryError("folder_denied", tr("To nie jest dozwolony folder docelowy."))
    rel = await _sanitize_folder(folder)
    try:
        await asyncio.to_thread(_move_sync, row, root, rel)
    except (paths.PathError, OSError) as exc:
        lost = _lost_root(Path(row["folder_path"]))
        full = isinstance(exc, OSError) and exc.errno == errno.ENOSPC
        if lost is None and not full and _target_lost(root, failed=True):
            lost = root
        if lost is not None:
            raise _disconnected(lost) from exc
        if isinstance(exc, paths.PathError):
            raise LibraryError("folder_denied", exc.message_pl) from exc
        raise LibraryError(
            "move_failed",
            tr("Nie udało się przenieść plików: {exc}", exc=_disk_error(exc)),
            500,
        ) from exc
    return await get_album(album_id)


# --------------------------------------------------------------------------- MusicBrainz

_FIELD_LABELS = {
    "album": N_("Album"),
    "album_artist": N_("Wykonawca albumu"),
    "release_year": N_("Rok"),
    "title": N_("Tytuł"),
    "artist": N_("Wykonawca"),
    "track": N_("Numer"),
    "disc": N_("Płyta"),
    "total": N_("Utworów na płycie"),
}


def _disc_hints(tracks: list[Any]) -> musicbrainz.DiscHints:
    """What the tags of these files (one format) say about the size of the whole album."""
    totals: dict[int, int] = {}
    highest: dict[int, int] = {}
    files: Counter[int] = Counter()
    stated = 0
    for lt in tracks:
        try:
            tags = tagging.read_tags(lt["path"])
        except Exception as exc:  # missing or broken file: the other files may still tell
            log.info("MusicBrainz match: cannot read %s: %s", lt["path"], exc)
            continue
        disc = tags.get("disc_number") or 1
        files[disc] += 1
        highest[disc] = max(highest.get(disc, 0), tags.get("track_number") or 0)
        stated = max(stated, tags.get("total_discs") or 0)
        if total := tags.get("total_tracks"):
            totals[disc] = max(totals.get(disc, 0), total)
    return musicbrainz.DiscHints(
        discs=max([1, stated, *files]),
        discs_known=stated > 0,
        totals=totals,
        at_least={disc: max(n, highest[disc]) for disc, n in files.items()},
    )


def _tagged_track_total(hints: musicbrainz.DiscHints) -> int | None:
    """Number of tracks of the whole album from the tags; None when they do not tell it."""
    # The total is that of one disc, so every disc has to be there.
    if len(hints.totals) < hints.discs:
        return None
    return sum(hints.totals.values())


def _reference_release(row: Any, tracks: list[Any]) -> tuple[ReleaseMeta, musicbrainz.DiscHints]:
    """The library album as a ReleaseMeta; it may lack some tracks."""
    fmt = _most_common(t["format"] for t in tracks)
    one = [t for t in tracks if t["format"] == fmt]
    metas = [
        TrackMeta(
            key=f"lib:{t['id']}",
            video_id=t["video_id"] or "",
            chapter_index=None,
            title=t["title"] or "",
            artist=t["artist"] or "",
            duration_s=t["duration_s"],
            track_number=t["track"],
            disc_number=t["disc"],
        )
        for t in one
    ]
    discs = max((t["disc"] or 1 for t in one), default=1)
    hints = _disc_hints(one)
    total = _tagged_track_total(hints)
    reference = ReleaseMeta(
        album=row["album"] or "",
        album_artist=row["album_artist"] or "",
        release_year=row["release_year"],
        total_tracks=max(len(metas), total or 0),
        total_discs=discs,
        compilation=False,
        mb_release_id=None,
        mb_release_group_id=None,
        tracks=metas,
    )
    return reference, hints


def _release_choice(c: ReleaseCandidate) -> dict:
    return {
        "mb_release_id": c.ref,
        "release_year": c.release_year,
        "total_tracks": c.total_tracks,
        "total_discs": c.total_discs,
    }


async def _find_release(row: Any, tracks: list[Any]) -> tuple[ReleaseMeta | None, list[str]]:
    """(release when certain, reasons when not); ChooseRelease when the user has to pick one."""
    reference, hints = await asyncio.to_thread(_reference_release, row, tracks)
    if _tagged_track_total(hints) is None:
        found = await musicbrainz.match_unknown_size(reference, hints)
        if found.choices:
            raise ChooseRelease([_release_choice(c) for c in found.choices])
        return found.release, found.reasons
    match, release = await musicbrainz.match_release(
        reference, prefer_multi_disc=reference.total_discs > 1, incomplete=True
    )
    return (release if match.status == "confident" else None), match.reasons


def _store_release(album_id: int, release: ReleaseMeta) -> None:
    db.execute(
        "UPDATE library_albums SET mb_release_id = ?, mb_release_group_id = ? WHERE id = ?",
        (release.mb_release_id, release.mb_release_group_id, album_id),
    )


def _stored_mbid(row: Any, column: str) -> str | None:
    """The stored MusicBrainz id; None for anything else, as file tags may hold any text there."""
    value = row[column]
    return value if value and musicbrainz.is_mbid(value) else None


async def list_releases(album_id: int) -> dict:
    """Editions the user may switch the album to (nothing changes).

    {"releases": [{"mb_release_id", "release_year", "total_tracks", "total_discs", "current"}]},
    one for each size that fits the files; `current` marks the stored edition.
    """
    row = _album_row(album_id)
    tracks = _track_rows(album_id)
    if not tracks:
        raise LibraryError("no_files", tr("Album nie ma utworów."), 409)
    _require_album(row)
    reference, hints = await asyncio.to_thread(_reference_release, row, tracks)
    current = _stored_mbid(row, "mb_release_id")
    group = _stored_mbid(row, "mb_release_group_id")
    try:
        found = await musicbrainz.editions(reference, hints, group_id=group, current_id=current)
    except fetch.FetchError as exc:
        raise LibraryError("network", tr("MusicBrainz nie odpowiada: {exc}", exc=exc), 502) from exc
    if not found.choices:
        raise LibraryError("no_match", " ".join(found.reasons), 409)
    return {
        "releases": [{**_release_choice(c), "current": c.ref == current} for c in found.choices]
    }


async def choose_release(album_id: int, mb_release_id: str) -> None:
    """Remember the edition picked by the user (after ChooseRelease or from list_releases)."""
    _album_row(album_id)
    try:
        release = await musicbrainz.fetch_release(mb_release_id)
    except fetch.FetchError as exc:
        raise LibraryError("network", tr("MusicBrainz nie odpowiada: {exc}", exc=exc), 502) from exc
    _store_release(album_id, release)


def _require_album(row: Any) -> None:
    if row["layout"] != LayoutMode.ALBUM.value:
        raise LibraryError("not_album", tr("Ta akcja działa tylko dla albumów."))


async def _release_for(row: Any, tracks: list[Any]) -> ReleaseMeta:
    """MusicBrainz release of the album (by stored id, else a confident match)."""
    _require_album(row)
    try:
        if stored := _stored_mbid(row, "mb_release_id"):
            return await musicbrainz.fetch_release(stored)
        release, reasons = await _find_release(row, tracks)
    except fetch.FetchError as exc:
        raise LibraryError("network", tr("MusicBrainz nie odpowiada: {exc}", exc=exc), 502) from exc
    if release is None or not release.mb_release_id:
        raise LibraryError(
            "no_match",
            # Each reason already says that nothing certain was found.
            " ".join(reasons) or tr("Nie znaleziono pewnego wydania w MusicBrainz."),
            409,
        )
    full = await musicbrainz.fetch_release(release.mb_release_id)
    _store_release(row["id"], full)
    return full


def _match_tracks(group: list[Any], release: ReleaseMeta) -> dict[int, TrackMeta]:
    """Library track id -> release track, by recording id, then position, then title."""
    by_rec = {t.mb_recording_id: t for t in release.tracks if t.mb_recording_id}
    by_pos = {(t.disc_number or 1, t.track_number): t for t in release.tracks}
    by_title: dict[str, TrackMeta] = {}
    for t in release.tracks:
        by_title.setdefault(_norm(t.title), t)
    used: set[str] = set()
    out: dict[int, TrackMeta] = {}
    for lt in group:
        candidates = [
            by_rec.get(lt["mb_recording_id"]) if lt["mb_recording_id"] else None,
            by_pos.get((lt["disc"] or 1, lt["track"])) if lt["track"] else None,
            by_title.get(_norm(lt["title"])),
        ]
        for c in candidates:
            if c is not None and c.key not in used:
                used.add(c.key)
                out[lt["id"]] = c
                break
    return out


def _groups(tracks: list[Any]) -> dict[str, list[Any]]:
    out: dict[str, list[Any]] = {}
    for t in tracks:
        out.setdefault(t["format"], []).append(t)
    return out


async def _template() -> str:
    return str(settings.resolve_job_options(None)["template"])


def _current_track_fields(tracks: list[Any]) -> dict[int, dict]:
    """Title, artist, numbers and total from each file's tags; unreadable files are left out."""
    out: dict[int, dict] = {}
    for lt in tracks:
        try:
            t = tagging.read_tags(lt["path"])
        except Exception as exc:  # missing or broken file: the library row stays the reference
            log.info("Refresh: cannot read %s: %s", lt["path"], exc)
            continue
        out[lt["id"]] = {
            "title": t.get("title"),
            "artist": t.get("artist"),
            "track": t.get("track_number"),
            "disc": t.get("disc_number"),
            "total": t.get("total_tracks"),
            "album": t.get("album"),
            "album_artist": t.get("album_artist"),
            "release_year": t.get("release_year"),
        }
    return out


async def _plan_refresh(album_id: int) -> dict:
    row = _album_row(album_id)
    tracks = _track_rows(album_id)
    if not tracks:
        raise LibraryError("no_files", tr("Album nie ma utworów."), 409)
    root = _root_of(Path(row["folder_path"]))
    if root is None:
        raise LibraryError("folder_denied", tr("Album leży poza dozwolonymi folderami."), 409)
    if await asyncio.to_thread(_lost_root, Path(row["folder_path"])) is not None:
        raise _disconnected(root)
    release = await _release_for(row, tracks)
    template = await _template()
    # The album folder keeps its name, like new downloads into it (decision 2026-12-22).
    keep_folder = (
        _folder_in_root(Path(row["folder_path"]), root) if _single_album_folder(template) else None
    )
    album_changes = [
        {"field": f, "label": tr(_FIELD_LABELS[f]), "old": row[f], "new": new}
        for f, new in (
            ("album_artist", release.album_artist),
            ("album", release.album),
            ("release_year", release.release_year),
        )
        if (row[f] or None) != (new or None)
    ]
    planned: list[dict] = []
    unmatched: list[dict] = []
    spelled: dict[Path, Path] = {}
    # Compare with the tags in the files: another program may have changed them since the
    # library row was stored.
    on_disk = await asyncio.to_thread(_current_track_fields, tracks)
    for fmt, group in _groups(tracks).items():
        matched = _match_tracks(group, release)
        metas: list[TrackMeta] = []
        for lt in group:
            mb = matched.get(lt["id"])
            if mb is None:
                unmatched.append({"id": lt["id"], "title": lt["title"], "format": fmt})
                continue
            metas.append(
                dataclasses.replace(
                    mb, key=f"lib:{lt['id']}", video_id=lt["video_id"] or "", release=None
                )
            )
        if not metas:
            continue
        result = await pool.get_pool().helper(
            "naming.build_paths",
            {
                "layout": LayoutMode.ALBUM.value,
                "release": to_dict(release),
                "tracks": [to_dict(m) for m in metas],
                "template": template,
                "ext": fmt,
                "playlist_name": None,
                "folder_override": None,
                "existing": [],
                "collision_policy": "skip",
                "existing_folder": keep_folder,
            },
        )
        if "error" in result:
            raise LibraryError("naming", tr("Nie udało się wyliczyć nazw plików."), 500)
        by_id = {lt["id"]: lt for lt in group}
        for meta in metas:
            lt = by_id[int(meta.key.split(":", 1)[1])]
            cur = on_disk.get(lt["id"], lt)
            new_path = paths.safe_join(root, result["paths"][meta.key]["rel_path"])
            if new_path.parent not in spelled:
                spelled[new_path.parent] = await asyncio.to_thread(
                    paths.spelled_on_disk, new_path.parent
                )
            new_path = spelled[new_path.parent] / new_path.name
            changes = [
                {"field": f, "label": tr(_FIELD_LABELS[f]), "old": old, "new": new}
                for f, old, new in (
                    ("title", cur["title"], meta.title),
                    ("artist", cur["artist"], meta.artist),
                    ("track", cur["track"], meta.track_number),
                    ("disc", cur["disc"], meta.disc_number),
                )
                if (old or None) != (new or None)
            ]
            # The library row holds one album name per folder, but files in it may carry
            # another spelling (OKNOTOK: with and without a colon). A file that matches the
            # row is already covered by the album-wide change.
            if lt["id"] in on_disk:
                changes += [
                    {"field": f, "label": tr(_FIELD_LABELS[f]), "old": cur[f], "new": new}
                    for f, new in (
                        ("album", release.album),
                        ("album_artist", release.album_artist),
                        ("release_year", release.release_year),
                    )
                    if (cur[f] or None) not in ((new or None), (row[f] or None))
                ]
            # Files from before 2026-12-21 have the total of the whole album.
            if release.total_discs > 1 and lt["id"] in on_disk:
                total = tagging.disc_track_total(release, meta.disc_number)
                if cur["total"] != total:
                    changes.append(
                        {
                            "field": "total",
                            "label": tr(_FIELD_LABELS["total"]),
                            "old": cur["total"],
                            "new": total,
                        }
                    )
            planned.append(
                {
                    "id": lt["id"],
                    "format": fmt,
                    "changes": changes,
                    "old_path": lt["path"],
                    "new_path": str(new_path),
                    "meta": meta,
                }
            )
    return {
        "row": row,
        "root": root,
        "release": release,
        "album": album_changes,
        "tracks": planned,
        "unmatched": unmatched,
    }


def _public_plan(plan: dict) -> dict:
    release: ReleaseMeta = plan["release"]
    root: Path = plan["root"]
    tracks = [
        {
            "id": t["id"],
            "format": t["format"],
            "changes": t["changes"],
            "old_name": Path(t["old_path"]).relative_to(root).as_posix(),
            "new_name": Path(t["new_path"]).relative_to(root).as_posix(),
            "renamed": t["old_path"] != t["new_path"],
        }
        for t in plan["tracks"]
    ]
    return {
        "release": {
            "album": release.album,
            "album_artist": release.album_artist,
            "release_year": release.release_year,
            "total_tracks": release.total_tracks,
            "total_discs": release.total_discs,
            "mb_release_id": release.mb_release_id,
        },
        "album": plan["album"],
        "tracks": tracks,
        "unmatched": plan["unmatched"],
        "has_changes": bool(plan["album"]) or any(t["changes"] or t["renamed"] for t in tracks),
    }


async def refresh_diff(album_id: int) -> dict:
    """Differences between the library album and its MusicBrainz release (nothing changes)."""
    return _public_plan(await _plan_refresh(album_id))


def _in_free_order(renames: list[tuple[Path, Path]]) -> list[tuple[Path, Path]]:
    """Renames in an order in which each new name is free. Only a file in a closed circle
    (swapped names, or another letter case on a disk that ignores it) goes through a hidden
    name: a disk that vanishes halfway would leave it there, where no scan sees it."""
    sources = {s for s, _d in renames}
    holder = {d: d if d in sources else paths.spelled_on_disk(d) for _s, d in renames if d.exists()}
    left = list(renames)
    steps: list[tuple[Path, Path]] = []
    while left:
        held = {s for s, _d in left}
        ready = [(s, d) for s, d in left if holder.get(d) not in held]
        if ready:
            steps += ready
            left = [pair for pair in left if pair not in ready]
            continue
        i, (s, d) = next((i, pair) for i, pair in enumerate(left) if pair[0] in sources)
        hidden = s.with_name(f".dlad-refresh-{uuid.uuid4().hex}{s.suffix}")
        steps.append((s, hidden))
        left[i] = (hidden, d)
    return steps


def _apply_sync(plan: dict) -> dict:
    row = plan["row"]
    release: ReleaseMeta = plan["release"]
    old_folder = Path(row["folder_path"])
    errors: list[str] = []
    # 1. new file names, checked before anything changes; the folder follows the renamed tracks
    renames = [(Path(t["old_path"]), Path(t["new_path"])) for t in plan["tracks"]]
    renames = [(s, d) for s, d in renames if s != d]
    new_folder = (
        Path(_most_common(str(Path(t["new_path"]).parent) for t in plan["tracks"]))
        if plan["tracks"]
        else old_folder
    )
    if new_folder != old_folder:
        other = db.query_one(
            "SELECT id FROM library_albums WHERE folder_path = ? AND id != ?",
            (str(new_folder), row["id"]),
        )
        if other is not None:
            raise LibraryError(
                "folder_taken",
                tr("Folder {name} jest już innym albumem.", name=new_folder.name),
                409,
            )
        planned = {Path(t["old_path"]) for t in plan["tracks"]}
        for f in _folder_files(old_folder):
            if f not in planned:
                renames.append((f, new_folder / f.name))  # unmatched tracks and cover.jpg
    sources = {s for s, _d in renames}
    taken = [
        d.name
        for _s, d in renames
        if d.exists() and d not in sources and paths.spelled_on_disk(d) not in sources
    ]
    if taken:
        raise LibraryError(
            "collision", tr("Pliki już istnieją: {items}.", items=", ".join(taken[:5])), 409
        )
    # 2. renames; the library rows change together with the names, or neither does
    moved = {str(s): str(d) for s, d in renames}

    def store() -> None:
        with db.tx() as conn:
            _update_paths(conn, moved)
            for t in plan["tracks"]:
                meta: TrackMeta = t["meta"]
                conn.execute(
                    "UPDATE library_tracks SET title = ?, artist = ?, track = ?, disc = ?, "
                    "mb_recording_id = ? WHERE id = ?",
                    (
                        meta.title,
                        meta.artist,
                        meta.track_number,
                        meta.disc_number,
                        meta.mb_recording_id,
                        t["id"],
                    ),
                )
            cover = new_folder / COVER_FILE
            conn.execute(
                "UPDATE library_albums SET folder_path = ?, album_artist = ?, album = ?, "
                "release_year = ?, mb_release_id = ?, mb_release_group_id = ?, cover_path = ? "
                "WHERE id = ?",
                (
                    str(new_folder),
                    release.album_artist,
                    release.album,
                    release.release_year,
                    release.mb_release_id,
                    release.mb_release_group_id,
                    str(cover) if cover.is_file() else None,
                    row["id"],
                ),
            )
            conn.execute("DELETE FROM library_covers WHERE album_id = ?", (row["id"],))

    _move_files(_in_free_order(renames), store)
    if new_folder != old_folder:
        root = _root_of(old_folder)
        if root is not None:
            _remove_empty_dirs(old_folder, root)
    # 3. tags last, in the files under their new names: a failed rename leaves the files as they
    # were, and a failed tag leaves no row with an old path
    for t in plan["tracks"]:
        path = Path(t["new_path"])
        try:
            tags = tagging.basic_tags_for(t["meta"], release, LayoutMode.ALBUM)
            tagging.write_tags(path, tags, _embedded_cover(path))  # ReplayGain stays too
        except Exception as exc:
            if (lost := _lost_root(path)) is not None:
                errors.append(_disconnected(lost).message_pl)
                break
            errors.append(tr("{name}: tagi: {exc}", name=path.name, exc=exc))
    return {"errors": errors, "renamed": len(moved)}


@_changes_files
async def refresh_apply(album_id: int) -> dict:
    """Write the MusicBrainz data into tags and file names (no new download)."""
    plan = await _plan_refresh(album_id)
    try:
        result = await asyncio.to_thread(_apply_sync, plan)
    except (paths.PathError, OSError) as exc:
        if (lost := _lost_root(Path(plan["row"]["folder_path"]))) is not None:
            raise _disconnected(lost) from exc
        if isinstance(exc, paths.PathError):
            raise LibraryError("folder_denied", exc.message_pl) from exc
        raise LibraryError(
            "move_failed", tr("Nie udało się zmienić nazw plików: {exc}", exc=exc), 500
        ) from exc
    out = await get_album(album_id)
    out["errors"] = result["errors"]
    out["renamed"] = result["renamed"]
    return out


# --------------------------------------------------------------------------- completeness


def _set_missing_reason(row: Any, missing: int) -> None:
    reasons = [r for r in db.loads(row["review_reasons"], []) if not begins_like(r, MISSING_REASON)]
    if missing:
        word = plural(missing, "utworu", "utworów", "utworów")
        reasons.append(tr(MISSING_REASON, missing=missing, word=word))
    db.execute(
        "UPDATE library_albums SET review_reasons = ?, needs_review = ? WHERE id = ?",
        (db.dumps(reasons), int(bool(reasons)), row["id"]),
    )


async def completeness(album_id: int) -> dict:
    """Compare tracks on disk with the MusicBrainz release; marks "Do sprawdzenia" on gaps.

    {"total", "present", "missing": [{"disc", "track", "title", "artist", "duration_s",
    "mb_recording_id", "formats"}], "release", "can_fetch_missing"}. `formats` lists the
    formats in which the track is missing (a folder may hold several formats).
    """
    row = _album_row(album_id)
    tracks = _track_rows(album_id)
    release = await _release_for(row, tracks)
    present_files = [t for t in tracks if Path(t["path"]).is_file()]
    groups = _groups(present_files) or {f: [] for f in db.loads(row["formats"], [])}
    have: dict[str, set[str]] = {}
    for fmt, group in groups.items():
        for mb in _match_tracks(group, release).values():
            have.setdefault(mb.key, set()).add(fmt)
    missing = []
    for mb in release.tracks:
        lacking = [f for f in _sorted_formats(groups) if f not in have.get(mb.key, set())]
        if lacking:
            missing.append(
                {
                    "disc": mb.disc_number,
                    "track": mb.track_number,
                    "title": mb.title,
                    "artist": mb.artist,
                    "duration_s": mb.duration_s,
                    "mb_recording_id": mb.mb_recording_id,
                    "formats": lacking,
                }
            )
    _set_missing_reason(_album_row(album_id), len(missing))
    return {
        "total": len(release.tracks),
        "present": len(release.tracks) - len(missing),
        "missing": missing,
        "release": {
            "album": release.album,
            "album_artist": release.album_artist,
            "mb_release_id": release.mb_release_id,
        },
        "can_fetch_missing": bool(missing) and _source_url(album_id) is not None,
    }


async def _album_link(url: str, tracks: list[Any]) -> str:
    """The link that holds the whole album: for an album saved from the link of one song,
    the album of that song. An album cut from a video by chapters keeps the video.
    """
    link = links.classify(url)
    if link.kind is not links.LinkKind.VIDEO or link.video_id is None:
        return url
    if any(t["chapter_index"] is not None for t in tracks):
        return url
    browse_id = await ytmusic.track_album_id(link.video_id)
    return f"https://{links.MUSIC_HOST}/browse/{browse_id}" if browse_id else url


async def fetch_missing(album_id: int) -> dict:
    """ "Dobierz brakujące": a new preview of the album link with only the missing tracks
    selected. Returns {"preview_id", "selected": n}. Tracks already in the archive would be
    skipped by the job anyway, so a partial match only costs a few extra checks.
    """
    info = await completeness(album_id)
    if not info["missing"]:
        raise LibraryError("complete", tr("Album jest kompletny."), 409)
    url = _source_url(album_id)
    if url is None:
        raise LibraryError(
            "no_source",
            tr("Nie wiadomo, skąd pobrano ten album. Dodaj go na ekranie „Pobieranie”."),
            409,
        )
    url = await _album_link(url, _track_rows(album_id))
    preview_id = await preview.create_preview(url, allow_duplicate=True)
    deadline = time.monotonic() + FETCH_MISSING_WAIT_S
    p = preview.get_preview(preview_id)
    while p is not None and not p.tracks and time.monotonic() < deadline:
        await asyncio.sleep(0.5)
        p = preview.get_preview(preview_id)
    if p is None or not p.tracks:
        return {"preview_id": preview_id, "selected": None}
    # The preview downloads one format at a time, so it selects the tracks missing in its
    # format and follows format changes (a format the album lacks: every track is missing).
    formats = set(db.loads(_album_row(album_id)["formats"], []))
    formats.update(f for m in info["missing"] for f in m["formats"])
    missing: dict[str, list[str]] = {}
    for fmt in _sorted_formats(formats):
        lacking = [m for m in info["missing"] if fmt in m["formats"]]
        recs = {m["mb_recording_id"] for m in lacking if m["mb_recording_id"]}
        titles = {_norm_title(m["title"]) for m in lacking}
        missing[fmt] = [
            t.key
            for t in p.tracks
            if (t.mb_recording_id and t.mb_recording_id in recs) or _norm_title(t.title) in titles
        ]
    if not any(missing.values()):
        return {"preview_id": preview_id, "selected": None}
    p = await preview.select_missing(preview_id, missing)
    return {"preview_id": preview_id, "selected": sum(t.selected for t in p.tracks) or None}


# --------------------------------------------------------------------------- archive, open


def remove_from_archive(album_id: int) -> dict:
    """Forget the album's downloads, so the same tracks can be downloaded again."""
    _album_row(album_id)
    with db.tx() as conn:
        cur = conn.execute(
            "DELETE FROM archive WHERE album_id = ? OR path IN "
            "(SELECT path FROM library_tracks WHERE album_id = ?)",
            (album_id, album_id),
        )
    return {"removed": cur.rowcount}


def audio_file(album_id: int, track_id: int) -> tuple[Path, str]:
    """(checked path, media type) of a library track for playback."""
    row = db.query_one(
        "SELECT path, format FROM library_tracks WHERE id = ? AND album_id = ?",
        (track_id, album_id),
    )
    if row is None:
        raise LibraryError("not_found", tr("Nie ma takiego utworu."), 404)
    try:
        path = paths.ensure_allowed(row["path"], allow_data_dir=False)
    except paths.PathError as exc:
        raise LibraryError("folder_denied", exc.message_pl, 403) from exc
    fmt = AUDIO_FORMATS.get(path.suffix.lower())
    if fmt is None:
        raise LibraryError("not_audio", tr("To nie jest plik audio."), 403)
    if not path.is_file():
        raise LibraryError("missing_file", tr("Pliku nie ma już na dysku."), 404)
    return path, MEDIA_TYPES[fmt]


def _open_sync(folder: Path) -> str:
    uri = folder.as_uri()  # percent-encoded, so no quote can break the GVariant string
    gdbus = shutil.which("gdbus")
    if gdbus:
        try:
            done = subprocess.run(
                [
                    gdbus,
                    "call",
                    "--session",
                    "--dest",
                    "org.freedesktop.FileManager1",
                    "--object-path",
                    "/org/freedesktop/FileManager1",
                    "--method",
                    "org.freedesktop.FileManager1.ShowFolders",
                    f"['{uri}']",
                    "",
                ],
                capture_output=True,
                timeout=OPEN_TIMEOUT_S,
                check=False,
            )
            if done.returncode == 0:
                return "dbus"
            log.info("gdbus ShowFolders failed: %s", done.stderr.decode(errors="replace")[:300])
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.info("gdbus ShowFolders failed: %s", exc)
    opener = shutil.which("xdg-open")
    if opener is None:
        raise LibraryError("no_opener", tr("Nie można otworzyć menedżera plików."), 501)
    try:
        subprocess.run(
            [opener, str(folder)],
            capture_output=True,
            timeout=OPEN_TIMEOUT_S,
            check=True,
            start_new_session=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise LibraryError("open_failed", tr("Nie udało się otworzyć folderu."), 500) from exc
    return "xdg-open"


async def open_folder(album_id: int) -> dict:
    """Show the album folder in the file manager (native mode only)."""
    row = _album_row(album_id)
    if config.get_config().mode != "native":
        raise LibraryError(
            "container_mode", tr("W trybie kontenerowym skopiuj ścieżkę folderu."), 409
        )
    try:
        folder = paths.ensure_allowed(row["folder_path"], allow_data_dir=False)
    except paths.PathError as exc:
        raise LibraryError("folder_denied", exc.message_pl, 403) from exc
    if not folder.is_dir():
        raise LibraryError("missing_folder", tr("Folderu albumu nie ma już na dysku."), 404)
    method = await asyncio.to_thread(_open_sync, folder)
    return {"ok": True, "method": method}
