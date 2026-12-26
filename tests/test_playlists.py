"""Playlists folder in the interface language: choosing it and renaming it (app/playlists.py)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app import config, db, i18n, library, playlists, preview, settings
from app.models import LayoutMode, TrackMeta
from app.worker import entry
from tests.api_client import api_client


@pytest.fixture
def client(database):
    with api_client() as c:
        yield c


def _library_row(root: Path, folder: str) -> Path:
    """A playlist file on disk and in every table that stores its path."""
    path = root / folder / "Mix" / "01 - A - B.opus"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"x")
    rel = f"{folder}/Mix"
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO library_albums (id, folder_path, layout, cover_path, origin) "
            "VALUES (1, ?, 'playlist', NULL, 'dlad')",
            (str(path.parent),),
        )
        conn.execute(
            "INSERT INTO library_tracks (album_id, path, format) VALUES (1, ?, 'opus')",
            (str(path),),
        )
        conn.execute(
            "INSERT INTO archive (video_id, format, path, album_id, downloaded_at) "
            "VALUES ('v', 'opus', ?, 1, 0)",
            (str(path),),
        )
        conn.execute(
            "INSERT INTO jobs (id, preview_id, spec, state, created_at) "
            "VALUES ('j', 'p', ?, 'done', 0)",
            (db.dumps({"target_root": str(root)}),),
        )
        conn.execute(
            "INSERT INTO job_tracks (job_id, track_key, state, final_path) "
            "VALUES ('j', 'k', 'done', ?)",
            (str(path),),
        )
        conn.execute("INSERT INTO job_meta (job_id, folder) VALUES ('j', ?)", (rel,))
    return path


def _stored_paths() -> set[str]:
    return {
        db.query_one(sql)[0]
        for sql in (
            "SELECT path FROM library_tracks",
            "SELECT path FROM archive",
            "SELECT final_path FROM job_tracks",
        )
    }


# ---------------------------------------------------------------- choosing the folder


def test_new_library_gets_the_folder_in_the_current_language(app_env: config.Config) -> None:
    i18n.use("en")
    assert playlists.folder(app_env.library) == "Playlists"
    i18n.use("pl")
    assert playlists.folder(app_env.library) == "Playlisty"


def test_existing_folder_is_used_whatever_the_language(app_env: config.Config) -> None:
    (app_env.library / "Playlisty").mkdir()
    i18n.use("en")
    assert playlists.folder(app_env.library) == "Playlisty"


@pytest.mark.parametrize("name", ["Playlisty", "Playlists"])
def test_scan_knows_both_names(app_env: config.Config, name: str) -> None:
    root = app_env.library
    assert library._layout_for(root / name / "Mix", root) == LayoutMode.PLAYLIST.value


def test_file_names_use_the_given_folder_or_the_language(app_env: config.Config) -> None:
    track = TrackMeta(
        key="k",
        video_id="v",
        chapter_index=None,
        title="B",
        artist="A",
        duration_s=None,
        track_number=None,
        disc_number=None,
    )
    payload = {
        "layout": "playlist",
        "tracks": [track.__dict__],
        "template": "x",
        "ext": "opus",
        "playlist_name": "Mix",
    }
    i18n.use("en")

    def rel(**extra: str) -> str:
        return entry._build_paths({**payload, **extra})["paths"]["k"]["rel_path"]

    assert rel() == "Playlists/Mix/01 - A - B.opus"
    assert rel(playlists_folder="Playlisty") == "Playlisty/Mix/01 - A - B.opus"


def test_unnamed_chapters_follow_the_language(app_env: config.Config) -> None:
    i18n.use("en")
    assert preview.chapter_titles(["", "Two", "Three"])[0] == ("", "Chapter 1")


# ---------------------------------------------------------------- changing the language


def test_language_change_renames_the_folder_and_stored_paths(client, app_env) -> None:
    root = app_env.library
    old = _library_row(root, "Playlisty")
    (root / "Playlisty" / "Mix" / "notes.txt").write_text("mine")

    answer = client.put("/api/settings", json={"language": "en"})
    assert answer.status_code == 200
    assert "notice" not in answer.json()
    new = root / "Playlists" / "Mix" / old.name
    assert new.is_file() and (new.parent / "notes.txt").is_file()
    assert not (root / "Playlisty").exists()
    assert _stored_paths() == {str(new)}
    row = db.query_one("SELECT folder_path FROM library_albums")
    assert row["folder_path"] == str(new.parent)
    assert db.query_one("SELECT folder FROM job_meta")["folder"] == "Playlists/Mix"

    client.put("/api/settings", json={"language": "pl"})
    assert old.is_file() and _stored_paths() == {str(old)}


def test_similar_names_are_left_alone(client, app_env) -> None:
    root = app_env.library
    _library_row(root, "Playlisty")
    other = str(root / "Playlisty 2" / "a.opus")
    db.execute(
        "INSERT INTO archive (video_id, format, path, downloaded_at) VALUES ('w', 'opus', ?, 0)",
        (other,),
    )
    client.put("/api/settings", json={"language": "en"})
    assert db.query_one("SELECT path FROM archive WHERE video_id = 'w'")["path"] == other


def test_folder_with_the_new_name_is_never_merged(client, app_env) -> None:
    root = app_env.library
    old = _library_row(root, "Playlisty")
    (root / "Playlists").mkdir()
    (root / "Playlists" / "mine.txt").write_text("mine")
    answer = client.put("/api/settings", json={"language": "en"}).json()
    assert answer["language"] == "en"
    assert "Playlisty" in answer["notice"] and "Playlists" in answer["notice"]
    assert old.is_file() and _stored_paths() == {str(old)}


def test_failed_rename_is_reported_and_the_old_folder_stays_in_use(
    client, app_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = _library_row(app_env.library, "Playlisty")

    def refuse(*_args: object) -> None:
        raise PermissionError("read-only")

    monkeypatch.setattr(playlists.paths, "rename_dir", refuse)
    answer = client.put("/api/settings", json={"language": "en"}).json()
    assert "read-only" in answer["notice"]
    assert _stored_paths() == {str(old)}
    assert playlists.folder(app_env.library) == "Playlisty"


def test_database_error_puts_the_folder_back(
    database: config.Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app import jobs

    jobs._ensure_schema()
    old = _library_row(database.library, "Playlisty")

    def broken(*_args: object) -> None:
        raise RuntimeError("db")

    monkeypatch.setattr(playlists, "_update_database", broken)
    i18n.use("en")
    with pytest.raises(RuntimeError):
        asyncio.run(playlists.rename_to_language())
    assert old.is_file() and not (database.library / "Playlists").exists()


def test_planned_path_follows_a_rename_made_meanwhile(app_env: config.Config) -> None:
    (app_env.library / "Playlists").mkdir()
    i18n.use("en")
    rel = playlists.current_path(app_env.library, "Playlisty/Mix/01 - A - B.opus")
    assert rel == "Playlists/Mix/01 - A - B.opus"
    assert playlists.current_path(app_env.library, "Other/x.opus") == "Other/x.opus"


def test_other_settings_do_not_touch_the_folder(client, app_env) -> None:
    old = _library_row(app_env.library, "Playlists")
    client.put("/api/settings", json={"replaygain": False})
    assert old.is_file()
    assert settings.get_settings()["replaygain"] is False
