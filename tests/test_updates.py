"""yt-dlp updates (T22): PyPI parsing, pair, pip commands, install flow. No network, no pip."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from app import events, fetch, pool, updates
from app.config import reset_config_cache

FIXTURE = Path(__file__).parent / "fixtures" / "updates" / "pypi_yt_dlp.json"
PYPI = json.loads(FIXTURE.read_text(encoding="utf-8"))
LATEST = PYPI["info"]["version"]  # 2026.12.6
EJS = "0.9.0"


class FakePool:
    def __init__(self, version: str | None = "2026.11.1") -> None:
        self.version = version
        self.recycled = 0

    async def versions(self) -> dict:
        return {"yt_dlp": self.version, "yt_dlp_ejs": "0.8.0", "source": "base"}

    async def recycle(self) -> None:
        self.recycled += 1


class FakePip:
    """Records pip argv; in --target mode creates the package folders like pip would."""

    def __init__(self, returncode: int = 0) -> None:
        self.calls: list[list[str]] = []
        self.returncode = returncode
        # Set to hold pip "running" until the test releases it (runs in a worker thread).
        self.gate: threading.Event | None = None

    def __call__(self, argv: list[str]) -> subprocess.CompletedProcess:
        self.calls.append(argv)
        if self.gate is not None:
            assert self.gate.wait(10), "test never released fake pip"
        if self.returncode == 0 and "--target" in argv:
            target = Path(argv[argv.index("--target") + 1])
            (target / "yt_dlp").mkdir(parents=True)
            (target / "yt_dlp_ejs").mkdir()
        return subprocess.CompletedProcess(argv, self.returncode, "", "ERROR: no wheel")


@pytest.fixture
def fake_pool():
    fake = FakePool()
    pool.set_pool(fake)  # type: ignore[arg-type]
    yield fake
    pool.set_pool(None)


@pytest.fixture
def fake_pip():
    fake = FakePip()
    updates.set_runner(fake)
    yield fake
    updates.set_runner(None)


@pytest.fixture
def pypi(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []

    async def get_json(url: str, **kwargs) -> dict:
        calls.append(url)
        assert kwargs.get("kind") == "none"
        return copy.deepcopy(PYPI)

    monkeypatch.setattr(fetch, "get_json", get_json)
    return calls


@pytest.fixture
def published(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, dict]]:
    out: list[tuple[str, str, dict]] = []
    monkeypatch.setattr(events, "publish", lambda t, ty, d: out.append((t, ty, d)))
    return out


def container_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DLAD_MODE", "container")
    reset_config_cache()


# ------------------------------------------------------------------ parsing


def test_parse_release_from_fixture() -> None:
    assert updates.parse_release(PYPI) == updates.Release(LATEST, EJS)


def test_ejs_pin_prefers_default_extra() -> None:
    reqs = [
        'yt-dlp-ejs==0.1.0; extra == "pin"',
        "yt_dlp_ejs == 0.2.0 ; extra == 'default'",
        "requests; extra == 'default'",
    ]
    assert updates.ejs_pin(reqs) == "0.2.0"
    assert updates.ejs_pin(['yt-dlp-ejs==0.1.0; extra == "pin"']) == "0.1.0"
    assert updates.ejs_pin(["yt-dlp-ejs>=0.1"]) is None
    assert updates.ejs_pin(None) is None


@pytest.mark.parametrize(
    "info, code",
    [
        ({}, "pypi_bad_response"),
        ({"version": "2027.1.1.dev0", "requires_dist": ["yt-dlp-ejs==1.0"]}, "pypi_no_release"),
        (
            {"version": "2027.1.1", "yanked": True, "requires_dist": ["yt-dlp-ejs==1.0"]},
            "pypi_no_release",
        ),
        ({"version": "2027.1.1", "requires_dist": ["mutagen"]}, "pypi_no_ejs_pin"),
    ],
)
def test_parse_release_rejects(info: dict, code: str) -> None:
    with pytest.raises(updates.UpdateError) as err:
        updates.parse_release({"info": info} if info else {"x": 1})
    assert err.value.code == code


def test_version_compare() -> None:
    assert updates.is_newer("2026.12.6", "2026.11.20")
    assert not updates.is_newer("2026.12.6", "2026.12.06")  # yt_dlp writes zero-padded
    assert not updates.is_newer("2026.12.6", "2026.12.6")
    assert not updates.is_newer("2026.12.6", None)
    assert updates.is_newer("2026.12.6.1", "2026.12.6")


# ------------------------------------------------------------------ pip commands


def test_pip_command_native() -> None:
    argv = updates.pip_command("native", updates.Release("2026.12.6", EJS), python="/venv/py")
    assert argv[:4] == ["/venv/py", "-m", "pip", "install"]
    assert "--only-binary=:all:" in argv
    assert "--upgrade" in argv
    assert argv[-1] == "yt-dlp[default,secretstorage]==2026.12.6"
    assert "--target" not in argv and "--no-deps" not in argv


def test_pip_command_container(tmp_path: Path) -> None:
    target = tmp_path / "stage"
    argv = updates.pip_command(
        "container", updates.Release("2026.12.6", EJS), python="/py", target=target
    )
    assert "--only-binary=:all:" in argv and "--no-deps" in argv
    assert argv[argv.index("--target") + 1] == str(target)
    assert argv[-2:] == ["yt-dlp==2026.12.6", f"yt-dlp-ejs=={EJS}"]
    with pytest.raises(ValueError):
        updates.pip_command("container", updates.Release("1", "1"), python="/py")


# ------------------------------------------------------------------ check


async def test_check_stores_latest_and_publishes(database, fake_pool, pypi, published) -> None:
    state = await updates.check()
    assert pypi == [updates.PYPI_URL]
    assert state["latest"] == {"yt_dlp": LATEST, "yt_dlp_ejs": EJS}
    assert state["update_available"] is True
    assert state["checked_at"] and state["check_error"] is None
    assert published and published[-1][:2] == ("system", "system.update_available")


async def test_no_update_for_same_version(database, fake_pool, pypi, published) -> None:
    fake_pool.version = "2026.12.06"
    state = await updates.check()
    assert state["update_available"] is False
    with pytest.raises(updates.UpdateError) as err:
        await updates.install()
    assert err.value.code == "up_to_date"


async def test_check_offline_keeps_old_state(database, fake_pool, monkeypatch) -> None:
    async def offline(url: str, **kwargs) -> dict:
        raise fetch.FetchError("brak sieci")

    monkeypatch.setattr(fetch, "get_json", offline)
    state = await updates.check()
    assert state["latest"] is None and state["update_available"] is False
    assert state["check_error"]


async def test_install_before_check_is_refused(database, fake_pool) -> None:
    with pytest.raises(updates.UpdateError) as err:
        await updates.install()
    assert err.value.code == "no_update"


# ------------------------------------------------------------------ install


async def test_install_native(database, fake_pool, fake_pip, pypi, published) -> None:
    await updates.check()
    state = await updates.install()
    assert state["status"] == "installing" and state["update_available"] is False
    await updates.wait_installed()
    assert len(fake_pip.calls) == 1
    assert fake_pip.calls[0][0] == sys.executable
    assert fake_pip.calls[0][-1] == f"yt-dlp[default,secretstorage]=={LATEST}"
    assert fake_pool.recycled == 1
    final = await updates.status()
    assert final["status"] == "done" and final["error"] is None


async def test_install_reports_installing_even_if_install_finishes_first(
    database, fake_pool, fake_pip, pypi, published, monkeypatch
) -> None:
    # On a loaded machine the background install (instant fake pip) used to finish while
    # install() was still reading the state, so it returned "done" instead of "installing".
    await updates.check()
    real_row = updates._row

    def slow_row() -> dict:
        time.sleep(0.2)
        return real_row()

    monkeypatch.setattr(updates, "_row", slow_row)
    state = await updates.install()
    assert state["status"] == "installing" and state["update_available"] is False
    await updates.wait_installed()
    assert (await updates.status())["status"] == "done"


async def test_install_container_into_pylib_and_prunes(
    database, fake_pool, fake_pip, pypi, published, monkeypatch
) -> None:
    container_mode(monkeypatch)
    pylib = updates.get_config().pylib_dir
    for old in ("2026.10.1", "2026.11.1"):
        (pylib / old / "yt_dlp").mkdir(parents=True)
    await updates.check()
    await updates.install()
    await updates.wait_installed()
    argv = fake_pip.calls[0]
    assert "--no-deps" in argv and argv[-2:] == [f"yt-dlp=={LATEST}", f"yt-dlp-ejs=={EJS}"]
    staging = Path(argv[argv.index("--target") + 1])
    assert staging.parent == updates.get_config().tmp_dir and not staging.exists()
    assert sorted(p.name for p in pylib.iterdir()) == [LATEST]
    assert (pylib / LATEST / "yt_dlp_ejs").is_dir()
    assert fake_pool.recycled == 1
    assert (await updates.status())["status"] == "done"


async def test_install_failure_is_reported(
    database, fake_pool, pypi, published, monkeypatch
) -> None:
    container_mode(monkeypatch)
    updates.set_runner(FakePip(returncode=1))
    try:
        await updates.check()
        await updates.install()
        await updates.wait_installed()
    finally:
        updates.set_runner(None)
    state = await updates.status()
    assert state["status"] == "error" and "nie powiodła" in state["error"]
    assert state["update_available"] is True  # can try again
    assert fake_pool.recycled == 0
    pylib = updates.get_config().pylib_dir
    assert not pylib.exists() or not any(pylib.iterdir())
    assert not any(updates.get_config().tmp_dir.iterdir())


def test_prune_keeps_newest_and_ignores_symlink_target(database, tmp_path: Path) -> None:
    pylib = updates.get_config().pylib_dir
    for v in ("2026.9.1", "2026.12.6", "2026.10.30"):
        (pylib / v / "yt_dlp").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("x")
    (pylib / "2099.1.1").symlink_to(outside, target_is_directory=True)
    removed = updates.prune_pylib()
    assert sorted(removed) == ["2026.10.30", "2026.9.1", "2099.1.1"]
    assert [p.name for p in pylib.iterdir()] == ["2026.12.6"]
    assert (outside / "keep.txt").exists()


async def test_interrupted_install_is_recovered(database, fake_pool) -> None:
    updates._save(status="installing")
    await updates.start()
    await updates.stop()
    state = await updates.status()
    assert state["status"] == "error" and state["error"]


# ------------------------------------------------------------------ API


def test_api_get_and_post(database, fake_pool, fake_pip, pypi, monkeypatch) -> None:
    from tests.api_client import api_client

    monkeypatch.setattr(updates, "STARTUP_DELAY_S", 3600.0)
    with api_client() as client:
        r = client.get("/api/system/update")
        assert r.status_code == 200 and r.json()["latest"] is None
        r = client.post("/api/system/update", json={})
        assert r.status_code == 409 and r.json()["detail"]["code"] == "no_update"
        r = client.post("/api/system/update", json={"action": "check"})
        assert r.status_code == 200 and r.json()["update_available"] is True
        fake_pip.gate = threading.Event()  # else install may finish before the response
        r = client.post("/api/system/update")
        assert r.status_code == 200 and r.json()["status"] == "installing"
        fake_pip.gate.set()
        client.portal.call(updates.wait_installed)
        assert client.get("/api/system/update").json()["status"] == "done"
    assert len(fake_pip.calls) == 1


def test_api_post_needs_csrf(database, fake_pool, monkeypatch) -> None:
    from tests.api_client import api_client

    monkeypatch.setattr(updates, "STARTUP_DELAY_S", 3600.0)
    with api_client() as client:
        client.headers.pop("X-CSRF-Token")
        assert client.post("/api/system/update", json={"action": "check"}).status_code == 403
