"""Folder list behind "Przeglądaj" (docs/decyzje.md 2026-12-28): home and mounted disks only.

browse(path) -> {"path", "name", "parent", "places": [{"name", "path"}],
                 "folders": [{"name", "path"}], "missing", "truncated"}

Only reads names. Nothing outside the places, under a hidden folder or inside the app's own
folders is shown, and every such path gets the same answer whether it exists or not.
"""

from __future__ import annotations

import logging
import os
import re
import stat
import unicodedata
from pathlib import Path

from app import config, paths
from app.i18n import tr
from app.music_folder import MAX_PATH_LEN, FolderError, _require_native

log = logging.getLogger(__name__)

DISK_ROOTS = (Path("/run/media"), Path("/media"), Path("/mnt"))
MAX_FOLDERS = 1000
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_DIGITS = re.compile(r"(\d+)")


def _outside() -> FolderError:
    return FolderError(
        "outside_places",
        tr("Tego folderu nie można tu przeglądać. Wybierz folder z katalogu domowego albo dysku."),
        403,
    )


def _unreadable() -> FolderError:
    return FolderError("unreadable", tr("Aplikacja nie ma dostępu do tego folderu."), 403)


def _offerable(path: str) -> bool:
    """False for names that the window could not send back and save unchanged."""
    if _CONTROL.search(path) or path != path.strip():
        return False
    try:
        path.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _hidden(path: Path, base: Path) -> bool:
    return any(part.startswith(".") for part in path.relative_to(base).parts)


def _own_folders() -> list[Path]:
    cfg = config.get_config()
    return [cfg.data_dir.resolve(), cfg.config_dir.resolve()]


def _readable(folder: Path) -> bool:
    return os.access(folder, os.R_OK | os.X_OK)


def _places() -> dict[Path, str]:
    """Resolved folder -> name shown: home first, then the mounted disks by name."""
    disks: dict[Path, str] = {}
    for mount in paths._read_mountinfo():
        for root in DISK_ROOTS:
            point = mount.mount_point
            if point.is_relative_to(root) and not _hidden(point, root):
                disks[point] = point.name
    found: dict[Path, str] = {}
    wanted = [(Path.home(), tr("Katalog domowy"))]
    wanted += sorted(disks.items(), key=lambda item: _sort_key(item[1]))
    for folder, name in wanted:
        try:
            resolved = folder.resolve()
            if resolved.is_dir() and _readable(resolved) and _offerable(str(resolved)):
                found.setdefault(resolved, name)
        except (OSError, RuntimeError) as exc:  # a dead mount, no permission
            log.info("Skipping the place %s: %s", folder, exc)
    return found


def _place_of(path: Path, places: dict[Path, str]) -> Path | None:
    """The deepest place holding `path`."""
    holding = [place for place in places if path.is_relative_to(place)]
    return max(holding, key=lambda place: len(place.parts), default=None)


def _allowed(path: Path, places: dict[Path, str], own: list[Path]) -> bool:
    """`path` must be resolved already."""
    place = _place_of(path, places)
    if place is None or _hidden(path, place):
        return False
    return not any(path.is_relative_to(folder) for folder in own)


def _letter(char: str) -> tuple[int, int]:
    """An accented letter goes right after its base letter, as in the Polish alphabet."""
    if char == "ł":  # has no decomposition
        return ord("l"), 1
    parts = unicodedata.normalize("NFD", char)
    # U+0307, the dot above: z, then z with acute, then z with a dot.
    return ord(parts[0]), 0 if len(parts) == 1 else 2 if "\u0307" in parts else 1


def _sort_key(name: str) -> tuple[list[tuple[int, int]], str]:
    """Case-insensitive, numbers by value, Polish letters in their places; no locale needed."""
    key: list[tuple[int, int]] = []
    for i, chunk in enumerate(_DIGITS.split(unicodedata.normalize("NFC", name).casefold())):
        if i % 2:
            key.append((ord("0"), int(chunk)))
            continue
        key.extend(_letter(char) for char in chunk)
    return key, name


def _usable(folder: Path, places: dict[Path, str], own: list[Path]) -> bool:
    """A child of an allowed folder that can be entered; links are followed and checked."""
    try:
        target = Path(os.path.realpath(folder))
        return (
            _allowed(target, places, own)
            and _offerable(str(target))
            and stat.S_ISDIR(os.stat(target).st_mode)
            and _readable(target)
        )
    except OSError:  # deleted meanwhile, link loop, no permission
        return False


def _list(folder: Path, places: dict[Path, str], own: list[Path]) -> tuple[list[dict], bool]:
    """(subfolders, truncated). Raises OSError for the folder itself."""
    names: list[str] = []
    with os.scandir(folder) as entries:
        for entry in entries:
            if entry.name.startswith(".") or not _offerable(entry.name):
                continue
            try:
                if entry.is_dir():
                    names.append(entry.name)
            except OSError:
                continue
    found: list[dict] = []
    for name in sorted(names, key=_sort_key):
        if not _usable(folder / name, places, own):
            continue
        if len(found) == MAX_FOLDERS:
            return found, True
        found.append({"name": name, "path": str(folder / name)})
    return found, False


def _target(text: str) -> Path:
    """The resolved path asked for; it need not exist."""
    if len(text) > MAX_PATH_LEN or _CONTROL.search(text):
        raise FolderError("bad_folder", tr("Podaj folder na muzykę."))
    raw = text.strip()
    if not raw:
        return Path.home().resolve()
    if raw == "~" or raw.startswith("~/"):  # "~name" would tell which accounts exist
        raw = os.path.expanduser(raw)
    if not os.path.isabs(raw):
        raise FolderError(
            "bad_folder", tr("Podaj pełną ścieżkę, na przykład /home/ja/Muzyka albo ~/Muzyka.")
        )
    try:
        return Path(os.path.realpath(raw))
    except (OSError, ValueError) as exc:
        raise FolderError("bad_folder", tr("Nie można sprawdzić ścieżki.")) from exc


def browse(text: str) -> dict:
    """Blocking filesystem work; call through asyncio.to_thread. Raises FolderError."""
    _require_native()
    folder = _target(text)
    places, own = _places(), _own_folders()
    missing = False
    while True:
        # Checked before the folder is touched, so a refused path says nothing about the disk.
        if not _allowed(folder, places, own):
            raise _outside()
        try:
            if not stat.S_ISDIR(os.stat(folder).st_mode):
                folder = folder.parent
                continue
            if not _readable(folder):
                raise _unreadable()
            folders, truncated = _list(folder, places, own)
            break
        except (FileNotFoundError, NotADirectoryError):
            missing = True
            folder = folder.parent
        except PermissionError:
            raise _unreadable() from None
        except OSError as exc:  # link loop, name too long, dead mount
            log.info("Cannot list %s: %s", folder, exc)
            raise FolderError("bad_folder", tr("Nie można sprawdzić ścieżki.")) from exc
    place = _place_of(folder, places)
    return {
        "path": str(folder),
        "name": places.get(folder, folder.name),
        "parent": None if folder == place else str(folder.parent),
        "places": [{"name": name, "path": str(path)} for path, name in places.items()],
        "folders": folders,
        "missing": missing,
        "truncated": truncated,
    }
