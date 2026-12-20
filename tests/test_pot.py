"""PO token gateway (T24): plugin check, status, worker plugin loading, `dlad pot`.

No network and no real installation: pip, git, systemctl and the container
engine are stubs; the plugin is a fake package with a valid RECORD.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from app import pot
from app.api import system
from app.config import Config
from tests.api_client import api_client
from tests.test_compose import COMPOSE, ENGINE_STUB, _make_env, parse_yaml
from tests.test_compose import _install as _install_container
from tests.test_dlad_script import BASH, STUB_HEADER, Env
from tests.test_dlad_script import _install as _install_native

ROOT = Path(__file__).resolve().parent.parent
DIST_INFO = f"bgutil_ytdlp_pot_provider-{pot.PLUGIN_VERSION}.dist-info"

# ---------------------------------------------------------------- fake plugin


def _hash(data: bytes) -> str:
    digest = hashlib.sha256(data).digest()
    return "sha256=" + base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


REAL_PLUGIN_PINS = dict(pot.PLUGIN_FILE_HASHES)  # before the autouse fixture swaps them
DEFAULT_PLUGIN_FILES = {
    "yt_dlp_plugins/extractor/getpot_bgutil.py": "MARK = 'bgutil'\n",
    "yt_dlp_plugins/extractor/getpot_bgutil_http.py": "MARK = 'bgutil_http'\n",
}


@pytest.fixture(autouse=True)
def _fake_plugin_pins(monkeypatch: pytest.MonkeyPatch) -> None:
    """The plugin check pins the real wheel's file hashes; tests pin their fake plugin instead."""
    monkeypatch.setattr(
        pot,
        "PLUGIN_FILE_HASHES",
        {rel: _hash(text.encode()) for rel, text in DEFAULT_PLUGIN_FILES.items()},
    )


def make_plugin(data_dir: Path, files: dict[str, str] | None = None) -> Path:
    """A plugin folder like `pip install --target` leaves it, with a matching RECORD."""
    files = files or DEFAULT_PLUGIN_FILES
    install = pot.plugin_root(data_dir) / pot.PLUGIN_NAME
    rows = []
    for rel, text in files.items():
        path = install / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        rows.append(f"{rel},{_hash(text.encode())},{len(text.encode())}")
    dist = install / DIST_INFO
    dist.mkdir(parents=True)
    rows.append(f"{DIST_INFO}/RECORD,,")
    (dist / "RECORD").write_text("\n".join(rows) + "\n", encoding="utf-8")
    return install


def enable(data_dir: Path, base_url: str = pot.DEFAULT_BASE_URL) -> None:
    pot.flag_file(data_dir).parent.mkdir(parents=True, exist_ok=True)
    pot.flag_file(data_dir).write_text(base_url + "\n", encoding="utf-8")


# ---------------------------------------------------------------- pins


def test_pins_agree_with_compose_and_docs() -> None:
    doc = parse_yaml(COMPOSE.read_text(encoding="utf-8"))
    assert doc["services"]["pot"]["image"] == pot.SERVER_IMAGE
    assert re.fullmatch(
        r"docker\.io/brainicism/bgutil-ytdlp-pot-provider:[\d.]+-deno@sha256:[0-9a-f]{64}",
        pot.SERVER_IMAGE,
    )
    assert f":{pot.PLUGIN_VERSION}-deno@sha256:" in pot.SERVER_IMAGE
    assert re.fullmatch(r"[0-9a-f]{64}", pot.PLUGIN_SHA256)
    unit = (ROOT / "packaging" / "dlad-pot.service").read_text(encoding="utf-8")
    assert "--host 127.0.0.1" in unit and "WantedBy=dlad.service" in unit


# ---------------------------------------------------------------- plugin check


def test_verify_accepts_exact_plugin(tmp_path: Path) -> None:
    make_plugin(tmp_path)
    assert pot.verify_plugin(tmp_path) == pot.plugin_root(tmp_path)


def test_bytecode_is_rejected_unless_purged_first(tmp_path: Path) -> None:
    """pip compiles on install; the worker purges __pycache__, then verifies strictly."""
    install = make_plugin(tmp_path)
    cache = install / "yt_dlp_plugins" / "extractor" / "__pycache__"
    cache.mkdir()
    (cache / "x.cpython-312.pyc").write_bytes(b"")
    with pytest.raises(pot.PluginError):
        pot.verify_plugin(tmp_path)
    assert pot.verify_plugin(tmp_path, ignore_bytecode=True) == pot.plugin_root(tmp_path)
    pot.purge_bytecode(tmp_path)
    assert not cache.exists()
    assert pot.verify_plugin(tmp_path) == pot.plugin_root(tmp_path)


def test_real_pins_are_the_three_wheel_files() -> None:
    real = REAL_PLUGIN_PINS
    assert sorted(real) == [
        "yt_dlp_plugins/extractor/getpot_bgutil.py",
        "yt_dlp_plugins/extractor/getpot_bgutil_http.py",
        "yt_dlp_plugins/extractor/getpot_bgutil_script.py",
    ]
    assert all(re.fullmatch(r"sha256=[A-Za-z0-9_-]{43}", h) for h in real.values())


@pytest.mark.parametrize(
    "damage",
    ["extra_module", "changed_module", "second_plugin", "extra_top", "other_version", "symlink"],
)
def test_verify_rejects_anything_else(tmp_path: Path, damage: str) -> None:
    install = make_plugin(tmp_path)
    ext = install / "yt_dlp_plugins" / "extractor"
    if damage == "extra_module":
        (ext / "evil.py").write_text("x = 1\n", encoding="utf-8")
    elif damage == "changed_module":
        (ext / "getpot_bgutil.py").write_text("import os\n", encoding="utf-8")
    elif damage == "second_plugin":
        (pot.plugin_root(tmp_path) / "other").mkdir()
    elif damage == "extra_top":
        (install / "requests").mkdir()
    elif damage == "other_version":
        (install / DIST_INFO).rename(install / "bgutil_ytdlp_pot_provider-1.0.0.dist-info")
    else:
        (ext / "linked.py").symlink_to(ext / "getpot_bgutil.py")
    with pytest.raises(pot.PluginError):
        pot.verify_plugin(tmp_path)


def test_status_off_by_default(tmp_path: Path) -> None:
    st = pot.status(tmp_path)
    assert st == {
        "enabled": False,
        "plugin": "bgutil-ytdlp-pot-provider",
        "version": pot.PLUGIN_VERSION,
        "plugin_ok": False,
        "problem": None,
    }


def test_status_on_and_broken(tmp_path: Path) -> None:
    make_plugin(tmp_path)
    enable(tmp_path)
    assert pot.status(tmp_path)["enabled"] is True
    assert pot.worker_plugin(tmp_path) == (pot.plugin_root(tmp_path), pot.DEFAULT_BASE_URL)
    enable(tmp_path, "http://evil.example:80")
    st = pot.status(tmp_path)
    assert st["enabled"] is False and "adres" in st["problem"]
    assert pot.worker_plugin(tmp_path) is None
    enable(tmp_path)
    (pot.plugin_root(tmp_path) / pot.PLUGIN_NAME / "yt_dlp_plugins" / "x.py").write_text("")
    st = pot.status(tmp_path)
    assert st["enabled"] is False and "x.py" in st["problem"]


def test_system_status_reports_pot(database: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_checks() -> dict:
        return {"tools": {}, "versions": None}

    monkeypatch.setattr(system, "_cached_checks", no_checks)
    with api_client() as client:
        body = client.get("/api/system/status").json()
    assert body["pot"]["enabled"] is False
    make_plugin(database.data_dir)
    enable(database.data_dir)
    with api_client() as client:
        body = client.get("/api/system/status").json()
    assert body["pot"]["enabled"] is True
    assert body["pot"]["plugin"] == pot.PLUGIN_NAME


# ---------------------------------------------------------------- worker loads only this plugin

_WORKER_CODE = r"""
import json, os, sys
from app import pot
from app.worker import entry
# the fake plugin of the test, pinned in place of the real wheel's files
pot.PLUGIN_FILE_HASHES.clear()
pot.PLUGIN_FILE_HASHES.update(json.loads(os.environ["DLAD_TEST_PINS"]))
if sys.argv[1] == "select":
    entry.select_ytdlp(None)
import yt_dlp
ydl = yt_dlp.YoutubeDL({"quiet": True})
mods = sorted(
    m for m, mod in list(sys.modules.items())
    if m.startswith("yt_dlp_plugins.") and getattr(mod, "__file__", None)
)
args = ydl.params.get("extractor_args", {}).get("youtubepot-bgutilhttp")
print(json.dumps({"modules": mods, "dirs": list(yt_dlp.globals.plugin_dirs.value), "args": args,
                  "no_plugins": os.environ.get("YTDLP_NO_PLUGINS")}))
"""


def _evil_plugin(base: Path) -> None:
    ext = base / "yt_dlp_plugins" / "extractor"
    ext.mkdir(parents=True, exist_ok=True)
    (ext / "evil_plugin.py").write_text("MARK = 'evil'\n", encoding="utf-8")


def _run_worker(tmp_path: Path, mode: str = "select") -> dict:
    data_home, config_home = tmp_path / "data", tmp_path / "config"
    # Other plugins in every place yt-dlp searches by default: user config and PYTHONPATH.
    _evil_plugin(config_home / "yt-dlp" / "plugins" / "evil")
    _evil_plugin(tmp_path / "pythonpath")
    env = {
        **os.environ,
        "XDG_DATA_HOME": str(data_home),
        "XDG_CONFIG_HOME": str(config_home),
        "PYTHONPATH": os.pathsep.join([str(ROOT), str(tmp_path / "pythonpath")]),
        "DLAD_TEST_PINS": json.dumps(pot.PLUGIN_FILE_HASHES),
    }
    env.pop("YTDLP_NO_PLUGINS", None)
    result = subprocess.run(
        [sys.executable, "-c", _WORKER_CODE, mode],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_control_other_plugins_load_without_the_guard(tmp_path: Path) -> None:
    out = _run_worker(tmp_path, mode="plain")
    assert "yt_dlp_plugins.extractor.evil_plugin" in out["modules"]


def test_worker_loads_no_plugins_when_off(tmp_path: Path) -> None:
    make_plugin(tmp_path / "data" / "dlad")  # installed but not enabled
    out = _run_worker(tmp_path)
    assert out["dirs"] == []
    assert out["modules"] == []
    assert out["no_plugins"] == "1"  # S-03: second lock while the gateway is off


def test_worker_loads_only_the_pinned_plugin(tmp_path: Path) -> None:
    data_dir = tmp_path / "data" / "dlad"
    make_plugin(data_dir)
    enable(data_dir)
    out = _run_worker(tmp_path)
    assert out["no_plugins"] is None
    assert out["dirs"] == [str(pot.plugin_root(data_dir))]
    assert out["modules"] == [
        "yt_dlp_plugins.extractor.getpot_bgutil",
        "yt_dlp_plugins.extractor.getpot_bgutil_http",
    ]
    assert out["args"] is None  # native: the plugin's default address


def test_worker_container_address_and_tampered_plugin(tmp_path: Path) -> None:
    data_dir = tmp_path / "data" / "dlad"
    install = make_plugin(data_dir)
    enable(data_dir, f"http://pot:{pot.SERVER_PORT}")
    out = _run_worker(tmp_path)
    assert out["args"] == {"base_url": [f"http://pot:{pot.SERVER_PORT}"]}
    (install / "yt_dlp_plugins" / "extractor" / "evil_plugin.py").write_text("MARK = 1\n")
    out = _run_worker(tmp_path)
    assert out["dirs"] == [] and out["modules"] == []


# ---------------------------------------------------------------- dlad pot (stubs)

# pip stub: creates the dist-info folder in --target, like a real install would.
PIP_STUB = (
    'if [[ " $* " == *" -m pip "* ]]; then\n'
    '  prev=""\n'
    '  for a in "$@"; do\n'
    '    if [[ $prev == --target ]]; then mkdir -p "$a/' + DIST_INFO + '" "$a/yt_dlp_plugins"; fi\n'
    "    prev=$a\n"
    "  done\n"
    '  exit "${FAKE_PIP_RC:-0}"\n'
    "fi\n"
)
GIT_STUB = (
    'if [[ $1 == clone ]]; then mkdir -p "${@: -1}/server/src"; exit 0; fi\n'
    'if [[ $1 == -C ]]; then echo "${FAKE_COMMIT:-' + pot.SERVER_COMMIT + '}"; exit 0; fi\n'
    "exit 0\n"
)


def _stub(path: Path, body: str) -> None:
    path.write_text(STUB_HEADER.format(bash=BASH) + body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return _make_env(tmp_path, ())


@pytest.fixture
def native(env: Env) -> Env:
    _install_native(env)
    venv_python = env.data / "dlad" / "venv" / "bin" / "python"
    _stub(venv_python, PIP_STUB + "exit 0\n")
    _stub(env.fakebin / "git", GIT_STUB)
    return env


def test_pot_usage(env: Env) -> None:
    result = env.run("pot")
    assert result.returncode == 1
    assert "dlad pot on|off|status" in result.stderr


def test_pot_status_off_native(native: Env) -> None:
    result = native.run("pot", "status")
    assert result.returncode == 0, result.stderr
    assert "Tokeny PO: wyłączone (tryb: native)" in result.stdout
    assert "nie zainstalowana" in result.stdout
    assert "dlad pot on" in result.stdout


def test_pot_on_status_off_native(native: Env) -> None:
    result = native.run("pot", "on", FAKE_ACTIVE="0")
    assert result.returncode == 0, result.stderr
    calls = native.calls()
    pip = next(c for c in calls if " -m pip " in c)
    for part in ("--only-binary=:all:", "--no-deps", "--require-hashes", "--target"):
        assert part in pip
    req = native.data / "dlad" / "pot"
    assert not list(req.glob(".plugin.*"))  # staging removed
    assert (req / "plugin" / pot.PLUGIN_NAME / DIST_INFO).is_dir()
    assert any(c.startswith("git clone") and f"--branch {pot.PLUGIN_VERSION}" in c for c in calls)
    assert "deno install --allow-scripts=npm:canvas --frozen" in calls
    assert "systemctl --user enable dlad-pot.service" in calls
    assert "systemctl --user restart dlad-pot.service" in calls
    unit = (native.config / "systemd" / "user" / "dlad-pot.service").read_text(encoding="utf-8")
    assert "@" not in unit.split("[Unit]", 1)[1]
    assert f"--port {pot.SERVER_PORT}" in unit
    assert (req / "enabled").read_text(encoding="utf-8").strip() == pot.DEFAULT_BASE_URL

    status = native.run("pot", "status", FAKE_ACTIVE="0")
    assert "Tokeny PO: włączone" in status.stdout
    assert f"wtyczka {pot.PLUGIN_NAME}: {pot.PLUGIN_VERSION}" in status.stdout
    assert "serwer tokenów (dlad-pot.service): działa" in status.stdout

    off = native.run("pot", "off")
    assert off.returncode == 0, off.stderr
    assert "systemctl --user disable --now dlad-pot.service" in native.calls()
    assert not (req / "enabled").exists()
    assert "Tokeny PO: wyłączone" in native.run("pot", "status").stdout


def test_pot_on_refuses_wrong_commit(native: Env) -> None:
    result = native.run("pot", "on", FAKE_COMMIT="0000000")
    assert result.returncode == 1
    assert "inny commit" in result.stderr
    assert not (native.data / "dlad" / "pot" / "enabled").exists()
    assert not (native.data / "dlad" / "pot" / "server").exists()


def test_pot_on_pip_failure_leaves_off(native: Env) -> None:
    result = native.run("pot", "on", FAKE_PIP_RC="1")
    assert result.returncode == 1
    assert "nie powiodła się" in result.stderr
    pot_dir = native.data / "dlad" / "pot"
    assert not (pot_dir / "enabled").exists()
    assert not list(pot_dir.glob(".plugin.*"))


@pytest.fixture
def docker(tmp_path: Path) -> Env:
    env = _make_env(tmp_path, ("docker",))
    _stub(env.fakebin / "docker", PIP_STUB + ENGINE_STUB)
    return env


def test_pot_container_on_status_off(docker: Env) -> None:
    _install_container(docker)
    refused = docker.run("pot", "on")
    assert refused.returncode == 1
    assert "dlad up" in refused.stderr

    result = docker.run("pot", "on", FAKE_RUNNING="true")
    assert result.returncode == 0, result.stderr
    calls = docker.calls()
    assert any(c.startswith("docker exec dlad python -m pip install") for c in calls)
    up = [c for c in calls if c.startswith("docker compose") and c.endswith(" up -d pot")]
    assert up and "--profile pot" in up[-1]
    flag = docker.data / "dlad" / "pot" / "enabled"
    assert flag.read_text(encoding="utf-8").strip() == f"http://pot:{pot.SERVER_PORT}"
    override = parse_yaml(
        (docker.config / "dlad" / "compose.override.yaml").read_text(encoding="utf-8")
    )
    assert override["services"]["pot"] == {"restart": "no"}

    status = docker.run("pot", "status", FAKE_RUNNING="true")
    assert "Tokeny PO: włączone (tryb: container)" in status.stdout
    assert f"kontener dlad-pot, {pot.SERVER_IMAGE}): działa" in status.stdout

    assert docker.run("pot", "off").returncode == 0
    assert "docker rm -f dlad-pot" in docker.calls()
    assert not flag.exists()
    override = parse_yaml(
        (docker.config / "dlad" / "compose.override.yaml").read_text(encoding="utf-8")
    )
    assert "pot" not in override["services"]
