"""Choosing the music folder in the browser (app/music_folder.py, app/api/music_folder.py)."""

from __future__ import annotations

import os
import tomllib
from collections.abc import Iterator
from pathlib import Path

import pytest

from app import config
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
