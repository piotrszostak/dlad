"""The music folder (library) chosen in the browser, native mode only (docs/decyzje.md 2026-12-28).

"Not chosen" means no `library` in config.toml. The choice is written there by
config.save_library() and works at once. In a container the choice stays in the terminal,
because the container sees only the folders mounted before its start.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from pathlib import Path

from app import config, jobs, library, playlists, preview
from app.i18n import tr

log = logging.getLogger(__name__)

MAX_PATH_LEN = 4096
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


class FolderError(Exception):
    """Error for the API: `code` (machine), `message_pl` (UI), HTTP `status`."""

    def __init__(self, code: str, message_pl: str, status: int = 400) -> None:
        super().__init__(message_pl)
        self.code = code
        self.message_pl = message_pl
        self.status = status


def busy() -> bool:
    """Something is being downloaded or waits in the queue."""
    status = jobs.get_manager().status()
    return bool(status["active"] or status["queued"])


def state() -> dict:
    """{"chosen", "can_change", "busy", "path": the folder in use or the proposed one}."""
    cfg = config.get_config()
    return {
        "chosen": cfg.library_chosen,
        "can_change": cfg.mode == "native",
        "busy": busy(),
        "path": str(cfg.library),
    }


def _require_native() -> None:
    if config.get_config().mode != "native":
        raise FolderError(
            "container_mode",
            tr("W kontenerze folder muzyki wybierasz w terminalu: dlad install container"),
            409,
        )


def _parse(text: str) -> Path:
    raw = text.strip()
    if not raw or len(raw) > MAX_PATH_LEN or _CONTROL.search(raw):
        raise FolderError("bad_folder", tr("Podaj folder na muzykę."))
    try:
        path = Path(raw).expanduser()
        if not path.is_absolute():
            raise FolderError(
                "bad_folder", tr("Podaj pełną ścieżkę, na przykład /home/ja/Muzyka albo ~/Muzyka.")
            )
        return path.resolve()
    except (OSError, RuntimeError) as exc:  # unknown "~user", symlink loop, no permission
        raise FolderError("bad_folder", tr("Nie można sprawdzić ścieżki.")) from exc


def _prepare(text: str) -> Path:
    """The folder for `text`, created when missing. Raises FolderError."""
    path = _parse(text)
    cfg = config.get_config()
    for own in (cfg.data_dir.resolve(), cfg.config_dir.resolve()):
        if path == own or path.is_relative_to(own):
            raise FolderError(
                "bad_folder", tr("W tym folderze aplikacja trzyma swoje dane. Wybierz inny.")
            )
    try:
        path.mkdir(parents=True, exist_ok=True)
    except (FileExistsError, NotADirectoryError):
        raise FolderError("not_a_folder", tr("To plik, a nie folder: {path}", path=path)) from None
    except OSError as exc:
        log.info("Cannot create %s: %s", path, exc)
        raise FolderError(
            "cannot_create", tr("Nie udało się utworzyć folderu {path}.", path=path)
        ) from exc
    if not os.access(path, os.R_OK | os.W_OK | os.X_OK):
        raise FolderError(
            "not_writable", tr("Aplikacja nie może zapisywać w folderze {path}.", path=path)
        )
    return path


def _refuse_busy() -> None:
    if busy():
        raise FolderError(
            "busy",
            tr("Folder zmienisz, gdy skończą się pobierania i opróżni się kolejka."),
            409,
        )
    if library.files_changing():
        raise FolderError(
            "busy",
            tr("Aplikacja zmienia teraz pliki albumu w Bibliotece. Spróbuj za chwilę."),
            409,
        )


async def choose(text: str) -> dict:
    """Use this folder from now on. Returns state(); raises FolderError.

    The files stay where they are. Albums outside the new folder leave the Library, but not
    the database, so they come back with their folder.
    """
    _require_native()
    cfg = config.get_config()
    wanted = await asyncio.to_thread(_parse, text)
    same = cfg.library_chosen and wanted == await asyncio.to_thread(cfg.library.resolve)
    if not same:
        _refuse_busy()
    folder = await asyncio.to_thread(_prepare, text)
    if same:
        return state()
    interrupted = library.scan_status() if library.scan_running() else None
    full = bool(interrupted and interrupted["full"])
    async with playlists.LOCK:  # no renaming of the playlists folder meanwhile
        while library.scan_running():
            await library.stop_scan()
        # No `await` from here to the end: nothing can start between the check and the change.
        try:
            _refuse_busy()
            _switch(folder)
        except FolderError:
            if interrupted:
                library.start_scan(full=full)
            raise
        library.start_scan(full=full)
    return state()


def _switch(folder: Path) -> None:
    old = str(config.get_config().library)
    try:
        config.save_library(folder)
    except (OSError, ValueError) as exc:
        log.exception("Cannot save the music folder")
        raise FolderError(
            "not_saved",
            tr(
                "Nie udało się zapisać wyboru w pliku {path}.",
                path=config.get_config().config_file,
            ),
            500,
        ) from exc
    log.info("Music folder: %s", folder)
    preview.library_changed(old)
