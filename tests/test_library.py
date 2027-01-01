"""Library (T20): scan, hints, duplicates, move, refresh, completeness, archive, audio, open.

Audio files are generated sine files (conftest), MusicBrainz data comes from the fixtures
in tests/fixtures/musicbrainz (no network). File names run through the real naming code
(helper function called in-process).
"""

from __future__ import annotations

import asyncio
import errno
import io
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import mutagen
import pytest
from PIL import Image

from app import config, covers, db, library, paths, pool, preview, tagging
from app.metadata import musicbrainz, ytmusic
from app.models import BasicTags, Preview, Source, TrackMeta
from app.worker import entry
from tests.api_client import api_client

MB_FIXTURES = Path(__file__).parent / "fixtures" / "musicbrainz"
RELEASE_ID = "2f1af2dd-854f-5eab-bda6-22e350e96776"  # "Two Rooms", Nora Bright, 2 discs


class HelperPool:
    """Only the helper process: runs naming in-process."""

    async def helper(self, fn: str, payload: dict) -> dict:
        return await asyncio.to_thread(entry.run_helper, fn, payload)


@pytest.fixture
def lib(database: config.Config, monkeypatch: pytest.MonkeyPatch) -> Iterator[config.Config]:
    pool.set_pool(HelperPool())  # type: ignore[arg-type]

    async def fetch_release(mbid: str):
        data = json.loads((MB_FIXTURES / f"release_{mbid}.json").read_text(encoding="utf-8"))
        return musicbrainz.release_from_json(data)

    monkeypatch.setattr(musicbrainz, "fetch_release", fetch_release)
    yield database
    pool.set_pool(None)


def _put(
    src: Path,
    dst: Path,
    *,
    title: str,
    artist: str = "nora bright",
    album: str = "Two Rooms",
    track: int | None = None,
    total: int = 3,
    cover: bytes | None = None,
) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    tags = BasicTags(
        title=title,
        artist=artist,
        album=album,
        album_artist=artist,
        track_number=track,
        total_tracks=total if track else None,
        disc_number=None,
        total_discs=None,
        release_year=None,
    )
    tagging.write_tags(dst, tags, cover)
    return dst


def _jpeg(color: str = "red", size: int = 64) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (size, size), color).save(buf, "JPEG")
    return buf.getvalue()


def _two_rooms(lib_root: Path, sine: dict[str, Path]) -> Path:
    folder = lib_root / "nora bright" / "Two Rooms"
    _put(sine["opus"], folder / "01 - room one.opus", title="room one", track=1)
    _put(sine["opus"], folder / "02 - Hall.opus", title="Hall", track=2)
    _put(sine["mp3"], folder / "01 - room one.mp3", title="room one", track=1)
    (folder / "cover.jpg").write_bytes(_jpeg())
    return folder


def _scan() -> dict:
    return asyncio.run(library.scan())


def _album_id(folder: Path) -> int:
    row = db.query_one("SELECT id FROM library_albums WHERE folder_path = ?", (str(folder),))
    assert row is not None
    return int(row["id"])


# ---------------------------------------------------------------- scan


def test_scan_reads_tags_one_entry_per_folder(lib: config.Config, sine_files) -> None:
    folder = _two_rooms(lib.library, sine_files)
    tmp = lib.library / ".dlad-tmp" / "job1"
    _put(sine_files["opus"], tmp / "x.opus", title="partial")
    _put(sine_files["mp3"], lib.library / "loose.mp3", title="loose")

    stats = _scan()

    assert stats["state"] == "done"
    assert stats["files"] == 3 and stats["added"] == 3
    albums = db.query("SELECT * FROM library_albums")
    assert len(albums) == 1
    a = albums[0]
    assert a["folder_path"] == str(folder)
    assert a["origin"] == "scan" and a["layout"] == "album"
    assert a["album_artist"] == "nora bright" and a["album"] == "Two Rooms"
    assert json.loads(a["formats"]) == ["opus", "mp3"]
    assert a["cover_path"] == str(folder / "cover.jpg")
    titles = sorted(r["title"] for r in db.query("SELECT title FROM library_tracks"))
    assert titles == ["Hall", "room one", "room one"]


def test_scan_is_incremental_and_drops_missing_files(lib: config.Config, sine_files) -> None:
    folder = _two_rooms(lib.library, sine_files)
    _scan()
    again = _scan()
    assert again["added"] == 0
    assert db.query_one("SELECT COUNT(*) AS n FROM library_tracks")["n"] == 3

    (folder / "02 - Hall.opus").unlink()
    stats = _scan()
    assert stats["removed"] == 1
    assert db.query_one("SELECT COUNT(*) AS n FROM library_tracks")["n"] == 2

    for f in folder.iterdir():
        f.unlink()
    _scan()
    assert db.query("SELECT * FROM library_albums") == []


def _unplug(root: Path) -> None:
    """What Docker and an unmounted disk leave: an empty folder in place of the library."""
    root.rename(root.with_name("unplugged"))
    root.mkdir()


def _plug_in(root: Path) -> None:
    if root.exists():
        root.rmdir()
    root.with_name("unplugged").rename(root)


def _rows() -> tuple[list[dict], list[dict]]:
    albums = db.query("SELECT * FROM library_albums ORDER BY id")
    tracks = db.query("SELECT * FROM library_tracks ORDER BY id")
    return [dict(r) for r in albums], [dict(r) for r in tracks]


def _contents(folder: Path) -> dict[str, bytes]:
    return {f.name: f.read_bytes() for f in sorted(folder.iterdir())}


@pytest.mark.parametrize("mount_point", ["empty", "missing", "file", "temporary folder"])
def test_scan_keeps_the_albums_of_an_unplugged_disk(
    lib: config.Config, sine_files, caplog, mount_point: str
) -> None:
    _two_rooms(lib.library, sine_files)
    _scan()
    db.execute("UPDATE library_albums SET mb_release_id = ?", (RELEASE_ID,))
    before = _rows()

    _unplug(lib.library)
    if mount_point == "temporary folder":  # a download tried while the disk was away
        (lib.library / ".dlad-tmp" / "job1").mkdir(parents=True)
    elif mount_point != "empty":
        lib.library.rmdir()
    if mount_point == "file":
        lib.library.write_text("")
    with caplog.at_level("INFO", logger="app.library"):
        stats = _scan()

    assert (stats["state"], stats["removed"]) == ("done", 0)
    assert _rows() == before
    assert str(lib.library) in caplog.text

    if mount_point == "file":
        lib.library.unlink()
    if mount_point == "temporary folder":
        shutil.rmtree(lib.library / ".dlad-tmp")
    _plug_in(lib.library)
    stats = _scan()
    assert (stats["added"], stats["removed"]) == (0, 0)
    assert _rows() == before


def test_scan_says_nothing_about_an_empty_folder_without_albums(lib: config.Config, caplog) -> None:
    with caplog.at_level("INFO", logger="app.library"):
        _scan()
    assert caplog.text == ""


def test_scan_drops_albums_when_the_folder_holds_anything_else(
    lib: config.Config, sine_files
) -> None:
    folder = _two_rooms(lib.library, sine_files)
    _scan()
    shutil.rmtree(folder.parent)
    (lib.library / ".hidden").write_text("")
    (lib.library / ".dlad-tmp").mkdir()

    assert _scan()["removed"] == 3
    assert _rows() == ([], [])


def test_scan_keeps_the_albums_of_a_disk_unplugged_meanwhile(
    lib: config.Config, sine_files, monkeypatch
) -> None:
    _two_rooms(lib.library, sine_files)
    _scan()
    before = _rows()
    walk = library._walk_root

    def unplugged(root: Path) -> dict[Path, list[Path]]:
        if root == lib.library:
            _unplug(root)
        return walk(root)

    monkeypatch.setattr(library, "_walk_root", unplugged)
    assert _scan()["removed"] == 0
    assert _rows() == before


@pytest.mark.parametrize("library_is", ["outer", "inner"])
def test_scan_with_a_music_folder_inside_another(
    lib: config.Config, sine_files, library_is: str
) -> None:
    outer = lib.library
    inner = outer / "usb"
    roots = (outer, inner) if library_is == "outer" else (inner, outer)
    lib.config_file.write_text(
        f'mode = "native"\nlibrary = "{roots[0]}"\nfolders = ["{roots[1]}"]\n', encoding="utf-8"
    )
    config.reset_config_cache()
    for folder in (outer / "A" / "Kept", outer / "A" / "Deleted", inner / "B" / "On the stick"):
        _put(sine_files["opus"], folder / "01.opus", title="t", album=folder.name)
    _scan()

    def albums() -> set[str]:
        return {Path(r["folder_path"]).name for r in db.query("SELECT * FROM library_albums")}

    assert albums() == {"Kept", "Deleted", "On the stick"}

    shutil.rmtree(inner / "B")
    shutil.rmtree(outer / "A" / "Deleted")
    _scan()
    assert albums() == {"Kept", "On the stick"}

    # Nothing but the mount point of the inner folder is left: the outer one is not empty.
    shutil.rmtree(outer / "A")
    _scan()
    assert albums() == {"On the stick"}


@pytest.mark.parametrize("code", [errno.EIO, errno.ENOTCONN, errno.ESTALE, errno.EACCES])
@pytest.mark.parametrize("broken", ["library", "album", "file"])
def test_scan_keeps_what_the_disk_fails_to_read(
    lib: config.Config, sine_files, monkeypatch, broken: str, code: int
) -> None:
    folder = _two_rooms(lib.library, sine_files)
    other = _put(sine_files["opus"], lib.folders[0] / "A" / "B" / "01.opus", title="t")
    _scan()
    before = _rows()
    other.unlink()
    bad = {"library": lib.library, "album": folder, "file": folder / "02 - Hall.opus"}[broken]

    def failing(func: Any) -> Any:
        def call(path: Any = ".", *args: Any, **kwargs: Any) -> Any:
            if isinstance(path, (str, os.PathLike)) and Path(path).is_relative_to(bad):
                raise OSError(code, os.strerror(code), str(path))
            return func(path, *args, **kwargs)

        return call

    with monkeypatch.context() as m:
        for name in ("stat", "lstat", "scandir", "listdir"):
            m.setattr(os, name, failing(getattr(os, name)))
        stats = _scan()

    assert (stats["state"], stats["removed"]) == ("done", 1)  # the scan still does its work
    assert _rows() == (before[0][:1], before[1][:3])


def test_scan_keeps_an_album_moved_out_and_linked(lib: config.Config, sine_files, tmp_path) -> None:
    folder = _two_rooms(lib.library, sine_files)
    _put(sine_files["opus"], folder.parent / "Gone" / "01.opus", title="t", album="Gone")
    _scan()
    shutil.rmtree(folder.parent / "Gone")
    shutil.move(folder, tmp_path / "other disk")
    folder.symlink_to(tmp_path / "other disk")

    stats = _scan()

    assert (stats["state"], stats["removed"]) == ("done", 1)
    assert [r["folder_path"] for r in _rows()[0]] == [str(folder)]
    assert len(_rows()[1]) == 3


def test_scan_keeps_an_album_in_a_folder_that_cannot_be_listed(
    lib: config.Config, sine_files, monkeypatch
) -> None:
    folder = _two_rooms(lib.library, sine_files)
    _scan()
    before = _rows()

    def denied(func: Any) -> Any:
        def call(path: Any = ".") -> Any:
            if Path(path) == folder:
                raise PermissionError(errno.EACCES, "Permission denied", str(path))
            return func(path)

        return call

    with monkeypatch.context() as m:
        for name in ("scandir", "listdir"):
            m.setattr(os, name, denied(getattr(os, name)))
        stats = _scan()

    assert (stats["state"], stats["removed"]) == ("done", 0)
    assert _rows() == before


def test_scan_removes_old_copies_of_interrupted_writes(
    lib: config.Config, sine_files, monkeypatch, caplog
) -> None:
    folder = _two_rooms(lib.library, sine_files)
    empty = lib.library / "X"
    empty.mkdir()
    code = "0123456789abcdef" * 2
    stuck = folder / f".dlad-{code[::-1]}.dlad-part"
    ours = [folder / f".dlad-{code}.dlad-part", empty / f".dlad-move-{code}.dlad-part", stuck]
    similar = [
        ".dlad-note.txt",
        "x.dlad-part",
        f".dlad-{code[1:]}.dlad-part",
        f".dlad-{code}0.dlad-part",
        f".dlad-{code.upper()}.dlad-part",
        f".dlad-move-{code}.dlad-part.opus",
        f".dlad-{code}.dlad-part\n",
    ]
    for path in (*ours, *(folder / name for name in similar)):
        path.write_bytes(b"half")
        os.utime(path, (1, 1))  # a copy gets the time of its source, however old
    link, inner = (folder / f".dlad-{c * 32}.dlad-part" for c in "ab")
    link.symlink_to(folder / "cover.jpg")
    inner.mkdir()
    before = _names(lib.library)
    _scan()
    assert _names(lib.library) == before  # written just now

    now, unlink = time.time(), paths.safe_unlink

    def refuse(path: Any) -> bool:
        if Path(path) == stuck:
            raise OSError(errno.EIO, "Input/output error")
        return unlink(path)

    monkeypatch.setattr(paths, "safe_unlink", refuse)
    monkeypatch.setattr(paths.time, "time", lambda: now + 25 * 3600)
    with library.changing_files():  # exFAT forgets when a copy was made, a move may be running
        _scan()
    assert _names(lib.library) == before

    assert _scan()["state"] == "done"

    gone = {p.relative_to(lib.library).as_posix() for p in ours if p != stuck}
    assert _names(lib.library) == [name for name in before if name not in gone]
    assert stuck.name in caplog.text
    assert len(_rows()[1]) == 3


def test_scan_layouts_for_singles_and_playlists(lib: config.Config, sine_files) -> None:
    _put(sine_files["opus"], lib.library / "Artist" / "Single" / "Song.opus", title="Song")
    _put(sine_files["opus"], lib.library / "Playlisty" / "Mix" / "01 - A - B.opus", title="B")
    _scan()
    layouts = {
        Path(r["folder_path"]).name: r["layout"]
        for r in db.query("SELECT folder_path, layout FROM library_albums")
    }
    assert layouts == {"Single": "single", "Mix": "playlist"}


def test_first_start_scan_runs_in_background(lib: config.Config, sine_files) -> None:
    _two_rooms(lib.library, sine_files)
    assert library.needs_first_scan()

    async def run() -> None:
        library.start_scan()
        assert library.scan_running()
        await library.stop_scan()  # waits for the task

    asyncio.run(run())
    status = library.scan_status()
    assert status is not None and status["state"] in ("done", "cancelled")


def test_scan_reports_progress_and_stops_on_request(
    lib: config.Config, sine_files, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("A", "B", "C"):
        _put(sine_files["opus"], lib.library / "Artist" / name / "01.opus", title="t", album=name)
    client = api_client()
    seen: list[dict] = []
    read_tags = tagging.read_tags

    def read_and_stop(path: Path) -> dict:
        status = library.scan_status()
        assert status is not None
        seen.append(status["progress"])
        if len(seen) == 2:
            assert client.delete("/api/library/scan").status_code == 202
        return read_tags(path)

    monkeypatch.setattr(tagging, "read_tags", read_and_stop)
    stats = _scan()

    assert seen == [{"done": 0, "total": 3}, {"done": 1, "total": 3}]
    assert stats["state"] == "cancelled" and stats["added"] == 2
    assert stats["progress"] is None
    # Albums read before the stop are complete.
    formats = [json.loads(r["formats"]) for r in db.query("SELECT formats FROM library_albums")]
    assert formats == [["opus"], ["opus"]]


# ---------------------------------------------------------------- hints, duplicates


def test_folder_suggestions_offer_exact_artist_spelling(lib: config.Config, sine_files) -> None:
    _put(sine_files["opus"], lib.library / "The Beatles" / "Abbey Road" / "01.opus", title="x")
    _put(sine_files["opus"], lib.library / "Radiohead" / "OK Computer" / "01.opus", title="y")
    _scan()

    items = library.folder_suggestions("beatles/Help!")
    assert items[0] == {"path": "The Beatles/Help!", "kind": "artist"}

    paths = [i["path"] for i in library.folder_suggestions("radio")]
    assert "Radiohead" in paths and "Radiohead/OK Computer" in paths
    assert library.folder_suggestions("") == []


def test_folders_endpoint(lib: config.Config, sine_files) -> None:
    _put(sine_files["opus"], lib.library / "Radiohead" / "OK Computer" / "01.opus", title="y")
    _scan()
    r = api_client().get("/api/library/folders", params={"q": "ok comp"})
    assert r.status_code == 200
    assert r.json()["items"] == [{"path": "Radiohead/OK Computer", "kind": "folder"}]


def test_find_duplicate_by_mb_id_and_by_name(lib: config.Config, sine_files) -> None:
    folder = _two_rooms(lib.library, sine_files)
    _scan()
    assert library.find_duplicate("Nora Bright", "two rooms", None)["folder_path"] == str(folder)
    assert library.find_duplicate("The Nora Bright", "Two Rooms!", None) is not None
    assert library.find_duplicate("Nora Bright", "Three Rooms", None) is None

    db.execute("UPDATE library_albums SET mb_release_id = ?", (RELEASE_ID,))
    found = library.find_duplicate("Someone", "Else", RELEASE_ID)
    assert found is not None and found["formats"] == ["opus", "mp3"]


# ---------------------------------------------------------------- listing


def test_list_search_filter_cursor_and_cover(lib: config.Config, sine_files) -> None:
    _two_rooms(lib.library, sine_files)
    for i in range(3):
        _put(
            sine_files["opus"],
            lib.library / "Other" / f"Album {i}" / "01.opus",
            title="t",
            album=f"Album {i}",
        )
    _scan()
    db.execute("UPDATE library_albums SET needs_review = 1 WHERE album = 'Two Rooms'")
    client = api_client()

    first = client.get("/api/library", params={"limit": 2}).json()
    assert len(first["items"]) == 2 and first["next_cursor"]
    assert first["total"] == 4
    second = client.get("/api/library", params={"limit": 2, "cursor": first["next_cursor"]})
    ids = [i["id"] for i in first["items"]] + [i["id"] for i in second.json()["items"]]
    assert len(set(ids)) == 4 and second.json()["next_cursor"] is None
    assert second.json()["total"] == 4

    page = client.get("/api/library", params={"q": "two"}).json()
    found = page["items"]
    assert page["total"] == 1
    assert [i["album"] for i in found] == ["Two Rooms"]
    assert found[0]["cover_thumb_url"].startswith("/api/covers/")
    review = client.get("/api/library", params={"filter": "review"}).json()
    assert [i["album"] for i in review["items"]] == ["Two Rooms"] and review["review_count"] == 1

    album = client.get(f"/api/library/{found[0]['id']}").json()
    assert len(album["tracks"]) == 3 and all(t["exists"] for t in album["tracks"])
    assert album["incomplete"] is False  # "Do sprawdzenia" for another reason
    assert client.get("/api/library/999").status_code == 404


# ---------------------------------------------------------------- move


def test_track_count_counts_a_track_in_two_formats_once(lib: config.Config, sine_files) -> None:
    folder = _two_rooms(lib.library, sine_files)
    _scan()
    album_id = _album_id(folder)
    files = len(db.query("SELECT id FROM library_tracks WHERE album_id = ?", (album_id,)))
    listed = asyncio.run(library.list_albums())["items"][0]
    assert (files, listed["track_count"]) == (3, 2)
    assert asyncio.run(library.get_album(album_id))["track_count"] == 2


def test_move_moves_all_formats_cover_and_updates_archive(lib: config.Config, sine_files) -> None:
    folder = _two_rooms(lib.library, sine_files)
    _scan()
    album_id = _album_id(folder)
    old = str(folder / "01 - room one.opus")
    db.execute(
        "INSERT INTO archive (video_id, chapter_index, format, path, album_id, downloaded_at) "
        "VALUES ('vid1', -1, 'opus', ?, ?, 0)",
        (old, album_id),
    )
    (folder / "notes.txt").write_text("keep", encoding="utf-8")  # not ours: stays

    r = api_client().post(
        f"/api/library/{album_id}/move", json={"folder": "Nora Bright/Two Rooms: Live"}
    )

    assert r.status_code == 200, r.text
    new = lib.library / "Nora Bright" / "Two Rooms： Live"
    assert r.json()["folder_path"] == str(new)
    assert sorted(f.name for f in new.iterdir()) == [
        "01 - room one.mp3",
        "01 - room one.opus",
        "02 - Hall.opus",
        "cover.jpg",
    ]
    assert (folder / "notes.txt").exists()
    arch = db.query_one("SELECT path FROM archive WHERE video_id = 'vid1'")
    assert arch["path"] == str(new / "01 - room one.opus")
    row = db.query_one("SELECT * FROM library_albums WHERE id = ?", (album_id,))
    assert row["cover_path"] == str(new / "cover.jpg")
    paths_now = {r["path"] for r in db.query("SELECT path FROM library_tracks")}
    assert all(p.startswith(str(new)) for p in paths_now)


def test_move_empty_source_folders_are_removed(lib: config.Config, sine_files) -> None:
    folder = _two_rooms(lib.library, sine_files)
    _scan()
    r = api_client().post(f"/api/library/{_album_id(folder)}/move", json={"folder": "X/Y"})
    assert r.status_code == 200
    assert not folder.exists() and not folder.parent.exists()


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"folder": "../outside"}, "bad_folder"),
        ({"folder": "a/../../b"}, "bad_folder"),
        ({"folder": "nora bright/Two Rooms"}, "same_folder"),
        ({"folder": "A/B", "target_root": "/tmp"}, "folder_denied"),
    ],
)
def test_move_rejects_unsafe_targets(lib: config.Config, sine_files, body, code) -> None:
    folder = _two_rooms(lib.library, sine_files)
    _scan()
    r = api_client().post(f"/api/library/{_album_id(folder)}/move", json=body)
    assert r.status_code == 400 and r.json()["detail"]["code"] == code
    assert len(list(folder.iterdir())) == 4


def _names(folder: Path) -> list[str]:
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*"))


def test_move_changes_only_the_letter_case_on_exfat(
    lib: config.Config, sine_files, ignores_case
) -> None:
    folder = _two_rooms(lib.library, sine_files)
    _scan()
    album_id = _album_id(folder)
    client = api_client()

    r = client.post(f"/api/library/{album_id}/move", json={"folder": "nora bright/two rooms"})

    assert r.status_code == 200, r.text
    new = lib.library / "nora bright" / "two rooms"
    assert r.json()["folder_path"] == str(new)
    assert _names(lib.library)[:2] == ["nora bright", "nora bright/two rooms"]
    assert len(_names(new)) == 4
    _scan()
    assert [r["folder_path"] for r in db.query("SELECT * FROM library_albums")] == [str(new)]
    assert all(t["exists"] for t in client.get(f"/api/library/{album_id}").json()["tracks"])


def test_move_keeps_the_spelling_of_an_existing_artist_folder_on_exfat(
    lib: config.Config, sine_files, ignores_case
) -> None:
    folder = _two_rooms(lib.library, sine_files)
    _scan()
    album_id = _album_id(folder)
    client = api_client()

    r = client.post(f"/api/library/{album_id}/move", json={"folder": "NORA Bright/Live"})
    assert r.json()["folder_path"] == str(lib.library / "nora bright" / "Live")
    r = client.post(f"/api/library/{album_id}/move", json={"folder": "NORA Bright/Live"})
    assert r.json()["detail"]["code"] == "same_folder"


def test_scan_drops_rows_under_another_spelling_on_exfat(
    lib: config.Config, sine_files, ignores_case
) -> None:
    """Versions before 0.1.2 stored a folder typed in another letter case as a second album."""
    folder = _two_rooms(lib.library, sine_files)
    _scan()
    twin = str(folder).replace("Two Rooms", "TWO rooms")
    db.execute("UPDATE library_albums SET folder_path = ?", (twin,))
    db.execute("UPDATE library_tracks SET path = replace(path, 'Two Rooms', 'TWO rooms')")

    _scan()

    assert [r["folder_path"] for r in db.query("SELECT * FROM library_albums")] == [str(folder)]
    assert len(db.query("SELECT * FROM library_tracks")) == 3


def test_move_to_a_full_disk_says_so(lib: config.Config, sine_files, monkeypatch) -> None:
    folder = _two_rooms(lib.library, sine_files)
    _scan()

    def full(*_a: Any, **_kw: Any) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(os, "rename", full)
    r = api_client().post(f"/api/library/{_album_id(folder)}/move", json={"folder": "X/Y"})

    assert r.status_code == 500
    message = r.json()["detail"]["message_pl"]
    assert message == "Nie udało się przenieść plików: Za mało miejsca na dysku."


@pytest.mark.parametrize(
    ("fails", "existing", "left"),
    [
        *(
            (fails, *folders)
            for fails in ("first file", "second file", "folder")
            for folders in ((None, []), ("X", ["X"]), ("X/Z", ["X", "X/Z"]))
        ),
        ("first file", "X/Y", ["X", "X/Y"]),
        ("second file", "X/Y", ["X", "X/Y"]),
    ],
)
def test_failed_move_removes_only_the_folders_it_made(
    lib: config.Config, sine_files, monkeypatch, existing: str | None, left: list[str], fails: str
) -> None:
    folder = _two_rooms(lib.library, sine_files)
    _scan()
    before = _rows()
    target = lib.folders[0]
    if existing:
        (target / existing).mkdir(parents=True)
    rename, mkdir = os.rename, os.mkdir
    calls: list[Any] = []

    def full(src: Any, dst: Any, **kw: Any) -> None:
        if Path(dst).is_relative_to(target):
            calls.append(dst)
            if len(calls) == (1 if fails == "first file" else 2):
                raise OSError(errno.ENOSPC, "No space left on device")
        rename(src, dst, **kw)

    def no_room(path: Any, *args: Any, **kw: Any) -> None:
        if Path(path) == target / "X" / "Y" and Path(path).parent.exists():
            raise OSError(errno.ENOSPC, "No space left on device")
        mkdir(path, *args, **kw)

    if fails == "folder":
        monkeypatch.setattr(os, "mkdir", no_room)
    else:
        monkeypatch.setattr(os, "rename", full)
    r = api_client().post(
        f"/api/library/{_album_id(folder)}/move",
        json={"folder": "X/Y", "target_root": str(target)},
    )

    assert r.status_code == 500
    message = r.json()["detail"]["message_pl"]
    assert message == "Nie udało się przenieść plików: Za mało miejsca na dysku."
    assert _names(target) == left
    assert len(_names(folder)) == 4
    assert _rows() == before


class TwoDisks:
    """The library and the added folder lie on two filesystems. `vanish` takes one away the way
    an unplugged disk goes: its paths are gone, `plug_in` brings it back."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *roots: Path) -> None:
        self.roots, self.rename, self.gone = roots, os.rename, {}

        def rename(src: Any, dst: Any, **kw: Any) -> None:
            if self.disk(src) != self.disk(dst):
                raise OSError(errno.EXDEV, "Invalid cross-device link")
            self.rename(src, dst, **kw)

        monkeypatch.setattr(os, "rename", rename)

    def disk(self, path: Any) -> Path | None:
        return next((r for r in self.roots if Path(path).is_relative_to(r)), None)

    def vanish(self, root: Path) -> None:
        self.gone[root] = root.with_name(f"{root.name}-unplugged")
        self.rename(root, self.gone[root])

    def plug_in(self, root: Path) -> None:
        assert not root.exists(), "a folder was made where the disk belongs"
        self.rename(self.gone.pop(root), root)


@pytest.fixture
def two_disks(lib: config.Config, monkeypatch: pytest.MonkeyPatch) -> TwoDisks:
    return TwoDisks(monkeypatch, lib.library, lib.folders[0])


def _unplugged(root: Path) -> str:
    return f"Folder {root} jest odłączony albo niedostępny. Podłącz dysk i spróbuj ponownie."


def _move_to(album_id: int, target: Path, folder: str = "X/Y") -> Any:
    body = {"folder": folder, "target_root": str(target)}
    return api_client().post(f"/api/library/{album_id}/move", json=body)


def _visible(folder: Path) -> list[str]:
    return [p.name for p in folder.rglob("*") if p.is_file() and not p.name.startswith(".")]


@pytest.mark.parametrize("nth", [1, 3])
@pytest.mark.parametrize("side", ["target", "source"])
def test_move_between_disks_survives_a_disk_that_vanishes(
    lib: config.Config, sine_files, monkeypatch, two_disks: TwoDisks, side: str, nth: int
) -> None:
    folder = _two_rooms(lib.library, sine_files)
    _scan()
    album_id, files, rows = _album_id(folder), _contents(folder), _rows()
    target = lib.folders[0]
    lost = target if side == "target" else lib.library
    copy, copies = shutil.copyfileobj, []

    def unplug(fin: Any, fout: Any, *args: Any) -> None:
        copies.append(fin)
        if len(copies) == nth:
            fout.write(fin.read(100))
            two_disks.vanish(lost)
            if side == "source":
                raise OSError(errno.EIO, "Input/output error")
        copy(fin, fout, *args)

    monkeypatch.setattr(shutil, "copyfileobj", unplug)
    r = _move_to(album_id, target)

    assert (r.status_code, r.json()["detail"]["message_pl"]) == (409, _unplugged(lost))
    again = _move_to(album_id, target)
    assert again.json()["detail"]["message_pl"] == _unplugged(lost)
    two_disks.plug_in(lost)
    assert _contents(folder) == files and _rows() == rows
    if side == "source":
        assert _names(target) == []
    _scan()
    assert _visible(target) == [] and _rows() == rows

    r = _move_to(album_id, target)

    assert r.status_code == 200, r.text
    assert _contents(target / "X" / "Y") == files  # no hidden copies either
    assert not folder.exists()
    assert all(Path(t["path"]).is_relative_to(target) for t in _rows()[1])


@pytest.mark.parametrize("when", ["second name", "last name", "store"])
def test_move_repeated_after_the_disk_vanished_at_the_end_completes(
    lib: config.Config, sine_files, monkeypatch, two_disks: TwoDisks, when: str
) -> None:
    folder = _two_rooms(lib.library, sine_files)
    _scan()
    album_id, files, target = _album_id(folder), _contents(folder), lib.folders[0]
    rename, update, renamed = os.rename, library._update_paths, []

    def unplug(src: Any, dst: Any, **kw: Any) -> None:
        if Path(src).name.startswith(".dlad-move-"):
            renamed.append(dst)
            if len(renamed) == {"second name": 2, "last name": 4}.get(when):
                two_disks.vanish(target)
        rename(src, dst, **kw)

    def lose(*args: Any) -> None:
        if when == "store" and not two_disks.gone and folder.exists() and len(renamed) == 4:
            two_disks.vanish(target)
            raise OSError(errno.EIO, "Input/output error")
        update(*args)

    monkeypatch.setattr(os, "rename", unplug)
    monkeypatch.setattr(library, "_update_paths", lose)
    r = _move_to(album_id, target)
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "disconnected")
    two_disks.plug_in(target)
    assert _contents(folder) == files
    ours = len(_visible(target))
    assert ours == {"second name": 1, "last name": 3, "store": 4}[when]
    renamed.append("done")

    r = _move_to(album_id, target)

    assert r.status_code == 200, r.text
    assert _contents(target / "X" / "Y") == files
    assert not folder.exists()
    assert all(Path(t["path"]).is_relative_to(target) for t in _rows()[1])


@pytest.mark.parametrize("disks", [1, 2])
def test_move_takes_over_only_identical_files(
    lib: config.Config, sine_files, monkeypatch, request, disks: int
) -> None:
    if disks == 2:
        request.getfixturevalue("two_disks")
    folder = _two_rooms(lib.library, sine_files)
    _scan()
    album_id, files, rows, target = _album_id(folder), _contents(folder), _rows(), lib.folders[0]
    there = target / "X" / "Y"
    there.mkdir(parents=True)
    hall, cover = "02 - Hall.opus", "cover.jpg"
    (there / cover).write_bytes(files[cover])

    def collides(names: str) -> None:
        before = _contents(there)
        r = _move_to(album_id, target)
        assert (r.status_code, r.json()["detail"]["code"]) == (409, "collision")
        assert r.json()["detail"]["message_pl"] == f"W nowym folderze są już pliki: {names}."
        assert _contents(there) == before and _contents(folder) == files and _rows() == rows

    (there / hall).write_bytes(files[hall][:-1] + b"?")  # same size
    collides(hall)
    (there / hall).write_bytes(files[hall])
    with monkeypatch.context() as m:  # one folder seen under two paths: nothing to take over
        m.setattr(paths, "same_folder", lambda *_a: True)
        collides(f"{hall}, {cover}")
    (there / cover).unlink()
    (there / cover).symlink_to(folder / cover)
    collides(cover)
    (there / cover).unlink()

    # A failure leaves the files that were there, and only them.
    with monkeypatch.context() as m:
        m.setattr(library, "_update_paths", lambda *_a: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            _move_to(album_id, target)
    assert list(_contents(there)) == [hall] and _contents(folder) == files and _rows() == rows

    assert _move_to(album_id, target).status_code == 200
    assert _contents(there) == files and not folder.exists()


@pytest.mark.parametrize("fails", ["rename", "sync"])
def test_move_between_disks_that_fails_at_the_end_changes_nothing(
    lib: config.Config, sine_files, monkeypatch, two_disks: TwoDisks, fails: str
) -> None:
    folder = _two_rooms(lib.library, sine_files)
    _scan()
    files, rows, target = _contents(folder), _rows(), lib.folders[0]
    rename, fsync = os.rename, os.fsync
    renamed: list[Any] = []

    def broken_rename(src: Any, dst: Any, **kw: Any) -> None:
        if Path(src).name.startswith(".dlad-move-"):
            renamed.append(dst)
            if len(renamed) == 3:
                raise OSError(errno.EIO, "Input/output error")
        rename(src, dst, **kw)

    def broken_sync(fd: int) -> None:
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError(errno.EIO, "Input/output error")
        fsync(fd)

    if fails == "rename":
        monkeypatch.setattr(os, "rename", broken_rename)
    else:
        monkeypatch.setattr(os, "fsync", broken_sync)
    r = _move_to(_album_id(folder), target)

    assert r.status_code == 500
    assert _contents(folder) == files and _rows() == rows
    assert _names(target) == []


@pytest.mark.parametrize("where", ["same disk", "other disk", "letter case"])
def test_move_that_cannot_be_stored_puts_the_files_back(
    lib: config.Config, sine_files, monkeypatch, request, where: str
) -> None:
    folder = _two_rooms(lib.library, sine_files)
    _scan()
    files, rows, target = _contents(folder), _rows(), lib.library
    name = "X/Y"
    if where == "other disk":
        request.getfixturevalue("two_disks")
        target = lib.folders[0]
    elif where == "letter case":
        request.getfixturevalue("ignores_case")
        name = "nora bright/two rooms"
    names = _names(lib.library)

    def full(*_a: Any) -> None:
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(library, "_update_paths", full)
    with pytest.raises(sqlite3.OperationalError):
        asyncio.run(library.move_album(_album_id(folder), name, str(target)))

    assert _contents(folder) == files and _rows() == rows
    assert _names(lib.library) == names and _names(lib.folders[0]) == []


def test_move_between_disks_counts_when_a_source_cannot_be_deleted(
    lib: config.Config, sine_files, monkeypatch, caplog, two_disks: TwoDisks
) -> None:
    folder = _two_rooms(lib.library, sine_files)
    _scan()
    files, target = _contents(folder), lib.folders[0]
    unlink = os.unlink

    def refuse(path: Any, **kw: Any) -> None:
        if Path(path) == folder / "02 - Hall.opus":
            raise OSError(errno.EIO, "Input/output error")
        unlink(path, **kw)

    monkeypatch.setattr(os, "unlink", refuse)
    r = _move_to(_album_id(folder), target)

    assert r.status_code == 200, r.text
    assert _contents(target / "X" / "Y") == files
    assert _names(folder) == ["02 - Hall.opus"]
    assert "02 - Hall.opus" in caplog.text
    assert all(Path(t["path"]).is_relative_to(target) for t in _rows()[1])


def test_moves_wait_for_each_other(lib: config.Config, sine_files, two_disks: TwoDisks) -> None:
    """A second request during a long copy must not remove its hidden files or store the album
    in another folder than its tracks."""
    folder = _two_rooms(lib.library, sine_files)
    _scan()
    album_id, files, target = _album_id(folder), _contents(folder), str(lib.folders[0])

    async def both() -> None:
        await asyncio.gather(
            library.move_album(album_id, "X/Y", target), library.move_album(album_id, "X/Z", target)
        )

    asyncio.run(both())

    albums, tracks = _rows()
    new = Path(albums[0]["folder_path"])
    assert _contents(new) == files
    assert {Path(t["path"]).parent for t in tracks} == {new}
    assert sorted(_visible(Path(target))) == sorted(files) and not folder.exists()


@pytest.mark.parametrize("left", ["nothing", "empty folder"])
def test_library_says_that_the_disk_is_disconnected(
    lib: config.Config, sine_files, monkeypatch, two_disks: TwoDisks, left: str
) -> None:
    _folder, album_id = _with_release(lib.library, sine_files)
    rows = _rows()
    two_disks.vanish(lib.library)
    if left == "empty folder":  # an unmounted disk leaves it
        lib.library.mkdir()
    message = _unplugged(lib.library)
    client = api_client()

    for r in (
        _move_to(album_id, lib.folders[0]),
        client.post(f"/api/library/{album_id}/refresh"),
        client.post(f"/api/library/{album_id}/refresh/apply"),
    ):
        assert (r.status_code, r.json()["detail"]["message_pl"]) == (409, message)
    assert _names(lib.folders[0]) == [] and _rows() == rows
    assert not lib.library.exists() or _names(lib.library) == []


def test_move_to_a_disconnected_disk_makes_no_folder_there(
    lib: config.Config, sine_files, two_disks: TwoDisks
) -> None:
    folder = _two_rooms(lib.library, sine_files)
    target = lib.folders[0]
    _put(sine_files["opus"], target / "A" / "B" / "01 - Other.opus", title="Other")
    _scan()
    two_disks.vanish(target)

    r = _move_to(_album_id(folder), target)

    assert (r.status_code, r.json()["detail"]["message_pl"]) == (409, _unplugged(target))
    assert not target.exists()
    target.mkdir()  # the disk was formatted: empty, but it works
    assert _move_to(_album_id(folder), target).status_code == 200


def test_refresh_on_a_vanished_disk_hides_no_music(
    lib: config.Config, sine_files, monkeypatch, two_disks: TwoDisks
) -> None:
    folder, album_id = _with_release(lib.library, sine_files)
    rows, rename, renamed = _rows(), os.rename, []

    def unplug(src: Any, dst: Any, **kw: Any) -> None:
        renamed.append(dst)
        if len(renamed) == 2:
            two_disks.vanish(lib.library)
        rename(src, dst, **kw)

    monkeypatch.setattr(os, "rename", unplug)
    r = api_client().post(f"/api/library/{album_id}/refresh/apply")

    assert (r.status_code, r.json()["detail"]["message_pl"]) == (409, _unplugged(lib.library))
    assert not lib.library.exists()
    assert _rows() == rows
    two_disks.plug_in(lib.library)
    assert len(_visible(folder)) == 4


def test_refresh_reports_a_disk_that_vanishes_between_files_once(
    lib: config.Config, sine_files, monkeypatch, two_disks: TwoDisks
) -> None:
    _folder, album_id = _with_release(lib.library, sine_files)
    write, written = tagging.write_tags, []

    def unplug(path: Any, *args: Any) -> None:
        written.append(path)
        if len(written) == 2:
            two_disks.vanish(lib.library)
        write(path, *args)

    monkeypatch.setattr(library.tagging, "write_tags", unplug)
    errors = asyncio.run(library.refresh_apply(album_id))["errors"]

    assert errors == [_unplugged(lib.library)]
    assert not lib.library.exists()


@pytest.mark.parametrize("nth", [1, 3])
def test_cover_change_on_a_vanished_disk_is_completed_later(
    lib: config.Config, sine_files, monkeypatch, two_disks: TwoDisks, nth: int
) -> None:
    folder = _two_rooms(lib.library, sine_files)
    (folder / "cover.jpg").unlink()
    _scan()
    album_id = _album_id(folder)
    db.execute(
        "INSERT INTO library_covers (album_id, source_path, source_size, source_mtime, cover_id) "
        "VALUES (?, 'old', 1, 1, 'old')",
        (album_id,),
    )
    blue = lib.data_dir / "blue.jpg"
    blue.write_bytes(_jpeg("blue"))

    async def image(_id: str) -> Path:
        return blue

    monkeypatch.setattr(library.covers, "get_candidate", lambda _id: object())
    monkeypatch.setattr(library.covers, "full_image", image)
    write, written = tagging.write_tags, []

    def unplug(path: Any, *args: Any) -> None:
        written.append(path)
        if len(written) == nth:
            two_disks.vanish(lib.library)
        write(path, *args)

    monkeypatch.setattr(library.tagging, "write_tags", unplug)
    change = lambda: api_client().post(f"/api/library/{album_id}/cover", json={"cover_id": "c"})  # noqa: E731
    for _ in range(2):  # the second time the disk is gone from the start
        r = change()
        assert (r.status_code, r.json()["detail"]["code"]) == (409, "disconnected")
        assert r.json()["detail"]["message_pl"] == _unplugged(lib.library)
    assert _rows()[0][0]["cover_path"] == str(folder / "cover.jpg")
    assert db.query("SELECT * FROM library_covers") == []
    two_disks.plug_in(lib.library)

    r = change()

    assert r.status_code == 200 and r.json()["errors"] == []
    new = (folder / "cover.jpg").read_bytes()
    assert all(library._embedded_cover(Path(t["path"])) == new for t in _rows()[1])


def test_cover_on_a_full_disk_says_so(lib: config.Config, sine_files, monkeypatch) -> None:
    folder = _two_rooms(lib.library, sine_files)
    _scan()
    before = {f.name: f.read_bytes() for f in folder.iterdir()}
    monkeypatch.setattr(library.covers, "get_candidate", lambda _id: object())

    async def image(_id: str) -> Path:
        return folder / "cover.jpg"

    def full(*_a: Any) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(library.covers, "full_image", image)
    monkeypatch.setattr(library.tagging, "write_cover_file", full)
    r = api_client().post(f"/api/library/{_album_id(folder)}/cover", json={"cover_id": "c1"})

    assert r.status_code == 500
    message = r.json()["detail"]["message_pl"]
    assert message == "Nie udało się zmienić okładki: Za mało miejsca na dysku."
    assert {f.name: f.read_bytes() for f in folder.iterdir()} == before


def test_move_to_other_allowed_root_and_collision(lib: config.Config, sine_files) -> None:
    folder = _two_rooms(lib.library, sine_files)
    extra = lib.folders[0]
    _put(sine_files["opus"], extra / "A" / "B" / "02 - Hall.opus", title="other")
    _scan()
    album_id = _album_id(folder)
    client = api_client()
    r = client.post(
        f"/api/library/{album_id}/move", json={"folder": "A/B", "target_root": str(extra)}
    )
    assert r.status_code == 409  # another library album already lives there
    r = client.post(
        f"/api/library/{album_id}/move", json={"folder": "A/C", "target_root": str(extra)}
    )
    assert r.status_code == 200
    assert (extra / "A" / "C" / "02 - Hall.opus").is_file()


def test_existing_album_folder_rules(lib: config.Config, sine_files) -> None:
    folder = _two_rooms(lib.library, sine_files)
    _scan()
    find = library.existing_album_folder
    args = ("Nora Bright", "Two Rooms!", None)
    default = "%(album_artist)s/%(album)s/%(track_number)02d - %(title)s"
    assert find(*args, lib.library, default) == "nora bright/Two Rooms"
    assert find("Nora Bright", "Other", None, lib.library, default) is None
    assert find(*args, lib.folders[0], default) is None  # another root was chosen
    # Templates that split an album into folders, or use none, keep their own layout.
    per_disc = "%(album)s/CD%(disc_number)s/%(title)s"
    assert find(*args, lib.library, per_disc) is None
    assert find(*args, lib.library, "%(artist)s/%(title)s") is None
    assert find(*args, lib.library, "%(title)s") is None
    shutil.rmtree(folder)
    assert find(*args, lib.library, default) is None


# ---------------------------------------------------------------- refresh


def _with_release(lib_root: Path, sine: dict[str, Path]) -> tuple[Path, int]:
    folder = _two_rooms(lib_root, sine)
    _scan()
    album_id = _album_id(folder)
    db.execute("UPDATE library_albums SET mb_release_id = ? WHERE id = ?", (RELEASE_ID, album_id))
    return folder, album_id


def test_refresh_diff_lists_changes_without_touching_files(lib: config.Config, sine_files):
    folder, album_id = _with_release(lib.library, sine_files)
    before = sorted(f.name for f in folder.iterdir())

    r = api_client().post(f"/api/library/{album_id}/refresh")

    assert r.status_code == 200, r.text
    diff = r.json()
    assert diff["has_changes"]
    assert {c["field"]: (c["old"], c["new"]) for c in diff["album"]} == {
        "album_artist": ("nora bright", "Nora Bright"),
        "release_year": (None, 2018),
    }
    by_name = {t["old_name"]: t for t in diff["tracks"]}
    one = by_name["nora bright/Two Rooms/01 - room one.opus"]
    # The folder keeps its spelling (decision 2026-12-22), only the file name follows MB.
    assert one["new_name"] == "nora bright/Two Rooms/1-01 - Room One.opus"
    assert {c["field"] for c in one["changes"]} == {"title", "artist", "disc"}
    assert by_name["nora bright/Two Rooms/01 - room one.mp3"]["new_name"].endswith(".mp3")
    assert sorted(f.name for f in folder.iterdir()) == before


def test_refresh_apply_rewrites_tags_and_names(lib: config.Config, sine_files) -> None:
    folder, album_id = _with_release(lib.library, sine_files)
    db.execute(
        "INSERT INTO archive (video_id, chapter_index, format, path, album_id, downloaded_at) "
        "VALUES ('vid2', -1, 'opus', ?, ?, 0)",
        (str(folder / "02 - Hall.opus"), album_id),
    )

    r = api_client().post(f"/api/library/{album_id}/refresh/apply")

    assert r.status_code == 200, r.text
    new = folder  # the album folder keeps its name, tags still get "Nora Bright"
    assert sorted(f.name for f in new.iterdir()) == [
        "1-01 - Room One.mp3",
        "1-01 - Room One.opus",
        "1-02 - Hall.opus",
        "cover.jpg",
    ]
    assert not (lib.library / "Nora Bright").exists()
    tags = tagging.read_tags(new / "1-01 - Room One.opus")
    assert tags["title"] == "Room One" and tags["album_artist"] == "Nora Bright"
    assert (tags["disc_number"], tags["total_discs"], tags["release_year"]) == (1, 2, 2018)
    row = db.query_one("SELECT * FROM library_albums WHERE id = ?", (album_id,))
    assert row["folder_path"] == str(new) and row["album_artist"] == "Nora Bright"
    assert db.query_one("SELECT path FROM archive")["path"] == str(new / "1-02 - Hall.opus")
    again = api_client().post(f"/api/library/{album_id}/refresh").json()
    assert not again["has_changes"]


def test_refresh_apply_changes_the_letter_case_on_exfat(
    lib: config.Config, sine_files, ignores_case
) -> None:
    folder, album_id = _with_release(lib.library, sine_files)
    client = api_client()
    assert client.post(f"/api/library/{album_id}/refresh/apply").status_code == 200
    old, new = folder / "1-01 - ROOM one.opus", folder / "1-01 - Room One.opus"
    os.rename(new, folder / "x")
    os.rename(folder / "x", old)
    db.execute("UPDATE library_tracks SET path = ? WHERE path = ?", (str(old), str(new)))

    r = client.post(f"/api/library/{album_id}/refresh/apply")

    assert r.status_code == 200, r.text
    assert new.name in _names(folder) and old.name not in _names(folder)


def test_refresh_that_cannot_rename_leaves_the_tags(lib: config.Config, sine_files) -> None:
    folder, album_id = _with_release(lib.library, sine_files)
    (folder / "1-02 - Hall.opus").write_bytes(b"not mine")
    before = (folder / "02 - Hall.opus").read_bytes()

    r = api_client().post(f"/api/library/{album_id}/refresh/apply")

    assert r.json()["detail"]["code"] == "collision"
    assert (folder / "02 - Hall.opus").read_bytes() == before


@pytest.mark.parametrize(
    ("existing", "left"), [(None, []), ("New", ["New"]), ("New/Hall", ["New", "New/Hall"])]
)
@pytest.mark.parametrize("fails_at", [1, 3])
def test_failed_refresh_removes_only_the_folders_it_made(
    lib: config.Config,
    sine_files,
    monkeypatch,
    existing: str | None,
    left: list[str],
    fails_at: int,
) -> None:
    folder, album_id = _with_release(lib.library, sine_files)
    before = _rows()
    files = _contents(folder)

    async def template() -> str:  # a folder for each track, so the album folder changes
        return "New/%(title)s/%(track_number)02d"

    monkeypatch.setattr(library, "_template", template)
    if existing:
        (lib.library / existing).mkdir(parents=True)
    rename = os.rename
    calls: list[Any] = []

    def full(src: Any, dst: Any, **kw: Any) -> None:
        if Path(dst).is_relative_to(lib.library / "New"):
            calls.append(dst)
            if len(calls) == fails_at:
                raise OSError(errno.ENOSPC, "No space left on device")
        rename(src, dst, **kw)

    monkeypatch.setattr(os, "rename", full)
    r = api_client().post(f"/api/library/{album_id}/refresh/apply")

    assert r.status_code == 500
    message = r.json()["detail"]["message_pl"]
    assert message == ("Nie udało się zmienić nazw plików: [Errno 28] No space left on device")
    assert len(calls) >= fails_at
    assert _contents(folder) == files
    shutil.rmtree(folder.parent)
    assert _names(lib.library) == left
    assert _rows() == before


def _renames(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """Names of the renamed files, in order."""
    rename, seen = os.rename, []

    def spy(src: Any, dst: Any, **kw: Any) -> None:
        if Path(src).suffix in library.AUDIO_FORMATS:
            seen.append((Path(src).name, Path(dst).name))
        rename(src, dst, **kw)

    monkeypatch.setattr(os, "rename", spy)
    return seen


@pytest.mark.parametrize(("names", "nth"), [("new", 2), ("swap", 1), ("swap", 2), ("swap", 3)])
def test_refresh_that_fails_while_renaming_changes_nothing(
    lib: config.Config, sine_files, monkeypatch, names: str, nth: int
) -> None:
    folder, album_id = (_with_release if names == "new" else _swapped)(lib.library, sine_files)
    files, rows = _contents(folder), _rows()
    rename = os.rename
    calls: list[Any] = []

    def full(src: Any, dst: Any, **kw: Any) -> None:
        calls.append(dst)
        if len(calls) == nth:
            raise OSError(errno.ENOSPC, "No space left on device")
        rename(src, dst, **kw)

    monkeypatch.setattr(os, "rename", full)
    r = api_client().post(f"/api/library/{album_id}/refresh/apply")

    assert r.json()["detail"]["code"] == "move_failed"
    assert len(calls) >= nth
    assert _contents(folder) == files
    assert _rows() == rows


def test_refresh_that_cannot_store_the_new_names_restores_the_old(
    lib: config.Config, sine_files, monkeypatch
) -> None:
    folder, album_id = _with_release(lib.library, sine_files)
    files, rows = _contents(folder), _rows()

    async def template() -> str:
        return "New/%(track_number)02d"

    def full(*_a: Any) -> None:
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(library, "_template", template)
    monkeypatch.setattr(library, "_update_paths", full)
    with pytest.raises(sqlite3.OperationalError):
        asyncio.run(library.refresh_apply(album_id))

    assert _contents(folder) == files
    assert _names(lib.library) == ["nora bright", "nora bright/Two Rooms"] + [
        f"nora bright/Two Rooms/{name}" for name in files
    ]
    assert _rows() == rows


def _swapped(lib_root: Path, sine: dict[str, Path]) -> tuple[Path, int]:
    """An album of two files, each with the name of the other one."""
    folder = lib_root / "nora bright" / "Two Rooms"
    room, hall = folder / "1-01 - Room One.opus", folder / "1-02 - Hall.opus"
    _put(sine["opus"], room, title="Hall", track=2, cover=_jpeg("red"))
    _put(sine["opus"], hall, title="Room One", track=1, cover=_jpeg("blue"))
    for path, gain in ((room, "222"), (hall, "111")):
        audio = mutagen.File(path)
        audio["R128_TRACK_GAIN"] = gain
        audio.save()
    _scan()
    album_id = _album_id(folder)
    db.execute("UPDATE library_albums SET mb_release_id = ? WHERE id = ?", (RELEASE_ID, album_id))
    return folder, album_id


def test_refresh_hides_no_file_whose_new_name_is_free(
    lib: config.Config, sine_files, monkeypatch
) -> None:
    """A disk that vanishes halfway must not leave music under hidden names."""
    _folder, album_id = _with_release(lib.library, sine_files)
    seen = _renames(monkeypatch)
    asyncio.run(library.refresh_apply(album_id))
    assert sorted(seen) == [
        ("01 - room one.mp3", "1-01 - Room One.mp3"),
        ("01 - room one.opus", "1-01 - Room One.opus"),
        ("02 - Hall.opus", "1-02 - Hall.opus"),
    ]


def test_refresh_renames_a_chain_from_its_free_end(
    lib: config.Config, sine_files, monkeypatch
) -> None:
    folder = lib.library / "nora bright" / "Two Rooms"
    names = ["1-01 - Room One.opus", "1-02 - Hall.opus", "1-03 - Stairs.opus"]
    _put(sine_files["opus"], folder / "x.opus", title="Room One", track=1)
    _put(sine_files["opus"], folder / names[0], title="Hall", track=2)
    _put(sine_files["opus"], folder / names[1], title="Stairs", track=3)
    _scan()
    album_id = _album_id(folder)
    db.execute("UPDATE library_albums SET mb_release_id = ? WHERE id = ?", (RELEASE_ID, album_id))
    seen = _renames(monkeypatch)

    asyncio.run(library.refresh_apply(album_id))

    assert seen == [(names[1], names[2]), (names[0], names[1]), ("x.opus", names[0])]
    assert [tagging.read_tags(folder / n)["title"] for n in names] == ["Room One", "Hall", "Stairs"]
    assert sorted(t["path"] for t in _rows()[1]) == [str(folder / n) for n in names]


def test_refresh_order_ends_when_two_files_want_one_name(lib: config.Config) -> None:
    folder = lib.library / "A"
    folder.mkdir()
    x, a, b = (folder / f"{n}.opus" for n in "xab")
    for path in (x, a, b):
        path.write_bytes(b"1")
    steps = library._in_free_order([(x, a), (a, b), (b, a)])
    assert [d for _s, d in steps].count(a) == 2  # the second one fails, and all go back


def test_refresh_swaps_the_names_of_two_tracks(lib: config.Config, sine_files, monkeypatch) -> None:
    folder, album_id = _swapped(lib.library, sine_files)
    room, hall = folder / "1-01 - Room One.opus", folder / "1-02 - Hall.opus"
    covers_of = {"Room One": _jpeg("blue"), "Hall": _jpeg("red")}
    # Left by a disk that vanished during an earlier swap; it may be somebody's only copy.
    hidden = folder / ".dlad-refresh-0.opus"
    hidden.write_bytes(b"music")
    for video_id, path in (("vid-hall", room), ("vid-room", hall)):
        db.execute(
            "INSERT INTO archive (video_id, chapter_index, format, path, album_id, downloaded_at) "
            "VALUES (?, -1, 'opus', ?, ?, 0)",
            (video_id, str(path), album_id),
        )
    ids = {t["title"]: t["id"] for t in _rows()[1]}
    seen = _renames(monkeypatch)

    out = asyncio.run(library.refresh_apply(album_id))

    assert out["errors"] == [] and out["renamed"] == 2
    assert len([dst for _src, dst in seen if dst.startswith(".")]) == 1
    assert hidden.read_bytes() == b"music"
    assert _names(folder) == [hidden.name, room.name, hall.name]
    for path, title, track, gain in ((room, "Room One", 1, "111"), (hall, "Hall", 2, "222")):
        tags = tagging.read_tags(path)
        assert (tags["title"], tags["track_number"]) == (title, track)
        assert tags["album_artist"] == "Nora Bright"
        assert library._embedded_cover(path) == covers_of[title]
        assert mutagen.File(path)["R128_TRACK_GAIN"] == [gain]
    assert {t["id"]: t["path"] for t in _rows()[1]} == {
        ids["Room One"]: str(room),
        ids["Hall"]: str(hall),
    }
    assert {r["video_id"]: r["path"] for r in db.query("SELECT video_id, path FROM archive")} == {
        "vid-room": str(room),
        "vid-hall": str(hall),
    }


def test_refresh_reports_a_file_whose_tags_cannot_be_written(
    lib: config.Config, sine_files, monkeypatch
) -> None:
    folder, album_id = _with_release(lib.library, sine_files)
    write = tagging.write_tags

    def broken(path: Any, tags: BasicTags, cover: bytes | None) -> None:
        if tags.title == "Hall":
            raise OSError(errno.ENOSPC, "No space left on device")
        write(path, tags, cover)

    monkeypatch.setattr(library.tagging, "write_tags", broken)
    out = asyncio.run(library.refresh_apply(album_id))

    assert out["errors"] == ["1-02 - Hall.opus: tagi: [Errno 28] No space left on device"]
    names = ["1-01 - Room One.mp3", "1-01 - Room One.opus", "1-02 - Hall.opus"]
    assert _names(folder) == [*names, "cover.jpg"]
    assert tagging.read_tags(folder / names[1])["album_artist"] == "Nora Bright"
    assert tagging.read_tags(folder / names[2])["album_artist"] == "nora bright"
    albums, tracks = _rows()
    assert albums[0]["album_artist"] == "Nora Bright"
    assert sorted(t["path"] for t in tracks) == [str(folder / name) for name in names]


def test_refresh_diff_sees_tags_changed_by_another_program(lib: config.Config, sine_files):
    _folder, album_id = _with_release(lib.library, sine_files)
    client = api_client()
    assert client.post(f"/api/library/{album_id}/refresh/apply").status_code == 200
    hall = lib.library / "nora bright" / "Two Rooms" / "1-02 - Hall.opus"
    audio = mutagen.File(hall)
    audio["title"] = "Wrong title"
    audio.save()

    diff = client.post(f"/api/library/{album_id}/refresh").json()

    assert diff["has_changes"]
    by_name = {t["old_name"]: t for t in diff["tracks"]}
    changes = by_name["nora bright/Two Rooms/1-02 - Hall.opus"]["changes"]
    assert [(c["field"], c["old"], c["new"]) for c in changes] == [("title", "Wrong title", "Hall")]


def test_refresh_aligns_album_tags_spelled_differently(lib: config.Config, sine_files):
    """OKNOTOK: one folder, files tagged "OK Computer OKNOTOK" and "OK Computer: OKNOTOK"."""
    _folder, album_id = _with_release(lib.library, sine_files)
    client = api_client()
    assert client.post(f"/api/library/{album_id}/refresh/apply").status_code == 200
    hall = lib.library / "nora bright" / "Two Rooms" / "1-02 - Hall.opus"
    audio = mutagen.File(hall)
    audio["album"] = "Two Rooms: Deluxe"
    audio["albumartist"] = "nora bright"
    audio["date"] = "2020"
    audio.save()

    diff = client.post(f"/api/library/{album_id}/refresh").json()

    assert diff["has_changes"]
    by_name = {t["old_name"]: t for t in diff["tracks"]}
    changes = by_name["nora bright/Two Rooms/1-02 - Hall.opus"]["changes"]
    assert [(c["field"], c["old"], c["new"]) for c in changes] == [
        ("album", "Two Rooms: Deluxe", "Two Rooms"),
        ("album_artist", "nora bright", "Nora Bright"),
        ("release_year", 2020, 2018),
    ]
    assert client.post(f"/api/library/{album_id}/refresh/apply").status_code == 200
    tags = tagging.read_tags(hall)
    assert (tags["album"], tags["album_artist"], tags["release_year"]) == (
        "Two Rooms",
        "Nora Bright",
        2018,
    )
    assert not client.post(f"/api/library/{album_id}/refresh").json()["has_changes"]


def test_refresh_diff_shows_old_album_wide_track_total(lib: config.Config, sine_files):
    _folder, album_id = _with_release(lib.library, sine_files)
    client = api_client()
    assert client.post(f"/api/library/{album_id}/refresh/apply").status_code == 200
    hall = lib.library / "nora bright" / "Two Rooms" / "1-02 - Hall.opus"
    audio = mutagen.File(hall)
    audio["tracktotal"] = "6"  # the whole album, as written before 2026-12-21
    audio.save()

    diff = client.post(f"/api/library/{album_id}/refresh").json()

    by_name = {t["old_name"]: t for t in diff["tracks"]}
    changes = by_name["nora bright/Two Rooms/1-02 - Hall.opus"]["changes"]
    assert [(c["label"], c["old"], c["new"]) for c in changes] == [("Utworów na płycie", 6, 3)]
    assert client.post(f"/api/library/{album_id}/refresh/apply").status_code == 200
    assert tagging.read_tags(hall)["total_tracks"] == 3
    assert not client.post(f"/api/library/{album_id}/refresh").json()["has_changes"]


def test_refresh_no_match_gives_only_the_reason(
    lib: config.Config, sine_files, monkeypatch
) -> None:
    folder = _two_rooms(lib.library, sine_files)
    _scan()

    async def empty_search(url: str, **_kw):
        return {"releases": []}

    monkeypatch.setattr(musicbrainz.fetch, "get_json", empty_search)
    r = api_client().post(f"/api/library/{_album_id(folder)}/refresh")

    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["code"] == "no_match"
    assert detail["message_pl"] == "MusicBrainz nie zna tego albumu."


# ---------------------------------------------------------------- completeness


def test_completeness_lists_missing_tracks_and_marks_review(lib: config.Config, sine_files):
    _folder, album_id = _with_release(lib.library, sine_files)

    r = api_client().post(f"/api/library/{album_id}/completeness")

    assert r.status_code == 200, r.text
    info = r.json()
    assert info["total"] == 6 and info["present"] == 1
    missing = {m["title"]: m["formats"] for m in info["missing"]}
    assert missing == {
        "Hall": ["mp3"],
        "Stairs": ["opus", "mp3"],
        "Room Two": ["opus", "mp3"],
        "Attic": ["opus", "mp3"],
        "Door": ["opus", "mp3"],
    }
    assert info["can_fetch_missing"] is False  # scanned album: no source link
    row = db.query_one("SELECT * FROM library_albums WHERE id = ?", (album_id,))
    assert row["needs_review"] == 1
    assert json.loads(row["review_reasons"]) == ["Brakuje 5 utworów z wydania w MusicBrainz."]
    assert api_client().get(f"/api/library/{album_id}").json()["incomplete"] is True


def _northern_lights(
    lib_root: Path, sine: dict[str, Path], monkeypatch: pytest.MonkeyPatch, *, length: float
) -> int:
    """One track (4 of 10) of an album without a MusicBrainz id; MusicBrainz knows the album."""
    folder = lib_root / "Aurora Vale - Northern Lights"
    tags = {"artist": "Aurora Vale", "album": "Northern Lights", "track": 4, "total": 10}
    _put(sine["opus"], folder / "04 any.opus", title="any", **tags)
    _scan()
    db.execute("UPDATE library_tracks SET duration_s = ?", (length,))

    async def get_json(url: str, *, params: dict, **_kw: Any) -> dict:
        if "query" in params:
            name = "search_northern"
        elif "release-group" in params:
            name = f"browse_{params['release-group']}"
        else:
            name = f"release_{url.rsplit('/', 1)[1]}"
        return json.loads((MB_FIXTURES / f"{name}.json").read_text(encoding="utf-8"))

    monkeypatch.setattr(musicbrainz.fetch, "get_json", get_json)
    return _album_id(folder)


def test_completeness_finds_the_release_of_an_incomplete_album(
    lib: config.Config, sine_files, monkeypatch
) -> None:
    """One song saved from a 15-track album: "no release with the same number of tracks"."""
    album_id = _northern_lights(lib.library, sine_files, monkeypatch, length=201.0)

    r = api_client().post(f"/api/library/{album_id}/completeness")

    assert r.status_code == 200, r.text
    info = r.json()
    assert (info["present"], info["total"]) == (1, 10)
    assert [m["track"] for m in info["missing"]] == [1, 2, 3, 5, 6, 7, 8, 9, 10]


def test_completeness_of_an_incomplete_album_still_compares_lengths(
    lib: config.Config, sine_files, monkeypatch
) -> None:
    album_id = _northern_lights(lib.library, sine_files, monkeypatch, length=230.0)

    r = api_client().post(f"/api/library/{album_id}/completeness")

    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "no_match"


def _tags_say(monkeypatch: pytest.MonkeyPatch, **tags: Any) -> None:
    real = tagging.read_tags
    monkeypatch.setattr(library.tagging, "read_tags", lambda path: {**real(path), **tags})


DELUXE = "d692eae0-9f18-5927-a79a-247b3fc72ab0"


def test_completeness_asks_for_the_edition_when_tags_do_not_tell_the_size(
    lib: config.Config, sine_files, monkeypatch
) -> None:
    """Track 4 without a total fits editions of 10, 11 and 13 tracks: no made-up gaps."""
    album_id = _northern_lights(lib.library, sine_files, monkeypatch, length=201.0)
    _tags_say(monkeypatch, total_tracks=None)
    client = api_client()

    for action in ("completeness", "refresh"):
        r = client.post(f"/api/library/{album_id}/{action}")
        assert r.status_code == 409
        detail = r.json()["detail"]
        assert detail["code"] == "choose_release"
        sizes = [(c["total_tracks"], c["release_year"]) for c in detail["releases"]]
        assert sizes == [(10, 2019), (11, 2019), (13, 2020)]
    assert detail["releases"][2]["mb_release_id"] == DELUXE

    r = client.put(f"/api/library/{album_id}/release", json={"mb_release_id": DELUXE})
    assert r.status_code == 200, r.text
    assert r.json() == {"mb_release_id": DELUXE}  # the screen reads every answer as JSON
    info = client.post(f"/api/library/{album_id}/completeness").json()
    assert (info["present"], info["total"]) == (1, 13)


def test_chosen_edition_survives_reading_the_files_again(
    lib: config.Config, sine_files, monkeypatch
) -> None:
    """Files from Picard carry the id of their edition; the one picked on the screen wins."""
    album_id = _northern_lights(lib.library, sine_files, monkeypatch, length=201.0)
    tagged = "b2a7d1f0-0000-4000-8000-000000000001"
    _tags_say(monkeypatch, mb_release_id=tagged, mb_release_group_id="other")
    asyncio.run(library.scan(full=True))
    stored = "SELECT mb_release_id, mb_release_group_id FROM library_albums"
    assert dict(db.query_one(stored)) == {"mb_release_id": tagged, "mb_release_group_id": "other"}

    r = api_client().put(f"/api/library/{album_id}/release", json={"mb_release_id": DELUXE})
    assert r.status_code == 200, r.text
    picked = dict(db.query_one(stored))
    asyncio.run(library.scan(full=True))

    assert picked["mb_release_id"] == DELUXE
    assert dict(db.query_one(stored)) == picked


def test_choosing_an_edition_rejects_a_bad_id(lib: config.Config, sine_files, monkeypatch) -> None:
    album_id = _northern_lights(lib.library, sine_files, monkeypatch, length=201.0)
    r = api_client().put(f"/api/library/{album_id}/release", json={"mb_release_id": "../x"})
    assert r.status_code == 422


def test_completeness_without_a_total_skips_editions_too_small_for_the_files(
    lib: config.Config, sine_files, monkeypatch
) -> None:
    album_id = _northern_lights(lib.library, sine_files, monkeypatch, length=240.0)
    _tags_say(monkeypatch, total_tracks=None, track_number=13)
    db.execute("UPDATE library_tracks SET track = 13")

    info = api_client().post(f"/api/library/{album_id}/completeness").json()

    assert (info["present"], info["total"]) == (1, 13)


# ---------------------------------------------------------------- change edition


NORTHERN_GROUP = "4c75e77d-9959-5307-a607-194725e54a1d"
STANDARD = "5e6dbe18-107e-5ec1-964d-c9396f6bf3e7"


def _stored_release(album_id: int) -> tuple[str | None, str | None]:
    row = db.query_one("SELECT * FROM library_albums WHERE id = ?", (album_id,))
    return row["mb_release_id"], row["mb_release_group_id"]


def test_releases_lists_every_size_and_marks_the_stored_one(
    lib: config.Config, sine_files, monkeypatch
) -> None:
    """The tags say "4 of 10", but that total comes from the edition stored before."""
    album_id = _northern_lights(lib.library, sine_files, monkeypatch, length=201.0)
    client = api_client()

    r = client.get(f"/api/library/{album_id}/releases")
    assert r.status_code == 200, r.text
    releases = r.json()["releases"]
    assert [c["total_tracks"] for c in releases] == [10, 11, 13]
    assert not any(c["current"] for c in releases)
    assert _stored_release(album_id) == (None, None)

    client.put(f"/api/library/{album_id}/release", json={"mb_release_id": STANDARD})
    stored = _stored_release(album_id)
    assert stored == (STANDARD, NORTHERN_GROUP)
    releases = client.get(f"/api/library/{album_id}/releases").json()["releases"]
    assert [(c["total_tracks"], c["current"]) for c in releases] == [
        (10, True),
        (11, False),
        (13, False),
    ]
    assert releases[2] == {
        "mb_release_id": DELUXE,
        "release_year": 2020,
        "total_tracks": 13,
        "total_discs": 1,
        "current": False,
    }
    assert _stored_release(album_id) == stored


@pytest.mark.parametrize("group", ["not an id", NORTHERN_GROUP, None])
def test_an_invalid_stored_id_counts_as_none(
    lib: config.Config, sine_files, monkeypatch, group: str | None
) -> None:
    """File tags may hold anything in the place of the MusicBrainz id."""
    album_id = _northern_lights(lib.library, sine_files, monkeypatch, length=201.0)
    _tags_say(monkeypatch, mb_release_id="not an id", mb_release_group_id=group)
    asyncio.run(library.scan(full=True))
    db.execute("UPDATE library_tracks SET duration_s = 201")
    bad = ("not an id", group)
    assert _stored_release(album_id) == bad
    client = api_client()

    r = client.get(f"/api/library/{album_id}/releases")
    assert r.status_code == 200, r.text
    assert [(c["total_tracks"], c["current"]) for c in r.json()["releases"]] == [
        (10, False),
        (11, False),
        (13, False),
    ]
    assert _stored_release(album_id) == bad

    for action in ("completeness", "refresh"):
        db.execute("UPDATE library_albums SET mb_release_id = ?, mb_release_group_id = ?", bad)
        r = client.post(f"/api/library/{album_id}/{action}")
        assert r.status_code == 200, r.text
        assert _stored_release(album_id) == (STANDARD, NORTHERN_GROUP)


def test_releases_keeps_the_stored_one_that_does_not_fit(
    lib: config.Config, sine_files, monkeypatch
) -> None:
    album_id = _northern_lights(lib.library, sine_files, monkeypatch, length=201.0)
    _tags_say(monkeypatch, track_number=12)
    client = api_client()
    client.put(f"/api/library/{album_id}/release", json={"mb_release_id": STANDARD})

    releases = client.get(f"/api/library/{album_id}/releases").json()["releases"]

    assert [(c["total_tracks"], c["current"]) for c in releases] == [(10, True), (13, False)]


def test_releases_says_why_there_are_none(lib: config.Config, sine_files, monkeypatch) -> None:
    album_id = _northern_lights(lib.library, sine_files, monkeypatch, length=201.0)
    _tags_say(monkeypatch, track_number=14)

    r = api_client().get(f"/api/library/{album_id}/releases")

    assert r.status_code == 409
    assert r.json()["detail"] == {
        "code": "no_match",
        "message_pl": "MusicBrainz nie ma wydania, do którego pasują numery tych utworów.",
    }


def test_releases_errors(lib: config.Config, sine_files, monkeypatch) -> None:
    album_id = _northern_lights(lib.library, sine_files, monkeypatch, length=201.0)
    client = api_client()
    url = f"/api/library/{album_id}/releases"

    async def offline(*_a: Any, **_kw: Any) -> dict:
        raise musicbrainz.fetch.FetchError("brak sieci")

    monkeypatch.setattr(musicbrainz.fetch, "get_json", offline)
    r = client.get(url)
    assert (r.status_code, r.json()["detail"]["code"]) == (502, "network")

    db.execute("UPDATE library_albums SET layout = 'playlist'")
    r = client.get(url)
    assert (r.status_code, r.json()["detail"]["code"]) == (400, "not_album")

    db.execute("UPDATE library_albums SET layout = 'album'")
    db.execute("DELETE FROM library_tracks")
    r = client.get(url)
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "no_files")

    assert client.get("/api/library/999999/releases").status_code == 404


@pytest.mark.parametrize("total", [3, 6])  # 6: older files have the total of the whole album
def test_completeness_finds_the_release_of_an_album_without_a_whole_disc(
    lib: config.Config, sine_files, monkeypatch, total: int
) -> None:
    folder = lib.library / "nora bright - Two Rooms"
    _put(sine_files["opus"], folder / "1-02 Hall.opus", title="Hall", track=2, total=3)
    _scan()
    db.execute("UPDATE library_tracks SET duration_s = 187")
    _tags_say(monkeypatch, total_tracks=total, disc_number=1, total_discs=2)
    name = json.loads((MB_FIXTURES / "search_double.json").read_text(encoding="utf-8"))

    async def get_json(url: str, *, params: dict, **_kw: Any) -> dict:
        if "query" in params or "release-group" in params:
            return name
        mbid = url.rsplit("/", 1)[1]
        return json.loads((MB_FIXTURES / f"release_{mbid}.json").read_text(encoding="utf-8"))

    monkeypatch.setattr(musicbrainz.fetch, "get_json", get_json)

    r = api_client().post(f"/api/library/{_album_id(folder)}/completeness")

    assert r.status_code == 200, r.text
    assert (r.json()["present"], r.json()["total"]) == (1, 6)
    assert [(m["disc"], m["track"]) for m in r.json()["missing"]] == [
        (1, 1),
        (1, 3),
        (2, 1),
        (2, 2),
        (2, 3),
    ]


def test_fetch_missing_creates_preview_with_only_missing_selected(
    lib: config.Config, sine_files, monkeypatch
) -> None:
    folder, album_id = _with_release(lib.library, sine_files)
    for f in folder.glob("*.mp3"):
        f.unlink()
    _scan()
    track_id = db.query_one("SELECT id FROM library_tracks WHERE title = 'Hall'")["id"]
    db.execute("UPDATE library_tracks SET video_id = 'v2' WHERE id = ?", (track_id,))
    db.execute(
        "INSERT INTO previews (id, url, data, created_at, updated_at) VALUES ('p0', ?, '{}', 0, 0)",
        ("https://music.youtube.com/playlist?list=OLAK5uy_x",),
    )
    db.execute(
        "INSERT INTO jobs (id, preview_id, spec, state, created_at) "
        "VALUES ('j0', 'p0', '{}', 'done', 0)"
    )
    db.execute("INSERT INTO job_tracks (job_id, track_key, state) VALUES ('j0', 'v2', 'done')")

    def t(key: str, title: str, n: int) -> TrackMeta:
        return TrackMeta(key, key, None, title, "Nora Bright", 200.0, n, None)

    fake = Preview.__new__(Preview)
    fake.tracks = [
        t("v1", "Room One", 1),
        t("v2", "Hall", 2),
        t("v3", "Stairs", 3),
        t("v4", "Room Two (feat. Someone)", 4),  # MusicBrainz: "Room Two"
        t("v5", "Attic (Live)", 5),  # not the missing "Attic"
    ]
    calls: list[dict] = []

    async def create(url: str, *, allow_duplicate: bool = False) -> str:
        assert url.startswith("https://music.youtube.com/")
        assert allow_duplicate  # the album is in the library by design
        return "new"

    async def select_missing(pid: str, missing: dict[str, list[str]]) -> Any:
        assert pid == "new"
        calls.append(missing)
        for track in fake.tracks:  # the preview's format: opus
            track.selected = track.key in missing["opus"]
        return fake

    monkeypatch.setattr(preview, "create_preview", create)
    monkeypatch.setattr(preview, "get_preview", lambda pid: fake)
    monkeypatch.setattr(preview, "select_missing", select_missing)

    r = api_client().post(f"/api/library/{album_id}/completeness", json={"fetch_missing": True})

    assert r.status_code == 200, r.text
    assert r.json() == {"preview_id": "new", "selected": 2}
    assert calls == [{"opus": ["v3", "v4"]}]


@pytest.mark.parametrize(
    ("chapter", "found", "opened"),
    [
        (None, "MPREb_two", "https://music.youtube.com/browse/MPREb_two"),
        (None, None, "https://music.youtube.com/watch?v=aaaaaaaaaaa"),  # album not known
        (0, "MPREb_two", "https://music.youtube.com/watch?v=aaaaaaaaaaa"),  # album video
    ],
)
def test_fetch_missing_opens_the_album_of_a_pasted_song(
    lib: config.Config, sine_files, monkeypatch, chapter, found, opened
) -> None:
    """One song saved from its own link: that link holds no other track of the album."""
    _folder, album_id = _with_release(lib.library, sine_files)
    video = "aaaaaaaaaaa"
    db.execute("UPDATE library_tracks SET video_id = ?, chapter_index = ?", (video, chapter))
    db.execute(
        "INSERT INTO previews (id, url, data, created_at, updated_at) VALUES ('p0', ?, '{}', 0, 0)",
        (f"https://music.youtube.com/watch?v={video}",),
    )
    db.execute(
        "INSERT INTO jobs (id, preview_id, spec, state, created_at) "
        "VALUES ('j0', 'p0', '{}', 'done', 0)"
    )
    db.execute(
        "INSERT INTO job_tracks (job_id, track_key, state) VALUES ('j0', ?, 'done')", (video,)
    )
    fake = Preview.__new__(Preview)
    fake.tracks = [TrackMeta("v3", "v3", None, "Stairs", "Nora Bright", 240.0, 3, None)]
    urls: list[str] = []

    async def create(url: str, *, allow_duplicate: bool = False) -> str:
        urls.append(url)
        return "new"

    async def select_missing(_pid: str, _missing: dict[str, list[str]]) -> Any:
        return fake

    async def track_album_id(video_id: str) -> str | None:
        assert video_id == video
        return found

    monkeypatch.setattr(preview, "create_preview", create)
    monkeypatch.setattr(preview, "get_preview", lambda _pid: fake)
    monkeypatch.setattr(preview, "select_missing", select_missing)
    monkeypatch.setattr(ytmusic, "track_album_id", track_album_id, raising=False)

    r = api_client().post(f"/api/library/{album_id}/completeness", json={"fetch_missing": True})

    assert r.status_code == 200, r.text
    assert urls == [opened]


# ---------------------------------------------------------------- archive, cover


def test_remove_from_archive(lib: config.Config, sine_files) -> None:
    folder = _two_rooms(lib.library, sine_files)
    _scan()
    album_id = _album_id(folder)
    for vid, path in (("a", folder / "02 - Hall.opus"), ("b", lib.library / "elsewhere.opus")):
        db.execute(
            "INSERT INTO archive (video_id, chapter_index, format, path, album_id, "
            "downloaded_at) VALUES (?, -1, 'opus', ?, NULL, 0)",
            (vid, str(path)),
        )
    r = api_client().delete(f"/api/library/{album_id}/archive")
    assert r.status_code == 200 and r.json() == {"removed": 1}
    assert [r["video_id"] for r in db.query("SELECT video_id FROM archive")] == ["b"]
    assert folder.joinpath("02 - Hall.opus").exists()


def test_change_cover_writes_cover_jpg_and_embeds(lib: config.Config, sine_files) -> None:
    folder = _two_rooms(lib.library, sine_files)
    (folder / "cover.jpg").unlink()
    _scan()
    album_id = _album_id(folder)
    candidate = asyncio.run(covers.register_bytes(_jpeg("blue", 120), Source.USER))

    r = api_client().post(f"/api/library/{album_id}/cover", json={"cover_id": candidate.id})

    assert r.status_code == 200, r.text
    assert r.json()["errors"] == []
    assert (folder / "cover.jpg").is_file()
    for f in folder.glob("*.opus"):
        tags = tagging.read_tags(f)
        assert tags["has_cover"] and tags["title"] in ("room one", "Hall")
    assert r.json()["cover_thumb_url"].startswith("/api/covers/")
    bad = api_client().post(f"/api/library/{album_id}/cover", json={"cover_id": "nope"})
    assert bad.status_code == 404


# ---------------------------------------------------------------- audio (Range)


def test_audio_supports_range(lib: config.Config, sine_files) -> None:
    folder = _two_rooms(lib.library, sine_files)
    _scan()
    album_id = _album_id(folder)
    track = db.query_one("SELECT id, path FROM library_tracks WHERE path LIKE '%.opus' LIMIT 1")
    url = f"/api/library/{album_id}/tracks/{track['id']}/audio"
    size = Path(track["path"]).stat().st_size
    client = api_client()

    full = client.get(url)
    assert full.status_code == 200 and full.headers["content-type"] == "audio/ogg"
    assert full.headers["accept-ranges"] == "bytes" and len(full.content) == size

    part = client.get(url, headers={"Range": "bytes=10-19"})
    assert part.status_code == 206
    assert part.content == Path(track["path"]).read_bytes()[10:20]
    assert part.headers["content-range"] == f"bytes 10-19/{size}"

    assert client.get(url, headers={"Range": f"bytes={size + 5}-"}).status_code == 416
    assert client.get(f"/api/library/{album_id + 1}/tracks/{track['id']}/audio").status_code == 404


def test_audio_refuses_paths_outside_library(lib: config.Config, sine_files, tmp_path) -> None:
    folder = _two_rooms(lib.library, sine_files)
    _scan()
    album_id = _album_id(folder)
    outside = tmp_path / "secret.mp3"
    outside.write_bytes(b"secret")
    link = folder / "03 - link.mp3"
    link.symlink_to(outside)
    for path in (str(outside), str(link)):
        cur = db.execute(
            "INSERT INTO library_tracks (album_id, path, format) VALUES (?, ?, 'mp3')",
            (album_id, path),
        )
        assert cur
    client = api_client()
    for row in db.query(
        "SELECT id FROM library_tracks WHERE path IN (?, ?)", (str(outside), str(link))
    ):
        r = client.get(f"/api/library/{album_id}/tracks/{row['id']}/audio")
        assert r.status_code == 403 and b"secret" not in r.content


# ---------------------------------------------------------------- open folder


def test_open_folder_uses_dbus_then_xdg_open(lib: config.Config, sine_files, monkeypatch) -> None:
    folder = _two_rooms(lib.library, sine_files)
    _scan()
    album_id = _album_id(folder)
    calls: list[list[str]] = []
    results = iter([1, 0])

    def run(args, **kw):
        assert kw["timeout"] and "shell" not in kw
        calls.append(list(args))
        return subprocess.CompletedProcess(args, next(results), b"", b"")

    monkeypatch.setattr(library.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(library.subprocess, "run", run)

    r = api_client().post(f"/api/library/{album_id}/open")

    assert r.status_code == 200 and r.json()["method"] == "xdg-open"
    assert calls[0][:2] == ["/usr/bin/gdbus", "call"]
    assert "org.freedesktop.FileManager1.ShowFolders" in calls[0]
    assert calls[0][-2] == f"['{folder.as_uri()}']" and calls[0][-1] == ""
    assert calls[1] == ["/usr/bin/xdg-open", str(folder)]


def test_open_folder_refused_in_container_mode(lib: config.Config, sine_files, monkeypatch):
    folder = _two_rooms(lib.library, sine_files)
    _scan()
    monkeypatch.setenv("DLAD_MODE", "container")
    config.reset_config_cache()
    r = api_client().post(f"/api/library/{_album_id(folder)}/open")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "container_mode"


# ---------------------------------------------------------------- migration


def test_migration_004_applied(database: config.Config) -> None:
    names = {r["name"] for r in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"library_scan", "library_covers"} <= names
