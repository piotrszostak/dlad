"""Worker pool and worker entry (T04), with fake tasks instead of yt-dlp.

The fake task/helper functions below run in spawned processes; the pool accepts
"tests.<module>:<function>" names only when DLAD_TEST_TASKS=1 (see entry.py).
"""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest

from app import models, pool
from app.worker import entry

ME = "tests.test_pool"


# ---------------------------------------------------------------- fakes (child side)


class _CodedError(Exception):
    error_code = "geo"


def fake_progress(payload: dict, emit: Callable[[dict], None]) -> dict:
    for i in range(payload["count"]):
        emit({"type": "progress", "track_key": "t1", "stage": "download", "percent": i})
    emit({"type": "progress", "track_key": "t1", "stage": "convert", "percent": 0})
    emit({"type": "log", "message": "done"})
    return {"value": payload["value"] * 2}


def fake_raise_coded(payload: dict, emit: Callable[[dict], None]) -> dict:
    raise _CodedError("region blocked")


def fake_raise_plain(payload: dict, emit: Callable[[dict], None]) -> dict:
    raise ValueError("boom")


def fake_exit(payload: dict, emit: Callable[[dict], None]) -> dict:
    os._exit(3)


def fake_sleep_child(payload: dict, emit: Callable[[dict], None]) -> dict:
    if payload.get("ignore_term"):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        argv = ["sh", "-c", "trap '' TERM; sleep 30 & wait"]
    else:
        argv = ["sleep", "30"]
    child = subprocess.Popen(argv)  # inherits SIG_IGN for TERM when set above
    Path(payload["pidfile"]).write_text(f"{os.getpid()} {child.pid}", encoding="utf-8")
    emit({"type": "log", "message": "started"})
    child.wait(timeout=60)
    return {"finished": True}


def fake_wait_file(payload: dict, emit: Callable[[dict], None]) -> dict:
    emit({"type": "log", "message": "started"})
    deadline = time.monotonic() + 20
    while not Path(payload["release"]).exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    return {"ok": True}


def fake_plugin_state(payload: dict, emit: Callable[[dict], None]) -> dict:
    import yt_dlp.globals

    return {"plugin_dirs": list(yt_dlp.globals.plugin_dirs.value), "pgid": os.getpgid(0)}


def helper_pid(payload: dict) -> dict:
    return {"pid": os.getpid()}


def helper_crash(payload: dict) -> dict:
    os._exit(1)


def helper_sleep(payload: dict) -> dict:
    time.sleep(30)
    return {}


def slow_helper_bootstrap(pylib_dir: str | None, conn: Any) -> None:
    # A helper whose start-up (interpreter + imports) is slower than the call limit,
    # as in a cold container.
    time.sleep(1.0)
    entry.helper_main(pylib_dir, conn)


# ---------------------------------------------------------------- fixtures


@pytest.fixture(autouse=True)
def _test_tasks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(entry.TEST_TASKS_ENV, "1")


@pytest.fixture
async def wp() -> AsyncIterator[pool.WorkerPool]:
    p = pool.WorkerPool()
    yield p
    await p.stop()


def _dead(pid: int, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except (FileNotFoundError, ProcessLookupError):
            return True
        if state == "Z":
            return True
        time.sleep(0.05)
    return False


async def _wait_for(path: Path, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not path.exists() or not path.read_text():
        assert time.monotonic() < deadline, f"{path} not written"
        await asyncio.sleep(0.02)


# ---------------------------------------------------------------- tasks


async def test_progress_events_and_result(wp: pool.WorkerPool) -> None:
    events: list[dict] = []
    result = await wp.run(
        f"{ME}:fake_progress",
        {"count": 200, "value": 21},
        job_id="j1",
        on_event=events.append,
    )
    assert result == {"value": 42}
    progress = [e for e in events if e["type"] == "progress"]
    # Throttled: far fewer than 200, but the first and the stage change get through.
    assert len(progress) < 20
    assert progress[0]["percent"] == 0
    assert progress[-1]["stage"] == "convert"
    assert {"type": "log", "message": "done"} in events


async def test_trailing_progress_is_flushed(wp: pool.WorkerPool) -> None:
    events: list[dict] = []
    await wp.run(
        f"{ME}:fake_progress", {"count": 5, "value": 1}, job_id="j", on_event=events.append
    )
    download = [e for e in events if e.get("stage") == "download"]
    assert download[-1]["percent"] == 4


async def test_exception_with_code(wp: pool.WorkerPool) -> None:
    result = await wp.run(f"{ME}:fake_raise_coded", {}, job_id="j", on_event=lambda e: None)
    assert result["error"]["code"] == "geo"
    assert result["error"]["message_pl"] == models.ERROR_MESSAGES_PL["geo"]
    assert "region blocked" in result["error"]["detail"]


async def test_plain_exception_is_unknown(wp: pool.WorkerPool) -> None:
    result = await wp.run(f"{ME}:fake_raise_plain", {}, job_id="j", on_event=lambda e: None)
    assert result["error"]["code"] == "unknown"
    assert "boom" in result["error"]["detail"]


async def test_crashed_worker(wp: pool.WorkerPool) -> None:
    result = await wp.run(f"{ME}:fake_exit", {}, job_id="j", on_event=lambda e: None)
    assert result["error"]["code"] == "worker_crashed"


async def test_unknown_kind_and_test_hooks_disabled(
    wp: pool.WorkerPool, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = await wp.run("nope", {}, job_id="j", on_event=lambda e: None)
    assert result["error"]["code"] == "unknown"
    monkeypatch.delenv(entry.TEST_TASKS_ENV)
    result = await wp.run(f"{ME}:fake_progress", {}, job_id="j", on_event=lambda e: None)
    assert result["error"]["code"] == "unknown"
    assert "unknown task kind" in result["error"]["detail"]


async def test_own_process_group_and_no_plugins(wp: pool.WorkerPool) -> None:
    result = await wp.run(f"{ME}:fake_plugin_state", {}, job_id="j", on_event=lambda e: None)
    assert result["plugin_dirs"] == []
    assert result["pgid"] != os.getpgid(0)


async def test_cancel_kills_child(wp: pool.WorkerPool, tmp_path: Path) -> None:
    pidfile = tmp_path / "pids"
    run = asyncio.create_task(
        wp.run(
            f"{ME}:fake_sleep_child", {"pidfile": str(pidfile)}, job_id="c", on_event=lambda e: None
        )
    )
    await _wait_for(pidfile)
    worker_pid, child_pid = map(int, pidfile.read_text().split())
    started = time.monotonic()
    await wp.cancel("c")
    result = await asyncio.wait_for(run, 10)
    assert result["error"]["code"] == "cancelled"
    assert time.monotonic() - started < 2.5  # SIGTERM was enough
    assert _dead(worker_pid)
    assert _dead(child_pid)


async def test_cancel_escalates_to_sigkill(wp: pool.WorkerPool, tmp_path: Path) -> None:
    pidfile = tmp_path / "pids"
    run = asyncio.create_task(
        wp.run(
            f"{ME}:fake_sleep_child",
            {"pidfile": str(pidfile), "ignore_term": True},
            job_id="k",
            on_event=lambda e: None,
        )
    )
    await _wait_for(pidfile)
    worker_pid, child_pid = map(int, pidfile.read_text().split())
    await wp.cancel("k")
    result = await asyncio.wait_for(run, 10)
    assert result["error"]["code"] == "cancelled"
    assert _dead(worker_pid)
    assert _dead(child_pid)


async def test_cancel_waiting_task() -> None:
    wp = pool.WorkerPool(max_workers=1)
    try:
        release = Path(os.environ["XDG_DATA_HOME"]) / "release"
        first = asyncio.create_task(
            wp.run(f"{ME}:fake_wait_file", {"release": str(release)}, job_id="a", on_event=print)
        )
        await asyncio.sleep(0.05)
        second = asyncio.create_task(
            wp.run(f"{ME}:fake_wait_file", {"release": str(release)}, job_id="b", on_event=print)
        )
        await asyncio.sleep(0.05)
        await wp.cancel("b")
        release.write_text("x")
        assert (await asyncio.wait_for(first, 10)) == {"ok": True}
        assert (await asyncio.wait_for(second, 10))["error"]["code"] == "cancelled"
    finally:
        await wp.stop()


# ---------------------------------------------------------------- helper


async def test_helper_restarts_after_crash(wp: pool.WorkerPool) -> None:
    await wp.start()
    first = (await wp.helper(f"{ME}:helper_pid", {}))["pid"]
    assert (await wp.helper(f"{ME}:helper_pid", {}))["pid"] == first  # persistent
    crashed = await wp.helper(f"{ME}:helper_crash", {})
    assert crashed["error"]["code"] == "worker_crashed"
    second = (await wp.helper(f"{ME}:helper_pid", {}))["pid"]
    assert second != first
    assert _dead(first)


async def test_helper_restarts_when_killed_between_calls(wp: pool.WorkerPool) -> None:
    first = (await wp.helper(f"{ME}:helper_pid", {}))["pid"]
    os.kill(first, signal.SIGKILL)
    assert _dead(first)
    second = (await wp.helper(f"{ME}:helper_pid", {}))["pid"]
    assert second != first


async def test_helper_timeout() -> None:
    wp = pool.WorkerPool(helper_timeout=0.5)
    try:
        result = await wp.helper(f"{ME}:helper_sleep", {})
        assert result["error"]["code"] == "worker_crashed"
        assert "pid" in await wp.helper(f"{ME}:helper_pid", {})
    finally:
        await wp.stop()


async def test_helper_timeout_excludes_start_up(monkeypatch: pytest.MonkeyPatch) -> None:
    import tests.test_pool as this

    monkeypatch.setattr(pool, "_helper_bootstrap", this.slow_helper_bootstrap)
    wp = pool.WorkerPool(helper_timeout=0.5)
    try:
        assert "pid" in await wp.helper(f"{ME}:helper_pid", {})
        result = await wp.helper(f"{ME}:helper_sleep", {})
        assert result["error"]["code"] == "worker_crashed"
        assert "pid" in await wp.helper(f"{ME}:helper_pid", {})  # restarted helper is slow too
    finally:
        await wp.stop()


async def test_helper_start_up_has_its_own_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    import tests.test_pool as this

    monkeypatch.setattr(pool, "_helper_bootstrap", this.slow_helper_bootstrap)
    monkeypatch.setattr(pool, "HELPER_START_TIMEOUT_S", 0.3)
    wp = pool.WorkerPool(helper_timeout=5)
    try:
        result = await wp.helper(f"{ME}:helper_pid", {})
        assert result["error"]["code"] == "worker_crashed"
    finally:
        await wp.stop()


async def test_helper_unknown_function(wp: pool.WorkerPool) -> None:
    result = await wp.helper("naming.nope", {})
    assert result["error"]["code"] == "unknown"


async def test_recycle_waits_for_running_tasks(wp: pool.WorkerPool, tmp_path: Path) -> None:
    old_helper = (await wp.helper(f"{ME}:helper_pid", {}))["pid"]
    release = tmp_path / "release"
    events: list[dict] = []
    run = asyncio.create_task(
        wp.run(
            f"{ME}:fake_wait_file", {"release": str(release)}, job_id="r", on_event=events.append
        )
    )
    while not events:
        await asyncio.sleep(0.02)
    recycle = asyncio.create_task(wp.recycle())
    await asyncio.sleep(0.3)
    assert not recycle.done()
    release.write_text("x")
    assert (await asyncio.wait_for(run, 10)) == {"ok": True}
    await asyncio.wait_for(recycle, 10)
    assert (await wp.helper(f"{ME}:helper_pid", {}))["pid"] != old_helper


async def test_startup_and_shutdown_never_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    class Broken(pool.WorkerPool):
        async def start(self) -> None:
            raise RuntimeError("no")

        async def stop(self) -> None:
            raise RuntimeError("no")

    pool.set_pool(Broken())
    try:
        await pool.startup()
        await pool.shutdown()
    finally:
        pool.set_pool(None)


# ---------------------------------------------------------------- helper conversions


def test_run_helper_converts_dataclasses(monkeypatch: pytest.MonkeyPatch) -> None:
    from app import naming

    seen: dict = {}

    def fake_build_paths(**kwargs: object) -> dict[str, models.PathResult]:
        seen.update(kwargs)
        return {"t1": models.PathResult(rel_path="A/B.opus", problems=[], collision=False)}

    monkeypatch.setattr(naming, "build_paths", fake_build_paths)
    track_obj = models.TrackMeta(
        key="t1",
        video_id="v1",
        chapter_index=None,
        title="X",
        artist="Y",
        duration_s=1.0,
        track_number=1,
        disc_number=None,
    )
    release_obj = models.ReleaseMeta(
        album="Album",
        album_artist="Y",
        release_year=2020,
        total_tracks=1,
        total_discs=1,
        compilation=False,
        mb_release_id=None,
        mb_release_group_id=None,
        tracks=[track_obj],
    )
    track = models.to_dict(track_obj)
    release = models.to_dict(release_obj)
    result = entry.run_helper(
        "naming.build_paths",
        {
            "layout": "album",
            "release": release,
            "tracks": [track],
            "template": "%(title)s",
            "ext": "opus",
            "playlist_name": None,
            "folder_override": None,
            "existing": ["a", "b"],
            "collision_policy": "number",
        },
    )
    assert result["paths"]["t1"]["rel_path"] == "A/B.opus"
    assert seen["layout"] is models.LayoutMode.ALBUM
    assert isinstance(seen["release"], models.ReleaseMeta)
    assert isinstance(seen["tracks"][0], models.TrackMeta)
    assert seen["existing"] == {"a", "b"}
    assert seen["collision_policy"] == "number"


# ---------------------------------------------------------------- yt-dlp version choice


def _fake_pair(root: Path, version: str, *, broken: bool = False) -> None:
    pkg = root / version / "yt_dlp"
    pkg.mkdir(parents=True)
    init = "raise ImportError('broken build')\n" if broken else ""
    (pkg / "__init__.py").write_text(init, encoding="utf-8")
    (pkg / "version.py").write_text(f"__version__ = '{version}'\n", encoding="utf-8")
    ejs = root / version / "yt_dlp_ejs"
    ejs.mkdir()
    (ejs / "__init__.py").write_text("version = '9.9.9'\n", encoding="utf-8")


def _base_version() -> str:
    code = "import yt_dlp.version; print(yt_dlp.version.__version__)"
    return subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=60, check=True
    ).stdout.strip()


async def _versions(pylib: Path) -> dict:
    wp = pool.WorkerPool(pylib_dir=pylib)
    try:
        return await wp.versions()
    finally:
        await wp.stop()


async def test_versions_newer_pylib_wins(tmp_path: Path) -> None:
    _fake_pair(tmp_path, "2098.01.01")
    _fake_pair(tmp_path, "2099.02.03")
    info = await _versions(tmp_path)
    assert info["source"] == "pylib"
    assert info["yt_dlp"] == "2099.02.03"
    assert info["yt_dlp_ejs"] == "9.9.9"


async def test_versions_older_pylib_loses(tmp_path: Path) -> None:
    _fake_pair(tmp_path, "2000.01.01")
    info = await _versions(tmp_path)
    assert info["source"] == "base"
    assert info["yt_dlp"] == _base_version()
    assert info["warning"] is None


async def test_versions_broken_pylib_falls_back(tmp_path: Path) -> None:
    _fake_pair(tmp_path, "2099.01.01", broken=True)
    info = await _versions(tmp_path)
    assert info["source"] == "base"
    assert info["yt_dlp"] == _base_version()
    assert "2099.01.01" in info["warning"]


async def test_versions_without_pylib(tmp_path: Path) -> None:
    info = await _versions(tmp_path / "missing")
    assert info["source"] == "base"
    assert info["yt_dlp"]


def test_version_tuple_ordering() -> None:
    assert entry._version_tuple("2026.12.06") == entry._version_tuple("2026.12.6")
    assert entry._version_tuple("2026.12.06.1") > entry._version_tuple("2026.12.06")
    assert entry._version_tuple(None) < entry._version_tuple("1")
