"""Choosing the music folder in the browser (app/music_folder.py, app/api/music_folder.py)."""

from __future__ import annotations

import asyncio
import os
import shutil
import threading
import time
import tomllib
from collections.abc import Iterator
from pathlib import Path

import pytest

from app import config, db, jobs, library, music_folder, tagging
from tests.api_client import api_client

URL = "/api/music-folder"


def _config_text(text: str) -> None:
    config.config_dir().joinpath("config.toml").write_text(text, encoding="utf-8")
    config.reset_config_cache()


def _read_config() -> str:
    return config.config_dir().joinpath("config.toml").read_text(encoding="utf-8")


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "home"
    path.mkdir()
    monkeypatch.setenv("HOME", str(path))
    monkeypatch.delenv("XDG_MUSIC_DIR", raising=False)
    return path


@pytest.fixture
def client(database, home: Path) -> Iterator[object]:
    """The app right after an installation: no `library` in config.toml."""
    _config_text("")
    with api_client() as c:
        yield c


# ---------------------------------------------------------------- config.toml


def test_only_the_library_line_changes(home: Path) -> None:
    _config_text(
        '# dlad: plik\nmode = "native"\nport = 8765\nlibrary = "/old"\n'
        'folders = [\n  "/usb",\n]\npot = true # keep\n\n[future]\nlibrary = "other"\n'
    )
    config.save_library(Path("/new"))
    assert _read_config() == (
        '# dlad: plik\nmode = "native"\nport = 8765\nlibrary = "/new"\n'
        'folders = [\n  "/usb",\n]\npot = true # keep\n\n[future]\nlibrary = "other"\n'
    )


def test_missing_library_is_added_above_tables(home: Path) -> None:
    _config_text('# dlad: plik\n\n[future]\nlibrary = "other"\n')
    config.save_library(Path("/new"))
    assert tomllib.loads(_read_config()) == {"library": "/new", "future": {"library": "other"}}
    assert _read_config().startswith("# dlad: plik\n")


def test_text_that_only_looks_like_the_setting_stays(home: Path) -> None:
    note = 'note = """\nlibrary = "in a note"\n"""\n'
    _config_text(note + 'library = "/old"\n')
    config.save_library(Path("/new"))
    assert _read_config() == note + 'library = "/new"\n'


def test_awkward_folder_name_survives(home: Path) -> None:
    config.config_dir().joinpath("config.toml").unlink()
    config.reset_config_cache()
    config.save_library(Path('/mu"zy\\ka/żółć'))
    assert config.load_config().library == Path('/mu"zy\\ka/żółć')


def test_linked_config_file_stays_a_link(home: Path, tmp_path: Path) -> None:
    real = tmp_path / "dotfiles.toml"
    real.write_text("port = 8765\n", encoding="utf-8")
    link = config.config_dir() / "config.toml"
    link.unlink()
    link.symlink_to(real)
    config.reset_config_cache()
    config.save_library(Path("/new"))
    assert link.is_symlink()
    assert tomllib.loads(real.read_text(encoding="utf-8")) == {"port": 8765, "library": "/new"}


def test_running_app_takes_only_the_folder_from_the_file(home: Path) -> None:
    _config_text("port = 8765\n")
    assert config.get_config().port == 8765
    config.config_dir().joinpath("config.toml").write_text("port = 9000\n", encoding="utf-8")
    config.save_library(Path("/new"))
    assert config.get_config().library == Path("/new")
    assert config.get_config().library_chosen
    assert config.get_config().port == 8765  # the server still listens there
    assert tomllib.loads(_read_config())["port"] == 9000


# ---------------------------------------------------------------- API


def test_new_installation_asks_and_proposes(client, home: Path) -> None:
    assert client.get(URL).json() == {
        "chosen": False,
        "can_change": True,
        "busy": False,
        "path": str(home / "Music" / "dlad"),
    }
    assert not (home / "Music").exists()  # GET creates nothing


def test_installation_with_a_folder_does_not_ask(app_env, database) -> None:
    with api_client() as client:
        data = client.get(URL).json()
    assert data["chosen"] is True
    assert data["path"] == str(app_env.library)


def test_choice_works_at_once_and_after_a_restart(client, home: Path) -> None:
    r = client.put(URL, json={"path": "~/Muzyka/nowa"})
    assert r.status_code == 200, r.text
    folder = home / "Muzyka" / "nowa"
    assert r.json()["path"] == str(folder)
    assert r.json()["chosen"] is True
    assert folder.is_dir()
    [library] = [
        f for f in client.get("/api/system/status").json()["folders"] if f["role"] == "library"
    ]
    assert library["path"] == str(folder)
    config.reset_config_cache()
    assert config.get_config().library == folder


@pytest.mark.parametrize("path", ["", "   ", "Muzyka", "/tmp/a\nb", "/tmp/a\u0000b"])
def test_unusable_path_is_refused(client, path: str) -> None:
    r = client.put(URL, json={"path": path})
    assert r.status_code == 400
    assert r.json()["detail"]["message_pl"]
    assert _read_config() == ""


def test_file_is_not_a_folder(client, home: Path) -> None:
    (home / "plik").write_text("x")
    for path in (home / "plik", home / "plik" / "dalej"):
        assert client.put(URL, json={"path": str(path)}).status_code == 400
    assert _read_config() == ""


def test_app_data_cannot_be_the_music_folder(client) -> None:
    for folder in (config.data_dir(), config.data_dir() / "cache", config.config_dir()):
        assert client.put(URL, json={"path": str(folder)}).status_code == 400
    assert _read_config() == ""


@pytest.mark.skipif(os.geteuid() == 0, reason="root may write everywhere")
def test_folder_without_write_permission_is_refused(client, home: Path) -> None:
    locked = home / "zamek"
    locked.mkdir(mode=0o500)
    for path in (locked, locked / "nowy"):
        r = client.put(URL, json={"path": str(path)})
        assert r.status_code == 400
        assert str(path) in r.json()["detail"]["message_pl"]
    assert _read_config() == ""


def test_container_refuses(client, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DLAD_MODE", "container")
    config.reset_config_cache()
    data = client.get(URL).json()
    assert data["can_change"] is False
    assert data["chosen"] is True  # nothing to ask about
    r = client.put(URL, json={"path": str(home / "x")})
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "container_mode"
    assert not (home / "x").exists()


def test_change_needs_the_csrf_token(client, home: Path) -> None:
    r = client.put(URL, json={"path": str(home / "x")}, headers={"X-CSRF-Token": "bad"})
    assert r.status_code == 403
    assert not (home / "x").exists()


# ---------------------------------------------------------------- changing the folder

BUSY = {"active": 0, "queued": 1, "brake": None}


def _album(root: Path, name: str, src: Path, review: int = 0) -> tuple[int, Path]:
    """An album of one track on the disk and in the library."""
    folder = root / "Artist" / name
    folder.mkdir(parents=True)
    file = folder / "01.opus"
    shutil.copy2(src, file)
    db.execute(
        "INSERT INTO library_albums (folder_path, layout, album_artist, album, formats, origin, "
        "needs_review, review_reasons, downloaded_at) "
        "VALUES (?, 'album', 'Artist', ?, '[\"opus\"]', 'scan', ?, '[]', 1)",
        (str(folder), name, review),
    )
    row = db.query_one("SELECT id FROM library_albums WHERE folder_path = ?", (str(folder),))
    album_id = int(row["id"])
    db.execute(
        "INSERT INTO library_tracks (album_id, path, format, title, video_id, chapter_index) "
        "VALUES (?, ?, 'opus', 'Song', ?, 0)",
        (album_id, str(file), f"video-{name}"),
    )
    return album_id, file


def _titles(client) -> list[str]:
    return sorted(a["album"] for a in client.get("/api/library").json()["items"])


def _wait_for_scan(client) -> None:
    deadline = time.monotonic() + 10
    while client.get("/api/library").json()["scan"]["state"] == "running":
        assert time.monotonic() < deadline
        time.sleep(0.02)


@pytest.fixture
def running(app_env, database, home: Path) -> Iterator[object]:
    """The app with a chosen folder."""
    _config_text(f'library = "{app_env.library}"\n')
    with api_client() as c:
        _wait_for_scan(c)
        yield c


def test_old_albums_leave_the_library_and_come_back(
    running, home: Path, sine_files: dict[str, Path]
) -> None:
    old = config.get_config().library
    old_id, file = _album(old, "Old one", sine_files["opus"], review=1)
    # The name of the new folder starts like the old one: it must not count as inside it.
    new = old.with_name(old.name + " 2")
    assert _titles(running) == ["Old one"]

    assert running.put(URL, json={"path": str(new)}).status_code == 200
    data = running.get("/api/library").json()
    assert (data["items"], data["total"], data["review_count"]) == ([], 0, 0)
    assert running.get(f"/api/library/{old_id}").status_code == 404
    assert running.get("/api/library/folders?q=Artist").json()["items"] == []
    assert library.find_duplicate("Artist", "Old one", None) is None
    assert library.find_chapter_album("video-Old one") is None
    assert file.is_file()

    assert running.put(URL, json={"path": str(old)}).status_code == 200
    _wait_for_scan(running)
    data = running.get("/api/library").json()
    assert ([a["id"] for a in data["items"]], data["review_count"]) == ([old_id], 1)
    assert library.find_duplicate("Artist", "Old one", None)["id"] == old_id
    assert library.find_chapter_album("video-Old one")["id"] == old_id


def test_music_already_in_the_new_folder_shows_up(
    running, home: Path, sine_files: dict[str, Path]
) -> None:
    folder = home / "Zbiory" / "Artist" / "Found"
    folder.mkdir(parents=True)
    shutil.copy2(sine_files["opus"], folder / "01.opus")
    assert running.put(URL, json={"path": str(home / "Zbiory")}).status_code == 200
    _wait_for_scan(running)
    [album] = running.get("/api/library").json()["items"]
    assert album["folder"] == "Artist/Found"


def test_change_is_refused_while_the_queue_works(
    running, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = str(config.get_config().library)
    monkeypatch.setattr(jobs.get_manager(), "status", lambda: BUSY)
    r = running.put(URL, json={"path": str(home / "x")})
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "busy")
    assert running.get(URL).json()["path"] == old
    assert not (home / "x").exists()
    # The folder in use is no change, so nothing stands in its way.
    assert running.put(URL, json={"path": old}).status_code == 200


def test_change_is_refused_when_a_download_starts_meanwhile(
    running, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = config.get_config().library
    real = music_folder._prepare

    def prepare(text: str) -> Path:
        folder = real(text)
        monkeypatch.setattr(jobs.get_manager(), "status", lambda: BUSY)
        return folder

    monkeypatch.setattr(music_folder, "_prepare", prepare)
    assert running.put(URL, json={"path": str(home / "x")}).status_code == 409
    assert config.get_config().library == old


def test_change_is_refused_while_album_files_change(running, home: Path) -> None:
    with library.changing_files():
        r = running.put(URL, json={"path": str(home / "x")})
    assert (r.status_code, r.json()["detail"]["code"]) == (409, "busy")
    assert running.put(URL, json={"path": str(home / "x")}).status_code == 200


@pytest.mark.parametrize("operation", ["move", "cover", "refresh"])
async def test_operations_on_album_files_block_the_change(
    app_env, database, sine_files: dict[str, Path], monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    album_id, _file = _album(config.get_config().library, "A", sine_files["opus"])
    seen: list[bool] = []

    async def stop_here(*_args: object, **_kw: object) -> None:
        seen.append(library.files_changing())
        raise library.LibraryError("stop", "stop")

    monkeypatch.setattr(library, "_sanitize_folder", stop_here)
    monkeypatch.setattr(library, "_plan_refresh", stop_here)
    monkeypatch.setattr(library.covers, "get_candidate", lambda _id: object())
    monkeypatch.setattr(library.covers, "full_image", stop_here)
    call = {
        "move": lambda: library.move_album(album_id, "x"),
        "cover": lambda: library.set_cover(album_id, "c"),
        "refresh": lambda: library.refresh_apply(album_id),
    }[operation]
    with pytest.raises(library.LibraryError, match="stop"):
        await call()
    assert seen == [True]
    assert not library.files_changing()


async def test_running_scan_stops_and_the_new_folder_is_scanned(
    app_env, database, home: Path, sine_files: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    old = config.get_config().library
    _config_text(f'library = "{old}"\n')
    for i in range(3):
        folder = old / "Artist" / f"Album {i}"
        folder.mkdir(parents=True)
        shutil.copy2(sine_files["opus"], folder / "01.opus")
    new = home / "new"
    (new / "Artist" / "Fresh").mkdir(parents=True)
    shutil.copy2(sine_files["opus"], new / "Artist" / "Fresh" / "01.opus")
    reading, go_on = threading.Event(), threading.Event()
    real = tagging.read_tags

    def slow(path: Path) -> dict:
        reading.set()
        assert go_on.wait(10)
        return real(path)

    monkeypatch.setattr(tagging, "read_tags", slow)
    library.start_scan()
    assert await asyncio.to_thread(reading.wait, 10)
    change = asyncio.create_task(music_folder.choose(str(new)))
    await asyncio.sleep(0.2)
    assert config.get_config().library == old  # waits for the folder being read
    go_on.set()
    assert (await change)["path"] == str(new)
    while library.scan_running():
        await asyncio.sleep(0.02)
    stored = {Path(r["folder_path"]).name for r in db.query("SELECT * FROM library_albums")}
    assert stored == {"Album 0", "Fresh"}
    assert library.scan_status()["state"] == "done"


async def test_refused_change_lets_the_scan_go_on(
    app_env, database, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _config_text(f'library = "{config.get_config().library}"\n')
    monkeypatch.setattr(config, "save_library", _no_space)
    library.start_scan(full=True)
    with pytest.raises(music_folder.FolderError):
        await music_folder.choose(str(home / "x"))
    while library.scan_running():
        await asyncio.sleep(0.02)
    status = library.scan_status()
    assert (status["state"], status["full"]) == ("done", True)


def _no_space(_folder: Path) -> None:
    raise OSError("No space left on device")
