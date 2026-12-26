"""The library folder for playlists, named in the interface language (docs/decyzje.md 2026-12-26).

A library has one such folder. The one already on disk is used whatever the language is, so
with the "auto" language a second browser never starts a second folder. Choosing a language in
Settings renames it, together with the paths stored in the database.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

from app import db, i18n, paths
from app.i18n import tr
from app.models import PLAYLISTS_FOLDERS

log = logging.getLogger(__name__)

# Held while a job moves playlist files and records them, and during a rename.
LOCK = asyncio.Lock()

_PATH_COLUMNS = (
    ("library_albums", "folder_path"),
    ("library_albums", "cover_path"),
    ("library_tracks", "path"),
    ("library_covers", "source_path"),
    ("archive", "path"),
    ("job_tracks", "final_path"),
)


def _wanted() -> str:
    return PLAYLISTS_FOLDERS[i18n.current()]


def folder(root: str | Path) -> str:
    """Name of the playlists folder in `root`: the existing one, else in the current language."""
    wanted = _wanted()
    for name in (wanted, *PLAYLISTS_FOLDERS.values()):
        if (Path(root) / name).is_dir():
            return name
    return wanted


def current_path(root: str | Path, rel: str) -> str:
    """`rel` planned earlier, with the name the playlists folder has now."""
    first, slash, rest = rel.partition("/")
    return folder(root) + slash + rest if first in PLAYLISTS_FOLDERS.values() else rel


async def rename_to_language() -> list[str]:
    """Rename the folder in every library root; returns messages about folders left as they are."""
    async with LOCK:
        return await asyncio.to_thread(_rename_all)


def _rename_all() -> list[str]:
    wanted = _wanted()
    notices: list[str] = []
    for root in paths.allowed_roots():
        for name in PLAYLISTS_FOLDERS.values():
            src, dst = root / name, root / wanted
            if name == wanted or not src.is_dir():
                continue
            if dst.exists() and (not dst.is_dir() or any(dst.iterdir())):
                notices.append(
                    tr(
                        "W {root} jest już „{new}”, więc folder „{old}” zostaje bez zmian. "
                        "Nowe playlisty trafią do „{new}”.",
                        root=root,
                        old=name,
                        new=wanted,
                    )
                )
                continue
            try:
                paths.rename_dir(src, dst)
            except (OSError, paths.PathError) as exc:
                log.warning("Cannot rename %s: %s", src, exc)
                notices.append(
                    tr(
                        "Nie udało się zmienić nazwy folderu {path}: {exc}. "
                        "Playlisty dalej będą do niego trafiać.",
                        path=src,
                        exc=exc,
                    )
                )
                continue
            try:
                _update_database(root, name, wanted)
            except BaseException:
                paths.rename_dir(dst, src)
                raise
    return notices


def _update_database(root: Path, old_name: str, new_name: str) -> None:
    old, new = f"{root / old_name}/", f"{root / new_name}/"
    with db.tx() as conn:
        # Nothing was in the new folder, so rows pointing there are left-overs.
        for table, column in (("library_tracks", "path"), ("library_albums", "folder_path")):
            conn.execute(
                f"DELETE FROM {table} WHERE substr({column}, 1, ?) = ?",
                (len(new), new),
            )
        for table, column in _PATH_COLUMNS:
            conn.execute(
                f"UPDATE {table} SET {column} = ? || substr({column}, ?) "
                f"WHERE substr({column}, 1, ?) = ?",
                (new, len(old) + 1, len(old), old),
            )
        _update_job_folders(conn, root, old_name, new_name)


def _update_job_folders(conn: Any, root: Path, old_name: str, new_name: str) -> None:
    """Folders shown in the queue are relative to the target root of the job."""
    prefix = f"{old_name}/"
    rows = conn.execute(
        "SELECT m.job_id, m.folder, j.spec FROM job_meta m JOIN jobs j ON j.id = m.job_id "
        "WHERE substr(m.folder, 1, ?) = ?",
        (len(prefix), prefix),
    ).fetchall()
    for row in rows:
        target = (db.loads(row["spec"]) or {}).get("target_root")
        if target and Path(target).expanduser().resolve() == root:
            conn.execute(
                "UPDATE job_meta SET folder = ? WHERE job_id = ?",
                (f"{new_name}/{row['folder'][len(prefix) :]}", row["job_id"]),
            )
