"""yt-dlp update check and install (T22, priority P).

PyPI is asked at start (after STARTUP_DELAY_S) and then once a day whether a newer
yt-dlp exists. Nothing is installed automatically: the UI shows a banner and the user
clicks "Aktualizuj". yt-dlp and yt-dlp-ejs always move as a pair: the yt-dlp-ejs version
is the one the yt-dlp release pins in `requires_dist` (extra "default").

PyPI JSON API checked 2026-12-10 at https://docs.pypi.org/api/json/:
`GET /pypi/<project>/json` returns `info` for the latest release (`info.version`,
`info.requires_dist` as a list of PEP 508 strings, `info.yanked`). The real response for
yt-dlp (2026-12-10) lists `yt-dlp-ejs==X; extra == "default"` in `requires_dist`.

pip options checked 2026-12-10 at https://pip.pypa.io/en/stable/cli/pip_install/ and
https://pip.pypa.io/en/stable/cli/pip/ (pip 26.3.1): `--only-binary=:all:` (wheels only,
no setup scripts), `--target <dir>`, `--no-deps`, `--upgrade`, general options
`--disable-pip-version-check` and `--no-input`.

Install per mode (PROMPT.md "Aktualizacje yt-dlp"):
- native: `pip install --upgrade --only-binary=:all: "yt-dlp[default,secretstorage]==X"` in
  the app's virtualenv; pip picks the matching yt-dlp-ejs through the extra's pin.
- container: the pair goes to data_dir/tmp/<staging> with `--target --no-deps`, then is
  renamed to pylib/<X>; the worker picks the newer of pylib and the image (app/worker/entry.py).
Afterwards the worker pool is recycled and old pylib folders are removed (newest stays).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from app import db, events, fetch, paths, pool
from app.config import get_config
from app.i18n import localize, tr

log = logging.getLogger("dlad.updates")

PYPI_URL = "https://pypi.org/pypi/yt-dlp/json"
NATIVE_REQUIREMENT = "yt-dlp[default,secretstorage]"  # same extras as pyproject.toml
CHECK_INTERVAL_S = 24 * 3600.0
STARTUP_DELAY_S = 30.0  # let the app and the worker pool start first
PIP_TIMEOUT_S = 600.0
VERSIONS_TIMEOUT_S = 15.0
EVENT_TOPIC = "system"
# The contract (ZADANIA.md 4.4) has one update event type; it always carries the full
# state returned by status(), so the UI also learns about installs through it.
EVENT_TYPE = "system.update_available"

Mode = Literal["native", "container"]

_EJS_PIN = re.compile(
    r"^\s*yt[-_.]dlp[-_.]ejs\s*==\s*(?P<version>[0-9][0-9A-Za-z.+!-]*)\s*(?:;(?P<marker>.*))?$",
    re.IGNORECASE,
)
_RELEASE_VERSION = re.compile(r"\d{4}\.\d{1,2}\.\d{1,2}(?:\.\d+)?")
_PRERELEASE = re.compile(r"(?:a|b|rc|alpha|beta|c|pre|preview|dev)\d*", re.IGNORECASE)


class UpdateError(Exception):
    """Failure with a Polish message for the UI and a stable code for the API."""

    def __init__(self, code: str, message_pl: str, detail: str | None = None) -> None:
        super().__init__(message_pl)
        self.code = code
        self.message_pl = message_pl
        self.detail = detail


@dataclass(frozen=True)
class Release:
    version: str  # yt-dlp
    ejs: str  # yt-dlp-ejs pinned by that release


# --------------------------------------------------------------------------- pure logic


def version_key(version: str | None) -> tuple[int, ...]:
    """Numeric parts only: "2026.12.06" and "2026.12.6" compare equal."""
    return tuple(int(p) for p in re.findall(r"\d+", version or ""))


def is_prerelease(version: str) -> bool:
    return bool(_PRERELEASE.search(version))


def is_newer(latest: str | None, current: str | None) -> bool:
    """True only when both are known and latest is greater."""
    if not latest or not current:
        return False
    return version_key(latest) > version_key(current)


def ejs_pin(requires_dist: list[str] | None) -> str | None:
    """yt-dlp-ejs version pinned with `==`; the pin of the "default" extra wins."""
    found: str | None = None
    for item in requires_dist or []:
        m = _EJS_PIN.match(item) if isinstance(item, str) else None
        if m is None:
            continue
        marker = (m.group("marker") or "").replace("'", '"')
        if re.search(r'extra\s*==\s*"default"', marker):
            return m.group("version")
        found = found or m.group("version")
    return found


def parse_release(data: Any) -> Release:
    """Release pair from the PyPI project JSON. Raises UpdateError when unusable."""
    info = data.get("info") if isinstance(data, dict) else None
    if not isinstance(info, dict):
        raise UpdateError("pypi_bad_response", tr("PyPI zwróciło nieczytelną odpowiedź."))
    version = info.get("version")
    if not isinstance(version, str) or not version_key(version):
        raise UpdateError("pypi_bad_response", tr("PyPI nie podało wersji yt-dlp."))
    if is_prerelease(version) or info.get("yanked"):
        raise UpdateError(
            "pypi_no_release", tr("Najnowsze wydanie yt-dlp w PyPI nie jest stabilne."), version
        )
    # The version goes into pip's argv and the pylib folder name: only yt-dlp's
    # calendar versions (2026.12.13, 2026.12.13.1) are accepted.
    if not _RELEASE_VERSION.fullmatch(version):
        raise UpdateError(
            "pypi_bad_response", tr("PyPI podało nieprawidłową wersję yt-dlp."), version
        )
    ejs = ejs_pin(info.get("requires_dist"))
    if ejs is None:
        raise UpdateError(
            "pypi_no_ejs_pin",
            tr(
                "Wydanie yt-dlp {version} nie podaje wersji yt-dlp-ejs; aktualizacja wstrzymana.",
                version=version,
            ),
        )
    return Release(version=version, ejs=ejs)


def pip_command(
    mode: Mode, release: Release, *, python: str, target: Path | None = None
) -> list[str]:
    """pip argument list (never a shell string) for the given install mode."""
    argv = [
        python,
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "--no-input",
        "--only-binary=:all:",
    ]
    if mode == "native":
        return [*argv, "--upgrade", f"{NATIVE_REQUIREMENT}=={release.version}"]
    if target is None:
        raise ValueError("container install needs a target folder")
    return [
        *argv,
        "--no-deps",
        "--target",
        str(target),
        f"yt-dlp=={release.version}",
        f"yt-dlp-ejs=={release.ejs}",
    ]


# --------------------------------------------------------------------------- state (DB)


def _row() -> dict:
    row = db.query_one("SELECT * FROM update_state WHERE id = 1")
    if row is None:
        db.execute("INSERT OR IGNORE INTO update_state (id) VALUES (1)")
        row = db.query_one("SELECT * FROM update_state WHERE id = 1")
    return dict(row) if row is not None else {}


def _save(**fields: Any) -> None:
    if not fields:
        return
    cols = ", ".join(f"{k} = :{k}" for k in fields)
    db.execute(f"UPDATE update_state SET {cols} WHERE id = 1", fields)  # noqa: S608 (own keys)


def latest_release() -> Release | None:
    row = _row()
    if row.get("latest") and row.get("latest_ejs"):
        return Release(row["latest"], row["latest_ejs"])
    return None


async def _current() -> dict | None:
    try:
        v = await asyncio.wait_for(pool.get_pool().versions(), timeout=VERSIONS_TIMEOUT_S)
    except Exception:
        log.debug("pool.versions() unavailable", exc_info=True)
        return None
    if not isinstance(v, dict) or not v.get("yt_dlp"):
        return None
    return {"yt_dlp": v.get("yt_dlp"), "yt_dlp_ejs": v.get("yt_dlp_ejs"), "source": v.get("source")}


async def status() -> dict:
    """Full update state for GET /system/update and the SSE event (read only)."""
    row = await asyncio.to_thread(_row)
    current = await _current()
    latest = (
        {"yt_dlp": row["latest"], "yt_dlp_ejs": row["latest_ejs"]} if row.get("latest") else None
    )
    available = bool(latest) and is_newer(row.get("latest"), (current or {}).get("yt_dlp"))
    return {
        "mode": get_config().mode,
        "current": current,
        "latest": latest,
        "update_available": available and row.get("status") != "installing",
        "checked_at": row.get("checked_at"),
        "check_error": localize(row.get("check_error")),
        "status": row.get("status") or "idle",
        "error": localize(row.get("error")),
        "started_at": row.get("started_at"),
        "finished_at": row.get("finished_at"),
    }


async def _publish() -> dict:
    state = await status()
    events.publish(EVENT_TOPIC, EVENT_TYPE, state)
    return state


# --------------------------------------------------------------------------- check


async def check() -> dict:
    """Ask PyPI for the newest yt-dlp, store it and publish the state. Never raises."""
    try:
        # kind="none": the answer must be fresh, the metadata cache keeps 30 days.
        data = await fetch.get_json(PYPI_URL, kind="none")
        release = parse_release(data)
    except fetch.FetchError as exc:
        log.info("yt-dlp update check failed: %s", exc)
        await asyncio.to_thread(_save, check_error=tr("Nie udało się połączyć z PyPI."))
        return await status()
    except UpdateError as exc:
        log.info("yt-dlp update check: %s", exc.message_pl)
        await asyncio.to_thread(_save, check_error=exc.message_pl)
        return await status()
    await asyncio.to_thread(
        _save,
        latest=release.version,
        latest_ejs=release.ejs,
        checked_at=time.time(),
        check_error=None,
    )
    return await _publish()


# --------------------------------------------------------------------------- install

PipRunner = Callable[[list[str]], subprocess.CompletedProcess]


def _run_pip(argv: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True, timeout=PIP_TIMEOUT_S, check=False)


_runner: PipRunner = _run_pip
_install_lock: asyncio.Lock | None = None
_install_task: asyncio.Task | None = None


def set_runner(runner: PipRunner | None) -> None:
    """For tests: replace the pip runner (no real pip, no network)."""
    global _runner
    _runner = runner or _run_pip


def _lock() -> asyncio.Lock:
    global _install_lock
    if _install_lock is None:
        _install_lock = asyncio.Lock()
    return _install_lock


def _pip(argv: list[str]) -> None:
    try:
        proc = _runner(argv)
    except subprocess.TimeoutExpired as exc:
        raise UpdateError(
            "pip_timeout", tr("Instalacja trwała zbyt długo i została przerwana.")
        ) from exc
    except OSError as exc:
        raise UpdateError("pip_failed", tr("Nie udało się uruchomić pip."), str(exc)) from exc
    if proc.returncode != 0:
        tail = "\n".join((proc.stderr or proc.stdout or "").strip().splitlines()[-20:])
        log.warning("pip failed (%s):\n%s", proc.returncode, tail)
        raise UpdateError(
            "pip_failed", tr("Instalacja nie powiodła się. Szczegóły są w logu aplikacji."), tail
        )


def _pylib_entry(path: Path) -> Path:
    """Check that `path` is a direct child of data_dir/pylib (no symlink tricks)."""
    root = paths.ensure_allowed(get_config().pylib_dir)
    if path.parent.resolve() != root or path.name in ("", ".", ".."):
        raise UpdateError("bad_path", tr("Nieprawidłowa ścieżka w folderze pylib."), str(path))
    return path


def _remove_pylib_entry(path: Path) -> None:
    entry = _pylib_entry(path)
    if entry.is_symlink() or not entry.is_dir():
        paths.safe_unlink(entry)
        return
    shutil.rmtree(paths.ensure_allowed(entry))


def prune_pylib() -> list[str]:
    """Remove every pylib/<version> folder except the newest. Returns removed names."""
    root = get_config().pylib_dir
    if not root.is_dir():
        return []
    entries = [p for p in root.iterdir() if not p.name.startswith(".")]
    versions = [p for p in entries if p.is_dir() and not p.is_symlink() and version_key(p.name)]
    keep = max(versions, key=lambda p: version_key(p.name), default=None)
    removed: list[str] = []
    for p in entries:
        if p == keep:
            continue
        try:
            _remove_pylib_entry(p)
            removed.append(p.name)
        except (OSError, UpdateError, paths.PathError):
            log.warning("Could not remove %s from pylib", p.name, exc_info=True)
    return removed


def _install_container(release: Release) -> None:
    cfg = get_config()
    staging_root = paths.ensure_allowed(cfg.tmp_dir)
    staging_root.mkdir(parents=True, exist_ok=True)
    staging = staging_root / f"pylib-{release.version}-{secrets.token_hex(4)}"
    staging.mkdir()
    try:
        _pip(pip_command("container", release, python=sys.executable, target=staging))
        if not (staging / "yt_dlp").is_dir() or not (staging / "yt_dlp_ejs").is_dir():
            raise UpdateError(
                "pip_failed", tr("Po instalacji brakuje plików yt-dlp lub yt-dlp-ejs.")
            )
        pylib = paths.ensure_allowed(cfg.pylib_dir)
        pylib.mkdir(parents=True, exist_ok=True)
        dest = _pylib_entry(pylib / release.version)
        if dest.exists() or dest.is_symlink():
            _remove_pylib_entry(dest)
        # Same filesystem (both under data_dir): the folder appears whole or not at all.
        os.rename(staging, dest)
    finally:
        if staging.exists():
            paths.safe_rmtree(staging)


def _install_blocking(mode: Mode, release: Release) -> None:
    if mode == "native":
        _pip(pip_command("native", release, python=sys.executable))
    else:
        _install_container(release)


def _reset_status_cache() -> None:
    try:
        from app.api import system

        system.reset_cache()
    except Exception:  # status card just shows old versions for up to 30 s
        log.debug("system status cache reset failed", exc_info=True)


async def run_install(release: Release) -> dict:
    """Install the pair, recycle the pool, prune pylib. Records the result; never raises."""
    mode: Mode = get_config().mode
    async with _lock():
        try:
            await asyncio.to_thread(_install_blocking, mode, release)
        except UpdateError as exc:
            await asyncio.to_thread(
                _save, status="error", error=exc.message_pl, finished_at=time.time()
            )
            return await _publish()
        except Exception:
            log.exception("yt-dlp update failed")
            await asyncio.to_thread(
                _save,
                status="error",
                error=tr("Aktualizacja nie powiodła się."),
                finished_at=time.time(),
            )
            return await _publish()
        # Running jobs finish on the old version; recycle() waits for them.
        try:
            await pool.get_pool().recycle()
        except Exception:
            log.exception("Recycling the worker pool after the update failed")
        if mode == "container":
            await asyncio.to_thread(prune_pylib)
        _reset_status_cache()
        await asyncio.to_thread(_save, status="done", error=None, finished_at=time.time())
        log.info("yt-dlp updated to %s (yt-dlp-ejs %s)", release.version, release.ejs)
        return await _publish()


async def install() -> dict:
    """Start the install in the background and return the state (status "installing").

    Raises UpdateError: "busy", "no_update" (nothing checked yet) or "up_to_date".
    """
    global _install_task
    if _lock().locked() or (_install_task is not None and not _install_task.done()):
        raise UpdateError("busy", tr("Aktualizacja już trwa."))
    release = await asyncio.to_thread(latest_release)
    if release is None:
        raise UpdateError(
            "no_update", tr("Nie wiadomo jeszcze, czy jest nowa wersja. Sprawdź najpierw.")
        )
    current = await _current()
    if current is not None and not is_newer(release.version, current.get("yt_dlp")):
        raise UpdateError("up_to_date", tr("Masz już najnowszą wersję yt-dlp."))
    await asyncio.to_thread(
        _save, status="installing", error=None, started_at=time.time(), finished_at=None
    )
    # Read the state before the task starts: a fast install could otherwise finish while
    # we are still reading and the caller would see "done" instead of "installing".
    state = await _publish()
    # No await between this check and create_task: a concurrent call cannot slip in.
    if _install_task is not None and not _install_task.done():
        raise UpdateError("busy", tr("Aktualizacja już trwa."))
    _install_task = asyncio.create_task(run_install(release))
    return state


async def wait_installed() -> None:
    """For tests: wait for a background install started by install()."""
    if _install_task is not None:
        await _install_task


# --------------------------------------------------------------------------- schedule

_scheduler: asyncio.Task | None = None


async def _schedule_loop() -> None:
    await asyncio.sleep(STARTUP_DELAY_S)
    while True:
        await check()
        await asyncio.sleep(CHECK_INTERVAL_S)


def _recover() -> None:
    """An install cut off by a restart is reported as failed."""
    if _row().get("status") == "installing":
        _save(status="error", error=tr("Aktualizacja została przerwana."), finished_at=time.time())


async def start() -> None:
    """App start: recover state, prune stale pylib folders, schedule the checks."""
    global _scheduler
    await asyncio.to_thread(_recover)
    if get_config().mode == "container":
        await asyncio.to_thread(prune_pylib)
    if _scheduler is None or _scheduler.done():
        _scheduler = asyncio.create_task(_schedule_loop())


async def stop() -> None:
    global _scheduler, _install_task
    for task in (_scheduler, _install_task):
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
    _scheduler = None
    _install_task = None
