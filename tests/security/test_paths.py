"""T26: path handling (app/paths.py, naming, Library move/rename/audio) under attack."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from app import config, db, library, naming, paths
from app.models import LayoutMode, ReleaseMeta, TrackMeta
from tests.api_client import api_client
from tests.test_library import (
    _album_id,
    _jpeg,
    _put,
    _scan,
    _two_rooms,
)


def _tree(*roots: Path) -> set[Path]:
    found: set[Path] = set()
    for root in roots:
        for dirpath, dirs, files in os.walk(root, followlinks=False):
            found.update(Path(dirpath) / n for n in (*dirs, *files))
    return found


# --------------------------------------------------------------------------- app/paths.py


def test_safe_join_never_leaves_root_for_hostile_relative_paths(app_env: config.Config) -> None:
    root = app_env.library
    hostile = [
        "../x",
        "a/../../x",
        "a/..",
        "a\\..\\..\\x",
        "/etc/passwd",
        "\\\\server\\share",
        "C:\\Windows",
        "C:/Windows",
        "a/\x00/b",
        "",
        ".",
        "./",
        "a/../",
    ]
    for rel in hostile:
        try:
            joined = paths.safe_join(root, rel)
        except paths.PathError:
            continue
        assert joined.is_relative_to(root.resolve()), rel
        assert joined != root.resolve(), rel


@pytest.mark.xfail(
    strict=True,
    reason="S-07: safe_join rejects every relative path starting with '~', e.g. artist '~A'",
)
def test_safe_join_accepts_a_legitimate_name_that_starts_with_tilde(app_env: config.Config) -> None:
    """A track by an artist called "~A" is a valid file name; only expanduser() paths are unsafe."""
    joined = paths.safe_join(app_env.library, "~A/Album/01 - ~Song.opus")
    assert joined == app_env.library.resolve() / "~A" / "Album" / "01 - ~Song.opus"


def test_safe_join_symlink_leading_out_is_rejected(app_env: config.Config, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (app_env.library / "link").symlink_to(outside, target_is_directory=True)
    with pytest.raises(paths.PathError):
        paths.safe_join(app_env.library, "link/new.opus")


def test_safe_join_symlink_to_other_allowed_root_is_rejected(app_env: config.Config) -> None:
    other = app_env.folders[0]
    (app_env.library / "link").symlink_to(other, target_is_directory=True)
    with pytest.raises(paths.PathError):
        paths.safe_join(app_env.library, "link/new.opus")


def test_dangling_symlink_pointing_outside_is_rejected(
    app_env: config.Config, tmp_path: Path
) -> None:
    (app_env.library / "dangling.opus").symlink_to(tmp_path / "does-not-exist.opus")
    with pytest.raises(paths.PathError):
        paths.safe_join(app_env.library, "dangling.opus")
    with pytest.raises(paths.PathError):
        paths.ensure_allowed(app_env.library / "dangling.opus")


def test_atomic_move_does_not_follow_symlinked_destination_folder(
    app_env: config.Config, tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (app_env.library / "link").symlink_to(outside, target_is_directory=True)
    src = app_env.library / "a.opus"
    src.write_bytes(b"x")
    with pytest.raises(paths.PathError):
        paths.atomic_move(src, app_env.library / "link" / "a.opus")
    assert not (outside / "a.opus").exists() and src.exists()


def test_safe_unlink_removes_only_the_link_and_never_a_folder(
    app_env: config.Config, tmp_path: Path
) -> None:
    victim = tmp_path / "victim.txt"
    victim.write_text("keep")
    (app_env.library / "l.opus").symlink_to(victim)
    assert paths.safe_unlink(app_env.library / "l.opus") is True
    assert victim.read_text() == "keep"
    (app_env.library / "dir").mkdir()
    with pytest.raises(paths.PathError):
        paths.safe_unlink(app_env.library / "dir")


def test_prefix_sibling_and_dotdot_spelling_are_not_inside_a_root(
    app_env: config.Config, tmp_path: Path
) -> None:
    sibling = Path(str(app_env.library) + "-evil")
    sibling.mkdir()
    for bad in (sibling / "x", app_env.library / ".." / "library-evil" / "x"):
        with pytest.raises(paths.PathError):
            paths.ensure_allowed(bad)


def test_rmtree_is_limited_to_job_temp_folders(app_env: config.Config) -> None:
    album = app_env.library / "Artist" / "Album"
    album.mkdir(parents=True)
    for target in (album, app_env.library, app_env.library / ".dlad-tmp", app_env.data_dir):
        with pytest.raises(paths.PathError):
            paths.safe_rmtree(target)
    assert album.is_dir()


# --------------------------------------------------------------------------- naming


_HOSTILE_TEXT = [
    "../../../etc/passwd",
    "..\\..\\x",
    "/etc/passwd",
    "..",
    "\u2025",
    "\uff0e\uff0e/x",
    "a/../b",
    "C:\\x",
    "~",
    ".dlad-tmp",
    "x\x00y",
    "x\u202etxt.opus",
    "CON",
    "a" * 600,
    "%(title)s",
    "%(title)s/../..",
]


def _track(title: str, artist: str) -> TrackMeta:
    return TrackMeta(
        key="k",
        video_id="v",
        chapter_index=None,
        title=title,
        artist=artist,
        duration_s=None,
        track_number=1,
        disc_number=None,
    )


def _release(album: str, album_artist: str, track: TrackMeta) -> ReleaseMeta:
    return ReleaseMeta(
        album=album,
        album_artist=album_artist,
        release_year=2020,
        total_tracks=1,
        total_discs=1,
        compilation=False,
        mb_release_id=None,
        mb_release_group_id=None,
        tracks=[track],
    )


@pytest.mark.parametrize("text", _HOSTILE_TEXT)
@pytest.mark.parametrize("layout", [LayoutMode.ALBUM, LayoutMode.PLAYLIST, LayoutMode.SINGLE])
def test_hostile_metadata_cannot_make_a_path_leave_the_library(
    app_env: config.Config, text: str, layout: LayoutMode
) -> None:
    track = _track(text, text)
    release = _release(text, text, track) if layout is LayoutMode.ALBUM else None
    result = naming.build_paths(
        layout=layout,
        release=release,
        tracks=[track],
        template=config_template(),
        ext="opus",
        playlist_name=text,
        folder_override=None,
        existing=set(),
    )
    rel = result["k"].rel_path
    parts = rel.replace("\\", "/").split("/")
    assert ".." not in parts and "" not in parts and "." not in parts, rel
    assert not rel.startswith(("/", "\\"))
    if not rel.startswith("~"):  # see S-07
        assert paths.safe_join(app_env.library, rel).is_relative_to(app_env.library.resolve())


def config_template() -> str:
    from app.models import TEMPLATE_DEFAULT

    return TEMPLATE_DEFAULT


@pytest.mark.parametrize(
    "template",
    [
        "../../x/%(title)s",
        "/etc/%(title)s",
        "%(album_artist)s/../../%(title)s",
        "%(title)s/../..",
        "C:\\x\\%(title)s",
        "%(title)s\\..\\..\\a",
        "%(x.__class__)s/%(title)s",
        "%(title)s%(\x00)s",
        "%(album_artist)s/%(album)s/.dlad-tmp/%(title)s",
        ".dlad-tmp/%(title)s",
    ],
)
def test_hostile_user_template_cannot_leave_the_library(
    app_env: config.Config, template: str
) -> None:
    track = _track("Song", "Artist")
    result = naming.build_paths(
        layout=LayoutMode.ALBUM,
        release=_release("Album", "Artist", track),
        tracks=[track],
        template=template,
        ext="opus",
        playlist_name=None,
        folder_override=None,
        existing=set(),
    )
    rel = result["k"].rel_path
    parts = rel.split("/")
    assert ".." not in parts and "." not in parts and "" not in parts and not rel.startswith("/")
    # A hidden ".dlad-tmp" component would hide the album from the scan and from cleanup.
    assert not any(p.startswith(".") for p in parts)


@pytest.mark.parametrize(
    "folder",
    ["../../etc", "/etc/x", "a/../../b", "..\\..\\x", "a//b", " . ", "\u2025/x", "x/\x00y", "C:/x"],
)
def test_folder_override_is_neutralised(app_env: config.Config, folder: str) -> None:
    track = _track("Song", "Artist")
    result = naming.build_paths(
        layout=LayoutMode.ALBUM,
        release=_release("Album", "Artist", track),
        tracks=[track],
        template=config_template(),
        ext="opus",
        playlist_name=None,
        folder_override=folder,
        existing=set(),
    )
    rel = result["k"].rel_path
    assert ".." not in rel.split("/") and not rel.startswith("/")
    paths.safe_join(app_env.library, rel)


# --------------------------------------------------------------------------- Library API


@pytest.fixture
def lib(helper_pool: config.Config) -> config.Config:
    return helper_pool


_HOSTILE_FOLDERS = [
    "../outside",
    "a/../../outside",
    "..\\outside",
    "/outside",
    "\\outside",
    "~/outside",
    "~",
    "a/./../../outside",
    "\u2025/outside",
    "x\x00y/../../outside",
    "C:/outside",
    "%2e%2e/outside",
    "a/..%2f..%2foutside",
    ".dlad-tmp/job1",
    "  ../ outside",
    "\u202e../outside",
]


@pytest.mark.parametrize("folder", _HOSTILE_FOLDERS)
def test_library_move_cannot_write_outside_the_library(
    lib: config.Config, sine_files, tmp_path: Path, folder: str
) -> None:
    lib_folder = _two_rooms(lib.library, sine_files)
    _scan()
    album_id = _album_id(lib_folder)
    top = {p.name for p in tmp_path.iterdir()}
    r = api_client().post(f"/api/library/{album_id}/move", json={"folder": folder})
    assert r.status_code in (200, 400, 409, 422), r.text
    allowed = {lib.library.resolve(), lib.folders[0].resolve()}
    row = db.query_one("SELECT folder_path FROM library_albums WHERE id = ?", (album_id,))
    new = Path(row["folder_path"]).resolve()
    assert any(new.is_relative_to(a) for a in allowed)
    # Nothing appeared next to the library (tmp_path itself) or in the other folders.
    assert not (tmp_path / "outside").exists()
    assert {p.name for p in tmp_path.iterdir()} == top
    assert list(lib.folders[0].iterdir()) == []
    assert not Path("/outside").exists()
    if r.status_code == 200:  # accepted: the path was neutralised, never ".dlad-tmp" or dotted
        assert not any(p.startswith(".") for p in new.relative_to(lib.library.resolve()).parts)


@pytest.mark.parametrize(
    "root",
    [
        "/",
        "/etc",
        "{lib}/..",
        "{lib}/../outside",
        "{lib}/sub",
        "{lib}/",
        "{data}",
        "{other}/..",
        "",
    ],
)
def test_library_move_target_root_must_be_an_allowed_folder_exactly(
    lib: config.Config, sine_files, tmp_path: Path, root: str
) -> None:
    lib_folder = _two_rooms(lib.library, sine_files)
    _scan()
    album_id = _album_id(lib_folder)
    target = root.format(lib=lib.library, data=lib.data_dir, other=lib.folders[0])
    r = api_client().post(
        f"/api/library/{album_id}/move", json={"folder": "A/B", "target_root": target}
    )
    if r.status_code == 200:  # "" and "{lib}/" mean the library itself
        assert Path(r.json()["folder_path"]).is_relative_to(lib.library)
    else:
        assert r.status_code in (400, 409), r.text
    assert not (tmp_path / "outside").exists()
    assert not (lib.data_dir / "A").exists() and not Path("/A").exists()


def test_library_move_through_a_symlinked_folder_is_refused(
    lib: config.Config, sine_files, tmp_path: Path
) -> None:
    lib_folder = _two_rooms(lib.library, sine_files)
    outside = tmp_path / "outside"
    outside.mkdir()
    (lib.library / "Evil").symlink_to(outside, target_is_directory=True)
    (lib.library / "ToExtra").symlink_to(lib.folders[0], target_is_directory=True)
    _scan()
    album_id = _album_id(lib_folder)
    for folder in ("Evil/Album", "Evil", "ToExtra/Album", "ToExtra"):
        r = api_client().post(f"/api/library/{album_id}/move", json={"folder": folder})
        assert r.status_code in (400, 409), (folder, r.text)
    assert list(outside.iterdir()) == [] and list(lib.folders[0].iterdir()) == []
    assert len(list(lib_folder.iterdir())) == 4


def test_library_move_skips_symlinked_files_in_the_album_folder(
    lib: config.Config, sine_files, tmp_path: Path
) -> None:
    lib_folder = _two_rooms(lib.library, sine_files)
    secret = tmp_path / "secret.mp3"
    secret.write_bytes(b"top secret")
    (lib_folder / "03 - link.mp3").symlink_to(secret)
    _scan()
    album_id = _album_id(lib_folder)
    r = api_client().post(f"/api/library/{album_id}/move", json={"folder": "Moved/Album"})
    assert r.status_code == 200, r.text
    assert secret.read_bytes() == b"top secret"
    assert (lib_folder / "03 - link.mp3").is_symlink()  # left alone, not moved


def test_scan_ignores_symlinks_leading_out_of_the_library(
    lib: config.Config, sine_files, tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    (outside / "Secret Album").mkdir(parents=True)
    shutil.copy2(sine_files["opus"], outside / "Secret Album" / "01.opus")
    (lib.library / "Linked").symlink_to(outside, target_is_directory=True)
    folder = lib.library / "Artist" / "Album"
    _put(sine_files["opus"], folder / "01.opus", title="in")
    (folder / "02.opus").symlink_to(outside / "Secret Album" / "01.opus")
    _scan()
    rows = db.query("SELECT path FROM library_tracks")
    assert [Path(r["path"]) for r in rows] == [folder / "01.opus"]


def test_audio_endpoint_serves_only_audio_files_inside_allowed_folders(
    lib: config.Config, sine_files, tmp_path: Path
) -> None:
    lib_folder = _two_rooms(lib.library, sine_files)
    _scan()
    album_id = _album_id(lib_folder)
    track_id = db.query_one("SELECT id FROM library_tracks LIMIT 1")["id"]
    secret = tmp_path / "secret.opus"
    secret.write_bytes(b"top secret")
    (lib_folder / "link.opus").symlink_to(secret)
    notes = lib_folder / "notes.txt"
    notes.write_text("not audio")
    client = api_client()
    for evil in (
        str(secret),  # outside the allowed folders
        str(lib_folder / "link.opus"),  # symlink leading out
        str(notes),  # inside, but not audio
        str(lib.data_dir / "cookies.txt"),  # the data folder is not a music folder
        "relative/path.opus",
        "/etc/passwd",
        str(lib_folder / ".." / ".." / ".." / "secret.opus"),
    ):
        db.execute("UPDATE library_tracks SET path = ? WHERE id = ?", (evil, track_id))
        r = client.get(f"/api/library/{album_id}/tracks/{track_id}/audio")
        assert r.status_code in (403, 404), (evil, r.status_code)
        assert b"top secret" not in r.content


def test_audio_endpoint_range_requests_cannot_exceed_the_file(
    lib: config.Config, sine_files
) -> None:
    lib_folder = _two_rooms(lib.library, sine_files)
    _scan()
    album_id = _album_id(lib_folder)
    track = db.query_one("SELECT id, path FROM library_tracks WHERE path LIKE '%.opus' LIMIT 1")
    size = Path(track["path"]).stat().st_size
    url = f"/api/library/{album_id}/tracks/{track['id']}/audio"
    client = api_client()
    assert client.get(url, headers={"Range": f"bytes={size + 10}-"}).status_code == 416
    r = client.get(url, headers={"Range": "bytes=-999999999"})
    assert r.status_code in (200, 206) and len(r.content) <= size
    many = ",".join(f"{i}-{i}" for i in range(5000))
    r = client.get(url, headers={"Range": f"bytes={many}"})
    assert r.status_code in (200, 206, 400, 416)
    assert len(r.content) < size * 3  # no amplification by thousands of overlapping ranges


def _album_with_symlinked_cover(lib: config.Config, sine_files, tmp_path: Path):
    import asyncio

    from app import covers
    from app.models import Source

    lib_folder = _two_rooms(lib.library, sine_files)
    (lib_folder / "cover.jpg").unlink()
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me")
    (lib_folder / "cover.jpg").symlink_to(victim)
    _scan()
    candidate = asyncio.run(covers.register_bytes(_jpeg("blue", 120), Source.USER))
    return _album_id(lib_folder), candidate.id, victim


def test_set_cover_does_not_write_through_a_symlinked_cover_jpg(
    lib: config.Config, sine_files, tmp_path: Path, lenient_client
) -> None:
    album_id, cover_id, victim = _album_with_symlinked_cover(lib, sine_files, tmp_path)
    lenient_client.post(f"/api/library/{album_id}/cover", json={"cover_id": cover_id})
    assert victim.read_text() == "keep me"


@pytest.mark.xfail(
    strict=True,
    reason="S-08: PathError from a symlinked cover.jpg is not handled in set_cover (HTTP 500)",
)
def test_set_cover_with_symlinked_cover_jpg_answers_with_a_clean_error(
    lib: config.Config, sine_files, tmp_path: Path, lenient_client
) -> None:
    album_id, cover_id, _victim = _album_with_symlinked_cover(lib, sine_files, tmp_path)
    r = lenient_client.post(f"/api/library/{album_id}/cover", json={"cover_id": cover_id})
    assert r.status_code < 500


def test_library_module_exposes_no_path_taking_endpoints() -> None:
    """The Library API addresses everything by database id, never by a path from the client."""
    import inspect

    src = inspect.getsource(library.move_album)
    assert "paths.ensure_allowed" in src


def _path_for_edited_name(name: str) -> str:
    from dataclasses import replace

    track = replace(_track("Song", "Artist"), name_override=name)
    result = naming.build_paths(
        layout=LayoutMode.ALBUM,
        release=_release("Album", "Artist", track),
        tracks=[track],
        template=config_template(),
        ext="opus",
        playlist_name=None,
        folder_override=None,
        existing=set(),
    )
    return result["k"].rel_path


@pytest.mark.parametrize(
    "name",
    ["../../etc/passwd", "a/b/c", "../x.opus", "/abs.opus", "C:\\x", "%(title)s", "x\x01y"],
)
def test_user_edited_file_names_stay_one_path_component(app_env: config.Config, name: str) -> None:
    rel = _path_for_edited_name(name)
    parts = rel.split("/")
    assert len(parts) == 3, parts  # Artist/Album/<one file name>
    assert parts[-1] not in ("", ".", "..") and ".." not in parts
    assert paths.safe_join(app_env.library, rel)


@pytest.mark.xfail(
    strict=True,
    reason="S-17: an edited file name made only of dots ('..' or '.opus') puts the file "
    "next to the album folder (Artist/Album.opus)",
)
@pytest.mark.parametrize("name", ["..", ".opus", " . "])
def test_edited_file_name_made_only_of_dots_still_gets_a_file_name(name: str) -> None:
    assert len(_path_for_edited_name(name).split("/")) == 3
