from __future__ import annotations

from pathlib import Path

import pytest

from app import config


@pytest.fixture
def empty_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.delenv("XDG_MUSIC_DIR", raising=False)
    return home


def test_default_library_is_music_folder(empty_config: Path) -> None:
    assert config.load_config().library == empty_config / "Music" / "dlad"


def test_default_library_follows_xdg_music_dir(
    empty_config: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_MUSIC_DIR", str(tmp_path / "muzyka"))
    assert config.load_config().library == tmp_path / "muzyka" / "dlad"


def test_relative_xdg_music_dir_is_ignored(
    empty_config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_MUSIC_DIR", "Muzyka")
    assert config.load_config().library == empty_config / "Music" / "dlad"


def test_library_from_config_file_wins(empty_config: Path, tmp_path: Path) -> None:
    cdir = tmp_path / "config" / "dlad"
    cdir.mkdir(parents=True)
    (cdir / "config.toml").write_text('library = "/srv/music"\n', encoding="utf-8")
    assert config.load_config().library == Path("/srv/music")
