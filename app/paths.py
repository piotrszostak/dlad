"""Allowed folders, safe paths, moving files, temporary job folders (T01).

Every operation on user files goes through this module (CLAUDE.md rule 3).
Allowed roots: config.allowed_roots plus the app data folder.
"""

from __future__ import annotations

import errno
import logging
import os
import re
import shutil
import time
import uuid
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app import config
from app.i18n import tr

log = logging.getLogger(__name__)


class PathError(Exception):
    """Path outside the allowed folders or otherwise unsafe. `message_pl` is for the UI."""

    def __init__(self, message_pl: str, detail: str | None = None) -> None:
        super().__init__(message_pl)
        self.message_pl = message_pl
        self.detail = detail


TMP_DIR_NAME = ".dlad-tmp"
SLOW_FILESYSTEMS = frozenset({"vfat", "exfat", "ntfs", "ntfs3", "fuseblk"})
REMOVABLE_MOUNT_PREFIXES = (Path("/run/media"), Path("/media"))

# Sources of mount and device information; tests replace them with fakes.
MOUNTINFO_PATH = Path("/proc/self/mountinfo")
SYS_DEV_BLOCK = Path("/sys/dev/block")

_JOB_ID_RE = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,127}")
_PART_SUFFIX = ".dlad-part"


# --------------------------------------------------------------------------- roots


def allowed_roots() -> list[Path]:
    """Resolved allowed music folders (from config) — without the data folder."""
    roots: list[Path] = []
    for root in config.get_config().allowed_roots:
        resolved = Path(root).expanduser().resolve()
        if resolved not in roots:
            roots.append(resolved)
    return roots


def in_roots_sql(column: str) -> tuple[str, tuple[Any, ...]]:
    """SQL condition with its parameters: the path in `column` lies in an allowed music folder.

    Rows of a folder that is no longer used stay in the database, but nothing shows them.
    """
    parts: list[str] = []
    params: list[Any] = []
    for root in allowed_roots():
        prefix = f"{str(root).rstrip('/')}/"
        parts.append(f"{column} = ? OR substr({column}, 1, ?) = ?")
        params += [str(root), len(prefix), prefix]
    return f"({' OR '.join(parts)})", tuple(params)


def _data_dir() -> Path:
    return config.get_config().data_dir.resolve()


def _data_tmp_dir() -> Path:
    return config.get_config().tmp_dir.resolve()


def _check_raw(path: str | Path) -> Path:
    raw = str(path)
    if not raw or "\x00" in raw:
        raise PathError(tr("Nieprawidłowa ścieżka."), detail=repr(raw))
    p = Path(raw)
    if not p.is_absolute():
        raise PathError(tr("Ścieżka musi być bezwzględna."), detail=raw)
    return p


def _within(path: Path, roots: list[Path]) -> bool:
    return any(path == r or path.is_relative_to(r) for r in roots)


def ensure_allowed(path: str | Path, *, allow_data_dir: bool = True) -> Path:
    """Resolve `path` and verify it lies inside an allowed root (or the data dir).

    Symlinks leading outside are rejected. Returns the resolved path; raises PathError.
    """
    p = _check_raw(path)
    try:
        # strict=True first: non-strict resolve silently accepts symlink loops on 3.13+.
        try:
            resolved = p.resolve(strict=True)
        except FileNotFoundError:
            resolved = p.resolve()
    except (OSError, RuntimeError) as exc:  # symlink loop, permission problems
        raise PathError(tr("Nie można sprawdzić ścieżki."), detail=f"{p}: {exc}") from exc
    roots = allowed_roots()
    if allow_data_dir:
        roots.append(_data_dir())
    if not _within(resolved, roots):
        raise PathError(tr("Ścieżka leży poza dozwolonymi folderami."), detail=str(p))
    return resolved


def safe_join(root: str | Path, rel: str) -> Path:
    """Join a relative path under `root` (an allowed root); rejects absolute paths and `..`."""
    base = ensure_allowed(root)
    if not isinstance(rel, str) or not rel or "\x00" in rel:
        raise PathError(tr("Nieprawidłowa ścieżka względna."), detail=repr(rel))
    parts = re.split(r"[\\/]", rel)
    # Path never expands "~", so "~A" (an artist name) is fine; only a bare "~" component
    # reads like a home directory and is refused.
    if rel.startswith(("/", "\\")) or parts[0] == "~" or re.match(r"^[A-Za-z]:", rel):
        raise PathError(tr("Ścieżka względna nie może być bezwzględna."), detail=rel)
    if any(part == ".." for part in parts):
        raise PathError(tr("Ścieżka nie może zawierać „..”."), detail=rel)
    joined = ensure_allowed(base / rel)
    # Even a symlink to another allowed folder must not lead out of `root`.
    if joined == base or not joined.is_relative_to(base):
        raise PathError(tr("Ścieżka wychodzi poza wskazany folder."), detail=rel)
    return joined


def spelled_on_disk(path: str | Path) -> Path:
    """`path` with the parts that already exist spelled as on the disk.

    exFAT, FAT and the like ignore letter case: "BACH" opens the folder "Bach", but listing it
    gives "Bach". Paths are compared as text here, so without this one folder becomes two albums
    and a rename from "airbag" to "Airbag" runs into its own file.
    """
    wanted = ensure_allowed(path)
    current = _root_of(wanted)
    if current is None:
        return wanted
    parts = wanted.relative_to(current).parts
    for i, part in enumerate(parts):
        if not os.path.lexists(current / part):
            return current.joinpath(*parts[i:])
        names = os.listdir(current)
        if part not in names:
            part = next((n for n in names if n.casefold() == part.casefold()), part)
        current /= part
    return current


# --------------------------------------------------------------------------- files


def _ensure_parent(dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    # mkdir may have followed a symlink created meanwhile; check again.
    ensure_allowed(dst.parent)


def _copy_into_place(src: Path, dst: Path, *, overwrite: bool) -> None:
    """Copy `src` next to `dst` under a temporary name, fsync, then rename onto `dst`."""
    tmp = dst.parent / f".dlad-{uuid.uuid4().hex}{_PART_SUFFIX}"
    try:
        with src.open("rb") as fin, tmp.open("xb") as fout:
            shutil.copyfileobj(fin, fout, 1024 * 1024)
            fout.flush()
            os.fsync(fout.fileno())
        with suppress(OSError):  # FAT/exFAT cannot keep permissions
            shutil.copystat(src, tmp)
        if not overwrite and dst.exists():
            raise PathError(tr("Plik docelowy już istnieje."), detail=str(dst))
        os.replace(tmp, dst)
    except BaseException:
        with suppress(OSError):
            tmp.unlink()
        raise


def _prepare_transfer(src: str | Path, dst: str | Path, *, overwrite: bool) -> tuple[Path, Path]:
    s = ensure_allowed(src)
    d = ensure_allowed(dst)
    if not s.is_file():
        raise PathError(tr("Plik źródłowy nie istnieje."), detail=str(s))
    if s == d:
        raise PathError(tr("Plik źródłowy i docelowy to ten sam plik."), detail=str(s))
    if d.is_dir():
        raise PathError(tr("W miejscu pliku docelowego jest folder."), detail=str(d))
    if d.exists() and not overwrite:
        raise PathError(tr("Plik docelowy już istnieje."), detail=str(d))
    _ensure_parent(d)
    return s, d


def atomic_move(src: str | Path, dst: str | Path, *, overwrite: bool = False) -> Path:
    """Move a file: rename on the same filesystem, else copy to a temp name + rename + unlink.

    Creates parent folders. Both paths are checked with ensure_allowed.
    """
    s, d = _prepare_transfer(src, dst, overwrite=overwrite)
    try:
        os.rename(s, d)
        return d
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
    _copy_into_place(s, d, overwrite=overwrite)
    s.unlink()
    return d


def safe_copy(src: str | Path, dst: str | Path, *, overwrite: bool = False) -> Path:
    """Copy a file (temp name + rename) after checking both paths."""
    s, d = _prepare_transfer(src, dst, overwrite=overwrite)
    _copy_into_place(s, d, overwrite=overwrite)
    return d


def create_temp_file(folder: str | Path, prefix: str, suffix: str = "") -> tuple[int, Path]:
    """New empty file in an allowed folder, opened for writing: (fd, path).

    Unlike tempfile.mkstemp (always 0o600) the mode is 0o666 minus the umask, like the
    audio files yt-dlp writes, so a file moved into the library stays readable for others.
    """
    d = ensure_allowed(folder)
    while True:
        p = d / f"{prefix}{uuid.uuid4().hex}{suffix}"
        try:
            return os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o666), p
        except FileExistsError:
            continue


def safe_unlink(path: str | Path) -> bool:
    """Delete a file inside allowed folders. Returns False when it did not exist."""
    p = _check_raw(path)
    if p.name in ("", ".", ".."):
        raise PathError(tr("Nieprawidłowa ścieżka pliku."), detail=str(p))
    # Check the folder, not the target: a symlink is removed itself, never what it points to.
    target = ensure_allowed(p.parent) / p.name
    if target.is_dir() and not target.is_symlink():
        raise PathError(tr("To jest folder, a nie plik."), detail=str(target))
    try:
        target.unlink()
    except FileNotFoundError:
        return False
    return True


def rename_dir(src: str | Path, dst: str | Path) -> None:
    """Rename a folder within its parent; `dst` must not exist or be an empty folder.

    A change of letter case alone also works where the disk ignores it (exFAT, FAT)."""
    s, d = _check_raw(src), _check_raw(dst)
    if s.is_symlink() or d.is_symlink():
        raise PathError(tr("Folder nie może być dowiązaniem."), detail=str(s))
    s, d = ensure_allowed(s), ensure_allowed(d)
    if s.parent != d.parent or any(r == s or r.is_relative_to(s) for r in allowed_roots()):
        raise PathError(tr("Nie można zmienić nazwy tego folderu."), detail=str(s))
    if s == d or not d.exists() or not os.path.samefile(s, d):
        os.rename(s, d)
        return
    # Linux does nothing when both names are the same folder, hence the step in between.
    tmp = s.with_name(f".dlad-{uuid.uuid4().hex}")
    os.rename(s, tmp)
    try:
        os.rename(tmp, d)
    except BaseException:
        os.rename(tmp, s)
        raise


def _is_job_tmp_dir(resolved: Path) -> bool:
    parent = resolved.parent
    if parent == _data_tmp_dir():
        return True
    return parent.name == TMP_DIR_NAME and parent.parent in allowed_roots()


def safe_rmtree(path: str | Path) -> None:
    """Remove a folder tree; only temp folders (.dlad-tmp/* or data_dir/tmp/*) are allowed."""
    p = _check_raw(path)
    if p.is_symlink():
        raise PathError(tr("Folder tymczasowy nie może być dowiązaniem."), detail=str(p))
    resolved = ensure_allowed(p)
    if not _is_job_tmp_dir(resolved):
        raise PathError(tr("Można usuwać tylko foldery tymczasowe zadań."), detail=str(resolved))
    if not resolved.exists():
        return
    if not resolved.is_dir():
        raise PathError(tr("To nie jest folder."), detail=str(resolved))
    shutil.rmtree(resolved)


# --------------------------------------------------------------------------- mounts


@dataclass(frozen=True)
class _Mount:
    device: str  # "major:minor"
    mount_point: Path
    fstype: str


def _unescape(field: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), field)


def _read_mountinfo() -> list[_Mount]:
    try:
        text = MOUNTINFO_PATH.read_text(encoding="utf-8", errors="surrogateescape")
    except OSError:
        return []
    mounts: list[_Mount] = []
    for line in text.splitlines():
        fields = line.split()
        if "-" not in fields:
            continue
        sep = fields.index("-")
        if sep < 5 or len(fields) < sep + 2:
            continue
        mounts.append(
            _Mount(
                device=fields[2],
                mount_point=Path(_unescape(fields[4])),
                fstype=fields[sep + 1],
            )
        )
    return mounts


def _mount_for(path: Path, mounts: list[_Mount]) -> _Mount | None:
    best: _Mount | None = None
    for m in mounts:
        if path == m.mount_point or path.is_relative_to(m.mount_point):
            # Later entries win on ties: they are mounted on top.
            if best is None or len(m.mount_point.parts) >= len(best.mount_point.parts):
                best = m
    return best


def _device_removable(device: str) -> bool:
    """`removable` flag from sysfs; for a partition the flag lives on the parent disk."""
    if not re.fullmatch(r"\d+:\d+", device):
        return False
    node = SYS_DEV_BLOCK / device
    try:
        real = node.resolve(strict=True)
    except OSError:
        return False
    for candidate in (real, real.parent):
        flag = candidate / "removable"
        try:
            return flag.read_text(encoding="ascii").strip() == "1"
        except OSError:
            continue
    return False


def is_removable_or_slow(path: str | Path) -> bool:
    """True for removable media, /run/media, /media, or vfat/exfat/ntfs/fuseblk filesystems."""
    p = _check_raw(path).resolve()
    if any(p == pre or p.is_relative_to(pre) for pre in REMOVABLE_MOUNT_PREFIXES):
        return True
    mount = _mount_for(p, _read_mountinfo())
    if mount is None:
        return False
    if any(
        mount.mount_point == pre or mount.mount_point.is_relative_to(pre)
        for pre in REMOVABLE_MOUNT_PREFIXES
    ):
        return True
    if mount.fstype in SLOW_FILESYSTEMS:
        return True
    return _device_removable(mount.device)


# --------------------------------------------------------------------------- temp folders


def _root_of(resolved: Path) -> Path | None:
    """The allowed root holding `resolved` (deepest match), or None for the data dir."""
    best: Path | None = None
    for root in allowed_roots():
        if resolved == root or resolved.is_relative_to(root):
            if best is None or len(root.parts) > len(best.parts):
                best = root
    return best


def tmp_dir_for(target_root: str | Path, job_id: str) -> Path:
    """Temporary folder for a job (created): <root>/.dlad-tmp/<job_id>/ or data_dir/tmp/<job_id>/."""
    if not isinstance(job_id, str) or not _JOB_ID_RE.fullmatch(job_id):
        raise PathError(tr("Nieprawidłowy identyfikator zadania."), detail=repr(job_id))
    target = ensure_allowed(target_root)
    root = _root_of(target)
    if root is not None and not is_removable_or_slow(root):
        tmp = root / TMP_DIR_NAME / job_id
        try:
            tmp.mkdir(parents=True, exist_ok=True)
            return ensure_allowed(tmp)
        except OSError as exc:  # read-only or full target: fall back to the data folder
            log.warning("cannot create temp folder in %s: %s", root, exc)
    tmp = _data_tmp_dir() / job_id
    tmp.mkdir(parents=True, exist_ok=True)
    return ensure_allowed(tmp)


def free_space(path: str | Path) -> int:
    """Free bytes on the filesystem holding `path` (nearest existing parent)."""
    p = _check_raw(path).resolve()
    while not p.exists() and p != p.parent:
        p = p.parent
    st = os.statvfs(p)
    return st.f_bavail * st.f_frsize


def _tmp_parents() -> Iterator[Path]:
    for root in allowed_roots():
        yield root / TMP_DIR_NAME
    yield _data_tmp_dir()


def _newest_mtime(folder: Path) -> float:
    newest = folder.lstat().st_mtime
    for dirpath, dirnames, filenames in os.walk(folder, followlinks=False):
        for name in (*dirnames, *filenames):
            with suppress(OSError):
                newest = max(newest, os.lstat(os.path.join(dirpath, name)).st_mtime)
    return newest


def cleanup_orphan_tmp(max_age_days: int = 7, *, active_job_ids: set[str] | None = None) -> int:
    """Remove temp job folders older than `max_age_days`. Returns number removed."""
    active = active_job_ids or set()
    cutoff = time.time() - max_age_days * 86400
    removed = 0
    for parent in _tmp_parents():
        if parent.is_symlink() or not parent.is_dir():
            continue
        for entry in parent.iterdir():
            if entry.name in active or entry.is_symlink() or not entry.is_dir():
                continue
            try:
                if _newest_mtime(entry) >= cutoff:
                    continue
                safe_rmtree(entry)
                removed += 1
            except (OSError, PathError) as exc:
                log.warning("cannot remove temp folder %s: %s", entry, exc)
        if parent.name == TMP_DIR_NAME:
            with suppress(OSError):
                parent.rmdir()  # only when empty; keeps the library clean
    return removed
