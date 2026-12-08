"""Allowed folders, safe paths, moving files, temporary job folders (T01).

Every operation on user files goes through this module (CLAUDE.md rule 3).
Allowed roots: config.allowed_roots plus the app data folder.
"""

from __future__ import annotations

from pathlib import Path


class PathError(Exception):
    """Path outside the allowed folders or otherwise unsafe. `message_pl` is for the UI."""

    def __init__(self, message_pl: str, detail: str | None = None) -> None:
        super().__init__(message_pl)
        self.message_pl = message_pl
        self.detail = detail


TMP_DIR_NAME = ".dlad-tmp"
SLOW_FILESYSTEMS = frozenset({"vfat", "exfat", "ntfs", "ntfs3", "fuseblk"})


def allowed_roots() -> list[Path]:
    """Resolved allowed music folders (from config) — without the data folder."""
    raise NotImplementedError


def ensure_allowed(path: str | Path, *, allow_data_dir: bool = True) -> Path:
    """Resolve `path` and verify it lies inside an allowed root (or the data dir).

    Symlinks leading outside are rejected. Returns the resolved path; raises PathError.
    """
    raise NotImplementedError


def safe_join(root: str | Path, rel: str) -> Path:
    """Join a relative path under `root` (an allowed root); rejects absolute paths and `..`."""
    raise NotImplementedError


def atomic_move(src: str | Path, dst: str | Path, *, overwrite: bool = False) -> Path:
    """Move a file: rename on the same filesystem, else copy to a temp name + rename + unlink.

    Creates parent folders. Both paths are checked with ensure_allowed.
    """
    raise NotImplementedError


def safe_copy(src: str | Path, dst: str | Path, *, overwrite: bool = False) -> Path:
    """Copy a file (temp name + rename) after checking both paths."""
    raise NotImplementedError


def safe_unlink(path: str | Path) -> bool:
    """Delete a file inside allowed folders. Returns False when it did not exist."""
    raise NotImplementedError


def safe_rmtree(path: str | Path) -> None:
    """Remove a folder tree; only temp folders (.dlad-tmp/* or data_dir/tmp/*) are allowed."""
    raise NotImplementedError


def is_removable_or_slow(path: str | Path) -> bool:
    """True for removable media, /run/media, /media, or vfat/exfat/ntfs/fuseblk filesystems."""
    raise NotImplementedError


def tmp_dir_for(target_root: str | Path, job_id: str) -> Path:
    """Temporary folder for a job (created): <root>/.dlad-tmp/<job_id>/ or data_dir/tmp/<job_id>/."""
    raise NotImplementedError


def free_space(path: str | Path) -> int:
    """Free bytes on the filesystem holding `path` (nearest existing parent)."""
    raise NotImplementedError


def cleanup_orphan_tmp(max_age_days: int = 7, *, active_job_ids: set[str] | None = None) -> int:
    """Remove temp job folders older than `max_age_days`. Returns number removed."""
    raise NotImplementedError
