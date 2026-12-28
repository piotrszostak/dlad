"""The "Przeglądaj" folder list (app/folder_browser.py, app/api/folder_browser.py)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from app import config, folder_browser, paths
from tests.api_client import api_client

URL = "/api/music-folder/browse"
needs_permissions = pytest.mark.skipif(os.geteuid() == 0, reason="root ignores permissions")


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "home"
    path.mkdir()
    monkeypatch.setenv("HOME", str(path))
    return path


@pytest.fixture
def mounts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Fake mount table; append a path to `mounts` through `_mount`."""
    table = tmp_path / "mountinfo"
    table.write_text("", encoding="utf-8")
    monkeypatch.setattr(paths, "MOUNTINFO_PATH", table)
    monkeypatch.setattr(folder_browser, "DISK_ROOTS", (tmp_path / "media",))
    return []


def _mount(tmp_path: Path, point: Path) -> Path:
    point.mkdir(parents=True, exist_ok=True)
    escaped = str(point).replace(" ", "\\040")
    with (tmp_path / "mountinfo").open("a", encoding="utf-8") as table:
        table.write(f"40 1 8:1 / {escaped} rw - ext4 /dev/sda1 rw\n")
    return point


@pytest.fixture
def client(database, home: Path, mounts: list[Path]) -> Iterator[object]:
    with api_client() as c:
        yield c


def _get(client, path: str | Path | None = None):
    return client.get(URL, params={} if path is None else {"path": str(path)})


def _names(response) -> list[str]:
    assert response.status_code == 200, response.text
    return [f["name"] for f in response.json()["folders"]]


def _mkdirs(base: Path, *names: str) -> None:
    for name in names:
        (base / name).mkdir(parents=True)


# ---------------------------------------------------------------- listing


def test_empty_path_is_home(client, home: Path) -> None:
    _mkdirs(home, "Muzyka")
    (home / "notatki.txt").write_text("x")
    for path in (None, "", "  "):
        data = _get(client, path).json()
        assert data == {
            "path": str(home),
            "name": "Katalog domowy",
            "parent": None,
            "places": [{"name": "Katalog domowy", "path": str(home)}],
            "folders": [{"name": "Muzyka", "path": str(home / "Muzyka")}],
            "missing": False,
            "truncated": False,
        }


def test_subfolder_has_name_and_parent(client, home: Path) -> None:
    _mkdirs(home, "a/b")
    data = _get(client, home / "a" / "b").json()
    assert (data["name"], data["parent"], data["folders"]) == ("b", str(home / "a"), [])
    assert _get(client, "~/a").json()["path"] == str(home / "a")


def test_order_is_natural_and_polish(client, home: Path) -> None:
    names = ["źle", "Zoo", "płyta 10", "płyta 2", "łąka", "lato", "Ćma", "cyrk", "dom", "żaba"]
    _mkdirs(home, *names)
    assert _names(_get(client)) == [
        "cyrk", "Ćma", "dom", "lato", "łąka", "płyta 2", "płyta 10", "Zoo", "źle", "żaba",
    ]  # fmt: skip


def test_long_list_is_cut(client, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(folder_browser, "MAX_FOLDERS", 3)
    _mkdirs(home, "a", "b", "c")
    assert _get(client).json()["truncated"] is False
    _mkdirs(home, "d")
    response = _get(client)
    assert _names(response) == ["a", "b", "c"]
    assert response.json()["truncated"] is True


def test_missing_path_gives_the_nearest_folder(client, home: Path) -> None:
    _mkdirs(home, "Muzyka")
    data = _get(client, home / "Muzyka" / "nowy" / "jeszcze").json()
    assert (data["path"], data["missing"]) == (str(home / "Muzyka"), True)


def test_file_gives_its_folder(client, home: Path) -> None:
    _mkdirs(home, "Muzyka")
    (home / "Muzyka" / "a.mp3").write_text("x")
    data = _get(client, home / "Muzyka" / "a.mp3").json()
    assert (data["path"], data["missing"]) == (str(home / "Muzyka"), False)
    data = _get(client, home / "Muzyka" / "a.mp3" / "x").json()
    assert (data["path"], data["missing"]) == (str(home / "Muzyka"), True)


def test_folder_deleted_during_listing_is_skipped(
    client, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _mkdirs(home, "a", "b")
    real = folder_browser._usable

    def vanish(entry: Path, *args) -> bool:
        if entry.name == "a" and entry.exists():
            entry.rmdir()
        return real(entry, *args)

    monkeypatch.setattr(folder_browser, "_usable", vanish)
    assert _names(_get(client)) == ["b"]


# ---------------------------------------------------------------- places


def test_mounted_disks_are_places(client, tmp_path: Path, home: Path) -> None:
    stick = _mount(tmp_path, tmp_path / "media" / "ja" / "Mój dysk")
    _mkdirs(stick, "Muzyka")
    _mount(tmp_path, tmp_path / "elsewhere")
    _mount(tmp_path, tmp_path / "media" / ".snapshots")
    (tmp_path / "media" / "unmounted").mkdir()
    data = _get(client, stick).json()
    assert data["places"] == [
        {"name": "Katalog domowy", "path": str(home)},
        {"name": "Mój dysk", "path": str(stick)},
    ]
    assert (data["name"], data["parent"]) == ("Mój dysk", None)
    assert _get(client, stick / "Muzyka").json()["parent"] == str(stick)
    assert _get(client, stick.parent).status_code == 403


@needs_permissions
def test_unreadable_disk_is_not_offered(client, tmp_path: Path) -> None:
    stick = _mount(tmp_path, tmp_path / "media" / "cudzy")
    stick.chmod(0)
    try:
        assert len(_get(client).json()["places"]) == 1
    finally:
        stick.chmod(0o755)


# ---------------------------------------------------------------- what is refused


def test_outside_paths_all_look_the_same(client, tmp_path: Path, home: Path) -> None:
    outside = tmp_path / "secret"
    _mkdirs(outside, "inner")
    (outside / "file").write_text("x")
    (home / "link").symlink_to(outside)
    (home / "dangling").symlink_to(tmp_path / "nothing")
    bodies = []
    for path in (
        outside, outside / "file", outside / "nope", tmp_path / "nope", "/", "/etc",
        home / "..", home / ".." / "secret", home / "link", home / "link" / "inner",
        home / "link" / "nope", home / "dangling", "~root",
    ):  # fmt: skip
        response = _get(client, path)
        if str(path) == "~root" and response.status_code == 400:
            continue
        assert response.status_code == 403, path
        bodies.append(response.json())
    assert all(body == bodies[0] for body in bodies)
    assert bodies[0]["detail"]["code"] == "outside_places"
    assert "secret" not in bodies[0]["detail"]["message_pl"]


def test_dotdot_that_stays_inside_is_fine(client, home: Path) -> None:
    _mkdirs(home, "a", "b")
    assert _get(client, home / "a" / ".." / "b").json()["path"] == str(home / "b")


def test_hidden_folders_are_refused_whether_they_exist_or_not(client, home: Path) -> None:
    _mkdirs(home, ".ssh", "a/.git/x", "visible")
    (home / "to-hidden").symlink_to(home / ".ssh")
    (home / ".bashrc").write_text("x")
    bodies = []
    for path in (".ssh", ".nope", ".bashrc", "a/.git", "a/.git/x", "to-hidden", "to-hidden/n"):
        response = _get(client, home / path)
        assert response.status_code == 403, path
        bodies.append(response.json())
    assert all(body == bodies[0] for body in bodies)
    assert _names(_get(client)) == ["a", "visible"]
    assert _names(_get(client, home / "a")) == []


def test_links_are_listed_only_when_they_stay_inside(client, tmp_path: Path, home: Path) -> None:
    _mkdirs(home, "music", ".hidden")
    (tmp_path / "secret").mkdir()
    (home / "inside").symlink_to(home / "music")
    (home / "outside").symlink_to(tmp_path / "secret")
    (home / "hidden").symlink_to(home / ".hidden")
    (home / "broken").symlink_to(home / "nope")
    (home / "loop").symlink_to(home / "loop")
    assert _names(_get(client)) == ["inside", "music"]
    assert _get(client, home / "inside").json()["path"] == str(home / "music")
    assert _get(client, home / "loop").status_code in (400, 403)


def test_the_apps_own_folders_are_left_out(
    client, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(home / "data"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / "conf"))
    _mkdirs(home, "data/dlad/logs", "conf/dlad")
    config.reset_config_cache()
    (home / "to-data").symlink_to(home / "data" / "dlad")
    assert _names(_get(client, home / "data")) == []
    assert _names(_get(client, home / "conf")) == []
    assert _names(_get(client)) == ["conf", "data"]
    for path in ("data/dlad", "data/dlad/logs", "data/dlad/nope", "conf/dlad", "to-data"):
        assert _get(client, home / path).status_code == 403, path


@needs_permissions
def test_unreadable_folder_is_an_error_not_an_empty_list(client, home: Path) -> None:
    _mkdirs(home, "locked/sub", "no-enter", "ok")
    (home / "locked").chmod(0)
    (home / "no-enter").chmod(0o600)
    try:
        assert _names(_get(client)) == ["ok"]
        for path in ("locked", "locked/sub", "no-enter"):
            response = _get(client, home / path)
            assert response.status_code == 403, path
            assert response.json()["detail"]["code"] == "unreadable"
    finally:
        (home / "locked").chmod(0o755)
        (home / "no-enter").chmod(0o755)


@pytest.mark.parametrize("path", ["muzyka", "./x", "/tmp/a\x00b", "/tmp/a\nb", "/" + "a" * 4096])
def test_bad_text_is_rejected(client, path: str) -> None:
    response = _get(client, path)
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "bad_folder"


def test_names_the_window_could_not_save_are_left_out(client, home: Path) -> None:
    _mkdirs(home, "ok", "new\nline", "space ")
    os.mkdir(os.fsencode(home) + b"/bad\xff")
    assert _names(_get(client)) == ["ok"]


def test_container_refuses(client, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DLAD_MODE", "container")
    config.reset_config_cache()
    response = _get(client)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "container_mode"
