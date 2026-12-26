"""Worker process pool and the persistent helper process (T04).

Contract (ZADANIA.md 4.2). The server process never imports yt_dlp; all yt-dlp
work runs in spawned processes started via app.worker.entry.

Task kinds (`run(kind, ...)`) and their payload/result shapes:

- "extract_flat":  {"url": str, "cookiefile": str|None}
                   -> {"info": dict}                      (yt-dlp flat info, sanitized)
- "extract_full":  {"url": str, "cookiefile": str|None, "cache_dir": str}
                   -> {"info": dict, "info_path": str, "fetched_at": float}
- "download_track": {"track_key": str, "video_id": str, "url": str, "format": "opus|m4a|mp3",
                     "tmp_dir": str, "info_path": str|None, "cookiefile": str|None,
                     "rate_limit_bps": int|None, "retries": int,
                     "sponsorblock": list[str]|None, "ydl_extra": dict}
                   -> {"path": str, "reencoded": bool, "duration_s": float|None,
                       "acodec": str|None}
- "download_chapters": like download_track plus
                     {"chapters": [{"track_key", "index", "title", "start_s", "end_s"}]}
                   -> {"paths": {track_key: str}, "reencoded": bool}
- "channel_list":  {"url": str} -> {"items": [dict]}

Worker events passed to `on_event` (dicts):
    {"type": "progress", "track_key", "stage", "percent", "speed_bps", "eta_s", "message"}
    {"type": "log", "message": str}

Errors come back as a result dict {"error": {"code", "message_pl", "detail"}}
(models.error_dict); `run` never raises for worker-side errors.

Helper functions (`helper(fn, payload)`), payload/result are JSON-compatible
(dataclasses via models.to_dict / from_dict):
- "naming.build_paths":   keyword args of naming.build_paths (layout, release, tracks,
                          template, ext, playlist_name, folder_override,
                          existing: list[str], collision_policy)
                          -> {"paths": {key: PathResult dict}}
- "naming.preview_template": {"template": str} -> {"examples": [str]}
- "naming.sanitize_component": {"text": str} -> {"text": str}

Implementation notes (T04):
- Every task runs in a fresh "spawn" process that calls os.setsid(); cancel()
  sends SIGTERM to the whole group, then SIGKILL after 3 s (ffmpeg, deno too).
- Progress events are throttled here (at most 4/s per track_key, stage changes
  and the last state always delivered); on_event runs in the server's event loop.
- A task function may raise an exception with an `error_code` attribute (one
  of models.ERROR_CODES) to choose the error code; other exceptions -> "unknown".
- A crashed task process -> "worker_crashed"; a cancelled one -> "cancelled".
- The helper is restarted after a crash or timeout; the call that was running
  returns "worker_crashed", the next call gets a fresh helper.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import multiprocessing
import os
import signal
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from multiprocessing.connection import Connection
from multiprocessing.process import BaseProcess
from pathlib import Path
from typing import Any

from app import i18n, models
from app.config import get_config

log = logging.getLogger("dlad.pool")

# Always "spawn": a fresh interpreter, nothing inherited from the server process.
_CTX = multiprocessing.get_context("spawn")

KILL_GRACE_S = 3.0
PROGRESS_INTERVAL_S = 0.25  # at most 4 progress events per second per track
HELPER_TIMEOUT_S = 60.0  # one call, counted after the helper said "ready"
HELPER_START_TIMEOUT_S = 60.0  # spawn + imports, kept apart from the call limit


# ---------------------------------------------------------------- process bootstraps
# Process targets live here, not in app.worker, so the server process never
# imports app.worker; the spawned child imports it itself.


def _task_bootstrap(
    kind: str, payload: dict, pylib_dir: str | None, conn: Connection, lang: str
) -> None:
    from app.worker import entry

    i18n.use(lang)
    entry.task_main(kind, payload, pylib_dir, conn)


def _helper_bootstrap(pylib_dir: str | None, conn: Connection) -> None:
    from app.worker import entry

    entry.helper_main(pylib_dir, conn)


# ---------------------------------------------------------------- helpers


async def _recv(conn: Connection, timeout: float | None = None) -> Any:
    """Receive one message without blocking the event loop (EOFError when closed)."""
    if conn.poll():
        return conn.recv()
    loop = asyncio.get_running_loop()
    fut: asyncio.Future[Any] = loop.create_future()

    def ready() -> None:
        if fut.done():
            return
        try:
            fut.set_result(conn.recv())
        except BaseException as exc:
            fut.set_exception(exc)

    fd = conn.fileno()
    loop.add_reader(fd, ready)
    try:
        return await asyncio.wait_for(fut, timeout)
    finally:
        loop.remove_reader(fd)


def _alive(proc: BaseProcess) -> bool:
    try:
        return proc.is_alive()
    except ValueError:  # process object already closed
        return False


def _kill_group(proc: BaseProcess, sig: int) -> None:
    """Signal the process group led by proc (its pid, thanks to setsid).

    Before the child has called setsid() the group does not exist yet; then the
    child itself is signalled, but only while it is known to be unreaped, so a
    reused pid is never hit.
    """
    pid = proc.pid
    if pid is None:
        return
    try:
        os.killpg(pid, sig)
        return
    except (ProcessLookupError, PermissionError):
        pass
    with contextlib.suppress(ProcessLookupError, ValueError):
        if proc.exitcode is None:
            os.kill(pid, sig)


class _Throttle:
    """Passes events to on_event; progress per track at most every PROGRESS_INTERVAL_S.

    A stage change goes through at once; the newest skipped event is delivered
    later, so the last state is never lost.
    """

    def __init__(self, on_event: Callable[[dict], None]) -> None:
        self._on_event = on_event
        self._last_sent: dict[Any, tuple[float, Any]] = {}
        self._pending: dict[Any, dict] = {}
        self._timer: asyncio.TimerHandle | None = None

    def _deliver(self, event: dict) -> None:
        try:
            self._on_event(event)
        except Exception:
            log.exception("on_event failed")

    def push(self, event: dict) -> None:
        if not isinstance(event, dict) or event.get("type") != "progress":
            self._deliver(event)
            return
        key = event.get("track_key")
        now = time.monotonic()
        last = self._last_sent.get(key)
        if last is None or last[1] != event.get("stage") or now - last[0] >= PROGRESS_INTERVAL_S:
            stale = self._pending.pop(key, None)
            if stale is not None and stale.get("stage") != event.get("stage"):
                self._deliver(stale)  # last state of the previous stage
            self._last_sent[key] = (now, event.get("stage"))
            self._deliver(event)
            return
        self._pending[key] = event
        if self._timer is None:
            delay = max(0.0, PROGRESS_INTERVAL_S - (now - last[0]))
            self._timer = asyncio.get_running_loop().call_later(delay, self._flush_due)

    def _flush_due(self) -> None:
        self._timer = None
        self.flush()

    def flush(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        pending, self._pending = self._pending, {}
        now = time.monotonic()
        for key, event in pending.items():
            self._last_sent[key] = (now, event.get("stage"))
            self._deliver(event)


@dataclass(eq=False)
class _Task:
    job_id: str
    proc: BaseProcess | None = None
    cancelled: bool = False
    done: asyncio.Event = field(default_factory=asyncio.Event)


class WorkerPool:
    def __init__(
        self,
        *,
        max_workers: int = 4,
        pylib_dir: Path | None = None,
        helper_timeout: float = HELPER_TIMEOUT_S,
    ) -> None:
        self.max_workers = max_workers
        self.helper_timeout = helper_timeout
        self._pylib_dir = pylib_dir
        self._slots: asyncio.Semaphore | None = None
        self._tasks: dict[str, set[_Task]] = {}
        self._helper_proc: BaseProcess | None = None
        self._helper_conn: Connection | None = None
        self._helper_lock: asyncio.Lock | None = None

    # -------------------------------------------------------- internals

    def _pylib(self) -> str:
        path = self._pylib_dir if self._pylib_dir is not None else get_config().pylib_dir
        return str(path)

    def _semaphore(self) -> asyncio.Semaphore:
        if self._slots is None:
            self._slots = asyncio.Semaphore(self.max_workers)
        return self._slots

    def _lock(self) -> asyncio.Lock:
        if self._helper_lock is None:
            self._helper_lock = asyncio.Lock()
        return self._helper_lock

    def _start_helper(self) -> None:
        parent_conn, child_conn = _CTX.Pipe(duplex=True)
        proc = _CTX.Process(
            target=_helper_bootstrap,
            args=(self._pylib(), child_conn),
            name="dlad-helper",
            daemon=True,
        )
        try:
            proc.start()
        finally:
            child_conn.close()
        self._helper_proc, self._helper_conn = proc, parent_conn
        log.info("Helper process started (pid %s)", proc.pid)

    async def _stop_helper(self) -> None:
        proc, conn = self._helper_proc, self._helper_conn
        self._helper_proc = self._helper_conn = None
        if conn is not None:
            conn.close()  # the helper sees EOF and exits
        if proc is None:
            return
        deadline = time.monotonic() + 1.0
        while _alive(proc) and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        if _alive(proc):
            _kill_group(proc, signal.SIGKILL)
        await asyncio.to_thread(proc.join, 2)
        with contextlib.suppress(ValueError):
            proc.close()

    async def _ensure_helper(self) -> Connection:
        if self._helper_proc is None or not _alive(self._helper_proc):
            if self._helper_proc is not None:
                log.warning("Helper process died; restarting")
            await self._stop_helper()
            self._start_helper()
            assert self._helper_conn is not None
            try:
                tag, _ = await _recv(self._helper_conn, HELPER_START_TIMEOUT_S)
                if tag != "ready":
                    raise RuntimeError(f"unexpected helper message {tag!r}")
            except BaseException:
                await self._stop_helper()
                raise
        assert self._helper_conn is not None
        return self._helper_conn

    # -------------------------------------------------------- contract

    async def start(self) -> None:
        """Start the helper process."""
        async with self._lock():
            await self._ensure_helper()

    async def stop(self) -> None:
        """Cancel running tasks and stop all processes."""
        job_ids = list(self._tasks)
        await asyncio.gather(*(self.cancel(j) for j in job_ids), return_exceptions=True)
        async with self._lock():
            await self._stop_helper()

    async def run(
        self,
        kind: str,
        payload: dict,
        *,
        job_id: str,
        on_event: Callable[[dict], None],
    ) -> dict:
        """Run a worker task in its own process group and return its result dict."""
        task = _Task(job_id)
        self._tasks.setdefault(job_id, set()).add(task)
        throttle = _Throttle(on_event)
        try:
            async with self._semaphore():
                if task.cancelled:
                    return models.error_dict("cancelled")
                return await self._run_process(task, kind, payload, throttle)
        except Exception as exc:
            log.exception("Worker task %s failed in the pool", kind)
            return models.error_dict("worker_crashed", detail=f"{type(exc).__name__}: {exc}")
        finally:
            throttle.flush()
            task.done.set()
            tasks = self._tasks.get(job_id)
            if tasks is not None:
                tasks.discard(task)
                if not tasks:
                    del self._tasks[job_id]

    async def _run_process(
        self, task: _Task, kind: str, payload: dict, throttle: _Throttle
    ) -> dict:
        parent_conn, child_conn = _CTX.Pipe(duplex=False)
        proc = _CTX.Process(
            target=_task_bootstrap,
            args=(kind, payload, self._pylib(), child_conn, i18n.current()),
            name=f"dlad-{kind}",
            daemon=True,
        )
        try:
            proc.start()
        finally:
            child_conn.close()
        task.proc = proc
        result: dict | None = None
        try:
            while True:
                try:
                    tag, body = await _recv(parent_conn)
                except (EOFError, OSError):
                    break
                if tag == "event":
                    throttle.push(body)
                elif tag == "result":
                    result = body
                    break
        finally:
            parent_conn.close()
            await asyncio.to_thread(proc.join, 5.0)
            if _alive(proc):
                _kill_group(proc, signal.SIGKILL)
                await asyncio.to_thread(proc.join, 2.0)
        if task.cancelled:
            return models.error_dict("cancelled")
        if result is None:
            _kill_group(proc, signal.SIGKILL)  # leftovers of the crashed task (ffmpeg, deno)
            return models.error_dict("worker_crashed", detail=f"exit code {proc.exitcode}")
        return result

    async def cancel(self, job_id: str) -> None:
        """Kill every process group of the job (SIGTERM, then SIGKILL after 3 s)."""
        tasks = list(self._tasks.get(job_id, ()))
        for task in tasks:
            task.cancelled = True
        running = [t.proc for t in tasks if t.proc is not None]
        if not running:
            return
        for proc in running:
            _kill_group(proc, signal.SIGTERM)
        deadline = time.monotonic() + KILL_GRACE_S
        while time.monotonic() < deadline and any(_alive(p) for p in running):
            await asyncio.sleep(0.05)
        # SIGKILL the group in any case: children may outlive the group leader.
        for proc in running:
            _kill_group(proc, signal.SIGKILL)

    async def helper(self, fn: str, payload: dict) -> dict:
        """Call a function in the persistent helper process."""
        async with self._lock():
            try:
                return await self._helper_call(fn, payload)
            except Exception as exc:
                log.exception("Helper call %s failed", fn)
                await self._stop_helper()
                return models.error_dict("worker_crashed", detail=f"{type(exc).__name__}: {exc}")

    async def _helper_call(self, fn: str, payload: dict) -> dict:
        conn = await self._ensure_helper()
        try:
            conn.send(("call", fn, payload, i18n.current()))
        except OSError:  # died between calls: restart and send once more
            await self._stop_helper()
            conn = await self._ensure_helper()
            conn.send(("call", fn, payload, i18n.current()))
        try:
            _tag, result = await _recv(conn, self.helper_timeout)
        except TimeoutError:
            log.warning("Helper call %s timed out; restarting the helper", fn)
            await self._stop_helper()
            await self._ensure_helper()
            return models.error_dict("worker_crashed", detail=f"helper timeout ({fn})")
        except (EOFError, OSError):
            log.warning("Helper process crashed during %s; restarting", fn)
            await self._stop_helper()
            await self._ensure_helper()
            return models.error_dict("worker_crashed", detail=f"helper crashed ({fn})")
        return result

    async def recycle(self) -> None:
        """After a yt-dlp update: new tasks and the helper use the new version."""
        # Task processes choose the version when they start, so new tasks use the
        # new one at once. The helper is replaced once the tasks that were already
        # running on the old version have finished.
        running = [t.done for ts in self._tasks.values() for t in ts if t.proc is not None]
        if running:
            await asyncio.gather(*(event.wait() for event in running))
        async with self._lock():
            await self._stop_helper()
            await self._ensure_helper()

    async def versions(self) -> dict:
        """{"yt_dlp": str, "yt_dlp_ejs": str|None, "source": "pylib"|"base"}"""
        result = await self.helper("_versions", {})
        if "error" in result:
            return {"yt_dlp": None, "yt_dlp_ejs": None, "source": "base", **result}
        return result


_pool: WorkerPool | None = None


def get_pool() -> WorkerPool:
    global _pool
    if _pool is None:
        _pool = WorkerPool()
    return _pool


def set_pool(pool: WorkerPool | None) -> None:
    """For tests: replace the process-wide pool (e.g. with a fake)."""
    global _pool
    _pool = pool


async def startup() -> None:
    """Called by main.py at app start. Must not fail the app (logs errors)."""
    # == T04: start pool ==
    try:
        await get_pool().start()
    except Exception:
        log.exception("Starting the worker pool failed")


async def shutdown() -> None:
    """Called by main.py at app stop."""
    # == T04: stop pool ==
    try:
        await get_pool().stop()
    except Exception:
        log.exception("Stopping the worker pool failed")
