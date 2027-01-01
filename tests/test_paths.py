"""Tests for app/paths.py: allowed folders, safe joins, moves, temp folders."""

from __future__ import annotations

import errno
import os
import stat
import time
from pathlib import Path

import pytest

from app import config, paths
from app.paths import PathError


@pytest.fixture
def lib(app_env: config.Config) -> Path:
    return app_env.library.resolve()


@pytest.fixture
def extra(app_env: config.Config) -> Path:
    return app_env.folders[0].resolve()


@pytest.fixture
def fake_mounts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Write a fake mountinfo and sysfs tree; returns a function adding mounts."""
    mountinfo = tmp_path / "mountinfo"
    sysfs = tmp_path / "sys"
    (sysfs / "dev" / "block").mkdir(parents=True)
    lines = ["22 1 0:21 / / rw,relatime shared:1 - btrfs /dev/nvme0n1p2 rw"]
    mountinfo.write_text("\n".join(lines) + "\n")
    monkeypatch.setattr(paths, "MOUNTINFO_PATH", mountinfo)
    monkeypatch.setattr(paths, "SYS_DEV_BLOCK", sysfs / "dev" / "block")

    def add(mount_point: Path, fstype: str, device: str = "0:50", removable: str | None = None):
        escaped = str(mount_point).replace(" ", "\\040")
        lines.append(f"40 22 {device} / {escaped} rw,relatime - {fstype} /dev/x rw")
        mountinfo.write_text("\n".join(lines) + "\n")
        if removable is not None:
            # /sys/dev/block/8:17 -> ../../block/sdb/sdb1, removable flag on the disk.
            disk = sysfs / "block" / "sdb"
            part = disk / "sdb1"
            part.mkdir(parents=True, exist_ok=True)
            (disk / "removable").write_text(removable + "\n")
            (sysfs / "dev" / "block" / device).symlink_to(part)

    return add


# --------------------------------------------------------------------------- ensure_allowed


def test_allowed_roots_from_config(lib: Path, extra: Path) -> None:
    assert paths.allowed_roots() == [lib, extra]


def test_ensure_allowed_accepts_paths_in_roots_and_data_dir(
    lib: Path, extra: Path, app_env: config.Config
) -> None:
    assert paths.ensure_allowed(lib / "A" / "b.opus") == lib / "A" / "b.opus"
    assert paths.ensure_allowed(str(extra / "x")) == extra / "x"
    data_file = app_env.data_dir / "tmp" / "j"
    assert paths.ensure_allowed(data_file) == data_file.resolve()
    with pytest.raises(PathError):
        paths.ensure_allowed(data_file, allow_data_dir=False)


@pytest.mark.parametrize(
    "rel",
    ["../x", "A/../../x", "A/B/../../../etc/passwd", "..", "A/.."],
)
def test_ensure_allowed_dotdot_cannot_escape(lib: Path, rel: str) -> None:
    candidate = Path(f"{lib}/{rel}")
    resolved = Path(os.path.normpath(candidate))
    if resolved == lib or resolved.is_relative_to(lib):
        assert paths.ensure_allowed(candidate) == resolved
    else:
        with pytest.raises(PathError):
            paths.ensure_allowed(candidate)


@pytest.mark.parametrize("bad", ["", "relative/path", "/etc/passwd", "/", "/tmp", "a\x00b"])
def test_ensure_allowed_rejects_outside_and_invalid(bad: str) -> None:
    with pytest.raises(PathError) as exc:
        paths.ensure_allowed(bad)
    assert exc.value.message_pl


def test_ensure_allowed_rejects_prefix_sibling(lib: Path) -> None:
    sibling = lib.parent / (lib.name + "-evil")
    sibling.mkdir()
    with pytest.raises(PathError):
        paths.ensure_allowed(sibling / "f")


def test_ensure_allowed_symlink_to_etc_rejected(lib: Path) -> None:
    (lib / "etc").symlink_to("/etc")
    (lib / "passwd").symlink_to("/etc/passwd")
    for p in (lib / "etc", lib / "etc" / "passwd", lib / "passwd"):
        with pytest.raises(PathError):
            paths.ensure_allowed(p)


def test_ensure_allowed_symlink_to_other_allowed_folder(lib: Path, extra: Path) -> None:
    (lib / "to-extra").symlink_to(extra)
    assert paths.ensure_allowed(lib / "to-extra" / "f.opus") == extra / "f.opus"


def test_ensure_allowed_symlink_loop(lib: Path) -> None:
    (lib / "a").symlink_to(lib / "b")
    (lib / "b").symlink_to(lib / "a")
    with pytest.raises(PathError):
        paths.ensure_allowed(lib / "a" / "x")


# --------------------------------------------------------------------------- safe_join


def test_safe_join_ok(lib: Path) -> None:
    assert paths.safe_join(lib, "Artist/Album/01 - T.opus") == lib / "Artist/Album/01 - T.opus"
    assert paths.safe_join(str(lib), "a/./b") == lib / "a" / "b"


@pytest.mark.parametrize(
    "rel",
    [
        "..",
        "../x",
        "a/..",
        "a/../b",
        "a/b/..",
        "a/b/../../..",
        "a\\..\\b",
        "..\\x",
        "/etc/passwd",
        "\\etc",
        "~/x",
        "C:\\x",
        "C:x",
        "",
        ".",
        "a\x00b",
    ],
)
def test_safe_join_rejects(lib: Path, rel: str) -> None:
    with pytest.raises(PathError):
        paths.safe_join(lib, rel)


def test_safe_join_rejects_root_outside() -> None:
    with pytest.raises(PathError):
        paths.safe_join("/etc", "passwd")


def test_safe_join_symlinks(lib: Path, extra: Path) -> None:
    (lib / "etc").symlink_to("/etc")
    with pytest.raises(PathError):
        paths.safe_join(lib, "etc/passwd")
    # Even another allowed folder is not "under root".
    (lib / "to-extra").symlink_to(extra)
    with pytest.raises(PathError):
        paths.safe_join(lib, "to-extra/f.opus")


# --------------------------------------------------------------------------- moves and copies


def test_atomic_move_same_fs(lib: Path, extra: Path) -> None:
    src = extra / "a.opus"
    src.write_bytes(b"audio")
    dst = paths.atomic_move(src, lib / "X" / "Y" / "a.opus")
    assert dst == lib / "X" / "Y" / "a.opus"
    assert dst.read_bytes() == b"audio"
    assert not src.exists()


def test_atomic_move_refuses_overwrite(lib: Path) -> None:
    src, dst = lib / "s", lib / "d"
    src.write_bytes(b"new")
    dst.write_bytes(b"old")
    with pytest.raises(PathError):
        paths.atomic_move(src, dst)
    assert dst.read_bytes() == b"old"
    paths.atomic_move(src, dst, overwrite=True)
    assert dst.read_bytes() == b"new"
    assert not src.exists()


def test_atomic_move_cross_filesystem(
    lib: Path, extra: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = extra / "a.m4a"
    src.write_bytes(b"x" * 3_000_000)
    seen: list[str] = []
    real_replace = os.replace

    def fake_rename(a: object, b: object) -> None:
        raise OSError(errno.EXDEV, "Invalid cross-device link")

    def spy_replace(a: os.PathLike[str], b: os.PathLike[str]) -> None:
        seen.append(Path(a).name)
        real_replace(a, b)

    monkeypatch.setattr(paths.os, "rename", fake_rename)
    monkeypatch.setattr(paths.os, "replace", spy_replace)
    dst = paths.atomic_move(src, lib / "Album" / "a.m4a")
    assert dst.read_bytes() == b"x" * 3_000_000
    assert not src.exists()
    # Copied under a temporary name in the target folder, then renamed.
    assert len(seen) == 1 and seen[0].startswith(".dlad-") and seen[0].endswith(".dlad-part")
    assert sorted(p.name for p in dst.parent.iterdir()) == ["a.m4a"]


def test_atomic_move_cross_fs_failure_cleans_up(
    lib: Path, extra: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = extra / "a.mp3"
    src.write_bytes(b"data")

    def fake_rename(a: object, b: object) -> None:
        raise OSError(errno.EXDEV, "Invalid cross-device link")

    def broken_replace(a: object, b: object) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(paths.os, "rename", fake_rename)
    monkeypatch.setattr(paths.os, "replace", broken_replace)
    (lib / "Album").mkdir()
    with pytest.raises(OSError):
        paths.atomic_move(src, lib / "Album" / "a.mp3")
    assert src.read_bytes() == b"data"
    assert list((lib / "Album").iterdir()) == []


@pytest.mark.parametrize(
    ("code", "moved"), [(None, True), (errno.EINVAL, True), (errno.EIO, False)]
)
def test_copy_stores_the_new_name_before_the_source_goes(
    lib: Path, extra: Path, monkeypatch: pytest.MonkeyPatch, code: int | None, moved: bool
) -> None:
    src, dst = extra / "a.mp3", lib / "a.mp3"
    src.write_bytes(b"data")
    fsync, synced = os.fsync, []

    def spy(fd: int) -> None:
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            synced.append((dst.exists(), src.exists()))
            if code is not None:
                raise OSError(code, os.strerror(code))
        fsync(fd)

    def other_disk(a: object, b: object) -> None:
        raise OSError(errno.EXDEV, "Invalid cross-device link")

    monkeypatch.setattr(paths.os, "fsync", spy)
    monkeypatch.setattr(paths.os, "rename", other_disk)
    if moved:
        paths.atomic_move(src, dst)
    else:
        with pytest.raises(OSError):
            paths.atomic_move(src, dst)

    assert synced == [(True, True)]
    assert (dst.exists(), src.exists()) == (moved, not moved)


def test_remove_move_leftovers_takes_only_its_own_files(lib: Path, extra: Path) -> None:
    src, folder = extra / "a.mp3", lib / "Album"
    src.write_bytes(b"data")
    folder.mkdir()
    tmp = paths.copy_for_move(src, folder / "a.mp3")
    assert tmp.parent == folder and tmp.read_bytes() == b"data" and src.exists()
    others = [".dlad-move-notes.txt", ".dlad-1.dlad-part", ".hidden.mp3", "b.mp3"]
    for name in others:
        (folder / name).write_bytes(b"x")

    paths.remove_move_leftovers(folder)
    paths.remove_move_leftovers(lib / "Missing")

    assert sorted(p.name for p in folder.iterdir()) == sorted(others)
    assert not (lib / "Missing").exists()


def test_rename_file_makes_no_folder_and_overwrites_nothing(lib: Path) -> None:
    src = lib / "a.mp3"
    src.write_bytes(b"data")
    (lib / "b.mp3").write_bytes(b"other")
    with pytest.raises(PathError):
        paths.rename_file(src, lib / "b.mp3")
    with pytest.raises(FileNotFoundError):
        paths.rename_file(src, lib / "Gone" / "a.mp3")
    assert not (lib / "Gone").exists() and src.exists()


def test_same_folder_seen_under_two_paths(
    lib: Path, extra: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (lib / "A").mkdir()
    (extra / "B").mkdir()
    assert not paths.same_folder(lib / "A", extra / "B")
    (lib / "link").symlink_to(lib / "A")
    assert paths.same_folder(lib / "A", lib / "link")
    # Two mounts of one folder (a network share, mergerfs) may have nothing in common but files.
    monkeypatch.setattr(os.path, "samefile", lambda *_a: False)
    assert paths.same_folder(lib / "A", lib / "link")
    assert not paths.same_folder(lib / "A", extra / "B")
    assert list((lib / "A").iterdir()) == [] and list((extra / "B").iterdir()) == []


def test_atomic_move_other_oserror_propagates(lib: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = lib / "s"
    src.write_bytes(b"1")

    def fake_rename(a: object, b: object) -> None:
        raise OSError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(paths.os, "rename", fake_rename)
    with pytest.raises(PermissionError):
        paths.atomic_move(src, lib / "d")
    assert src.exists()


def test_atomic_move_rejects_outside(lib: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "f").write_bytes(b"1")
    (lib / "f").write_bytes(b"1")
    with pytest.raises(PathError):
        paths.atomic_move(outside / "f", lib / "g")
    with pytest.raises(PathError):
        paths.atomic_move(lib / "f", outside / "g")
    (lib / "out").symlink_to(outside)
    with pytest.raises(PathError):
        paths.atomic_move(lib / "f", lib / "out" / "g")
    assert (lib / "f").exists() and not (outside / "g").exists()


def test_atomic_move_missing_source(lib: Path) -> None:
    with pytest.raises(PathError):
        paths.atomic_move(lib / "nope", lib / "d")


def test_safe_copy(lib: Path, extra: Path) -> None:
    src = lib / "cover.jpg"
    src.write_bytes(b"jpg")
    dst = paths.safe_copy(src, extra / "A" / "cover.jpg")
    assert dst.read_bytes() == b"jpg" and src.exists()
    with pytest.raises(PathError):
        paths.safe_copy(src, dst)
    src.write_bytes(b"jpg2")
    paths.safe_copy(src, dst, overwrite=True)
    assert dst.read_bytes() == b"jpg2"
    with pytest.raises(PathError):
        paths.safe_copy(src, "/tmp/evil.jpg")


# --------------------------------------------------------------------------- unlink / rmtree


def test_safe_unlink(lib: Path) -> None:
    f = lib / "f.opus"
    f.write_bytes(b"1")
    assert paths.safe_unlink(f) is True
    assert paths.safe_unlink(f) is False
    with pytest.raises(PathError):
        paths.safe_unlink("/etc/passwd")
    with pytest.raises(PathError):
        paths.safe_unlink(lib / ".." / "x")
    (lib / "d").mkdir()
    with pytest.raises(PathError):
        paths.safe_unlink(lib / "d")


def test_safe_unlink_removes_link_not_target(lib: Path, tmp_path: Path) -> None:
    target = tmp_path / "precious"
    target.write_bytes(b"keep")
    (lib / "link").symlink_to(target)
    assert paths.safe_unlink(lib / "link") is True
    assert target.read_bytes() == b"keep"
    (tmp_path / "outdir").mkdir()
    (tmp_path / "outdir" / "f").write_bytes(b"keep")
    (lib / "outdir").symlink_to(tmp_path / "outdir")
    with pytest.raises(PathError):
        paths.safe_unlink(lib / "outdir" / "f")
    assert (tmp_path / "outdir" / "f").exists()


def test_safe_rmtree_only_job_tmp(lib: Path, app_env: config.Config) -> None:
    job = lib / paths.TMP_DIR_NAME / "job1"
    (job / "sub").mkdir(parents=True)
    (job / "sub" / "part").write_bytes(b"1")
    paths.safe_rmtree(job)
    assert not job.exists()
    paths.safe_rmtree(job)  # missing is fine

    data_job = app_env.tmp_dir / "job2"
    data_job.mkdir(parents=True)
    paths.safe_rmtree(data_job)
    assert not data_job.exists()

    album = lib / "Artist" / "Album"
    album.mkdir(parents=True)
    for bad in (
        album,
        lib,
        lib / paths.TMP_DIR_NAME,
        lib / "Artist" / paths.TMP_DIR_NAME / "job",
        app_env.data_dir,
        app_env.tmp_dir,
        Path("/etc"),
        "relative",
    ):
        with pytest.raises(PathError):
            paths.safe_rmtree(bad)
    assert album.exists()


def test_safe_rmtree_rejects_symlinked_job_dir(lib: Path, tmp_path: Path) -> None:
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "f").write_bytes(b"1")
    (lib / paths.TMP_DIR_NAME).mkdir()
    (lib / paths.TMP_DIR_NAME / "job").symlink_to(victim)
    with pytest.raises(PathError):
        paths.safe_rmtree(lib / paths.TMP_DIR_NAME / "job")
    assert (victim / "f").exists()


# --------------------------------------------------------------------------- removable / tmp


def test_is_removable_or_slow(lib: Path, tmp_path: Path, fake_mounts) -> None:
    assert paths.is_removable_or_slow(lib) is False
    assert paths.is_removable_or_slow("/run/media/me/USB/Music") is True
    assert paths.is_removable_or_slow("/media/usb") is True

    fat = tmp_path / "fat"
    fake_mounts(fat, "vfat")
    assert paths.is_removable_or_slow(fat / "Music") is True

    spaced = tmp_path / "my disk"
    fake_mounts(spaced, "fuseblk")
    assert paths.is_removable_or_slow(spaced / "x") is True

    ext4 = tmp_path / "usb-ext4"
    fake_mounts(ext4, "ext4", device="8:17", removable="1")
    assert paths.is_removable_or_slow(ext4) is True

    fixed = tmp_path / "fixed"
    fake_mounts(fixed, "ext4", device="259:3")  # no sysfs entry
    assert paths.is_removable_or_slow(fixed / "a") is False

    # A nested mount wins over its parent.
    fake_mounts(fat / "inner", "ext4", device="259:4")
    assert paths.is_removable_or_slow(fat / "inner" / "x") is False


def test_removable_flag_zero(tmp_path: Path, fake_mounts) -> None:
    disk = tmp_path / "disk"
    fake_mounts(disk, "ext4", device="8:17", removable="0")
    assert paths.is_removable_or_slow(disk) is False


def test_tmp_dir_for_regular_disk(lib: Path, fake_mounts) -> None:
    tmp = paths.tmp_dir_for(lib / "Artist" / "Album", "job-1")
    assert tmp == lib / paths.TMP_DIR_NAME / "job-1"
    assert tmp.is_dir()
    assert paths.tmp_dir_for(lib, "job-1") == tmp


def test_tmp_dir_for_slow_target(
    lib: Path, extra: Path, app_env: config.Config, fake_mounts
) -> None:
    fake_mounts(extra, "exfat")
    tmp = paths.tmp_dir_for(extra, "j2")
    assert tmp == app_env.tmp_dir.resolve() / "j2"
    assert tmp.is_dir()
    assert not (extra / paths.TMP_DIR_NAME).exists()
    # Library on a normal disk is unaffected.
    assert paths.tmp_dir_for(lib, "j3") == lib / paths.TMP_DIR_NAME / "j3"


def test_tmp_dir_for_removable_target(extra: Path, app_env: config.Config, fake_mounts) -> None:
    fake_mounts(extra, "ext4", device="8:17", removable="1")
    assert paths.tmp_dir_for(extra, "j") == app_env.tmp_dir.resolve() / "j"


@pytest.mark.parametrize("job_id", ["", "..", ".", "a/b", "../x", ".hidden", "a\x00", "x" * 200])
def test_tmp_dir_for_rejects_bad_job_id(lib: Path, job_id: str) -> None:
    with pytest.raises(PathError):
        paths.tmp_dir_for(lib, job_id)


def test_tmp_dir_for_rejects_outside() -> None:
    with pytest.raises(PathError):
        paths.tmp_dir_for("/etc", "job")


def test_free_space(lib: Path) -> None:
    assert paths.free_space(lib) > 0
    assert paths.free_space(lib / "not" / "yet" / "there") == paths.free_space(lib)


# --------------------------------------------------------------------------- cleanup


def _age(path: Path, days: float) -> None:
    t = time.time() - days * 86400
    for dirpath, dirnames, filenames in os.walk(path):
        for name in (*dirnames, *filenames):
            os.utime(os.path.join(dirpath, name), (t, t))
    os.utime(path, (t, t))


def test_cleanup_orphan_tmp(
    lib: Path, extra: Path, app_env: config.Config, tmp_path: Path, fake_mounts
) -> None:
    old = lib / paths.TMP_DIR_NAME / "old"
    (old / "x").mkdir(parents=True)
    (old / "x" / "f.part").write_bytes(b"1")
    _age(old, 10)

    fresh_inside = lib / paths.TMP_DIR_NAME / "fresh"
    fresh_inside.mkdir()
    (fresh_inside / "f.part").write_bytes(b"1")
    _age(fresh_inside, 10)
    os.utime(fresh_inside / "f.part")  # recent write inside an old folder

    active = lib / paths.TMP_DIR_NAME / "active"
    active.mkdir()
    _age(active, 30)

    data_old = app_env.tmp_dir / "dold"
    data_old.mkdir(parents=True)
    _age(data_old, 8)

    extra_old = extra / paths.TMP_DIR_NAME / "eold"
    extra_old.mkdir(parents=True)
    _age(extra_old, 8)

    outside = tmp_path / "outside"
    outside.mkdir()
    _age(outside, 30)
    (lib / paths.TMP_DIR_NAME / "link").symlink_to(outside)

    removed = paths.cleanup_orphan_tmp(active_job_ids={"active"})
    assert removed == 3
    assert not old.exists() and not data_old.exists() and not extra_old.exists()
    assert fresh_inside.exists() and active.exists() and outside.exists()
    # Empty .dlad-tmp folders are removed too.
    assert not (extra / paths.TMP_DIR_NAME).exists()
    assert (lib / paths.TMP_DIR_NAME).exists()


def test_cleanup_orphan_tmp_missing_roots(app_env: config.Config) -> None:
    assert paths.cleanup_orphan_tmp() == 0
