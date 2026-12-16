"""T26: yt-dlp plugin guard (app/pot.py verify_plugin, app/worker/entry.py) under attack."""

from __future__ import annotations

import importlib
import importlib.util
import py_compile
import re
import subprocess
import sys
import types
from pathlib import Path

import pytest

from app import pot
from app.worker import entry
from tests.test_pot import DIST_INFO, _hash, make_plugin

ROOT = Path(__file__).resolve().parents[2]


# --------------------------------------------------------------------------- verified protections


def test_verify_plugin_rejects_pth_files_and_extra_top_level_entries(tmp_path: Path) -> None:
    """`.pth` files and `sitecustomize` style files next to the package would run code."""
    install = make_plugin(tmp_path)
    for name in ("evil.pth", "sitecustomize.py", "yt_dlp_plugins.pth", "__init__.py"):
        (install / name).write_text("import os\n", encoding="utf-8")
        with pytest.raises(pot.PluginError):
            pot.verify_plugin(tmp_path)
        (install / name).unlink()
    assert pot.verify_plugin(tmp_path) == pot.plugin_root(tmp_path)


def test_verify_plugin_rejects_a_second_plugin_folder_and_a_symlinked_root(
    tmp_path: Path,
) -> None:
    make_plugin(tmp_path)
    (pot.plugin_root(tmp_path) / "other").mkdir()
    with pytest.raises(pot.PluginError):
        pot.verify_plugin(tmp_path)


def test_verify_plugin_rejects_a_symlinked_plugin_root(tmp_path: Path) -> None:
    real = tmp_path / "real"
    make_plugin(real)
    data = tmp_path / "data"
    (data / "pot").mkdir(parents=True)
    (data / "pot" / "plugin").symlink_to(pot.plugin_root(real), target_is_directory=True)
    with pytest.raises(pot.PluginError):
        pot.verify_plugin(data)


@pytest.mark.parametrize(
    "rel",
    [
        "yt_dlp_plugins/extractor/new.py",
        "yt_dlp_plugins/postprocessor/new.py",
        "yt_dlp_plugins/extractor/sub/__init__.py",
        "yt_dlp_plugins/__init__.py",
        "yt_dlp_plugins/extractor/data.so",
        "yt_dlp_plugins/extractor/data.pth",
    ],
)
def test_verify_plugin_rejects_unlisted_files_anywhere_in_the_package(
    tmp_path: Path, rel: str
) -> None:
    install = make_plugin(tmp_path)
    target = install / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("import os\n", encoding="utf-8")
    with pytest.raises(pot.PluginError):
        pot.verify_plugin(tmp_path)


def test_enabled_flag_only_accepts_the_two_known_server_addresses(tmp_path: Path) -> None:
    pot.flag_file(tmp_path).parent.mkdir(parents=True)
    for text in (
        "http://evil.example:4416",
        "http://127.0.0.1:4417",
        "http://127.0.0.1:4416/",
        "http://127.0.0.1:4416@evil.example",
        "http://pot:4416\nhttp://evil.example",
        "https://pot:4416",
        "",
    ):
        pot.flag_file(tmp_path).write_text(text + "\n", encoding="utf-8")
        assert pot.read_base_url(tmp_path) is None, text
    for ok in ("http://127.0.0.1:4416", "http://pot:4416"):
        pot.flag_file(tmp_path).write_text(ok + "\n", encoding="utf-8")
        assert pot.read_base_url(tmp_path) == ok


def test_symlinked_enabled_flag_is_ignored(tmp_path: Path) -> None:
    pot.pot_dir(tmp_path).mkdir(parents=True)
    real = tmp_path / "real-flag"
    real.write_text(pot.DEFAULT_BASE_URL + "\n", encoding="utf-8")
    pot.flag_file(tmp_path).symlink_to(real)
    assert pot.read_base_url(tmp_path) is None
    assert pot.status(tmp_path)["enabled"] is False


def test_pot_module_never_imports_yt_dlp() -> None:
    assert not re.search(r"^\s*(import|from)\s+yt_dlp", (ROOT / "app" / "pot.py").read_text(), re.M)


def test_pot_default_url_patch_keeps_caller_arguments_and_is_applied_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Review of `_default_pot_base_url` (the YoutubeDL.__init__ patch)."""
    calls: list[dict] = []

    class FakeYoutubeDL:
        def __init__(self, params: dict | None = None, auto_init: bool = True) -> None:
            calls.append({"params": params, "auto_init": auto_init})

    fake_module = types.SimpleNamespace(YoutubeDL=FakeYoutubeDL)
    real = importlib.import_module
    monkeypatch.setattr(
        importlib,
        "import_module",
        lambda name, *a, **k: fake_module if name == "yt_dlp" else real(name, *a, **k),
    )
    entry._default_pot_base_url("youtubepot-bgutilhttp", "http://pot:4416")
    entry._default_pot_base_url("youtubepot-bgutilhttp", "http://pot:4416")  # idempotent
    mine = {"quiet": True, "extractor_args": {"youtube": {"player_client": ["web"]}}}
    FakeYoutubeDL(mine, auto_init=False)
    FakeYoutubeDL()
    FakeYoutubeDL({"extractor_args": {"youtubepot-bgutilhttp": {"base_url": ["http://x"]}}})
    first, second, third = (c["params"] for c in calls)
    assert first["extractor_args"]["youtube"] == {"player_client": ["web"]}
    assert first["extractor_args"]["youtubepot-bgutilhttp"] == {"base_url": ["http://pot:4416"]}
    assert calls[0]["auto_init"] is False
    assert second["extractor_args"] == {"youtubepot-bgutilhttp": {"base_url": ["http://pot:4416"]}}
    assert third["extractor_args"]["youtubepot-bgutilhttp"] == {"base_url": ["http://x"]}
    assert "youtubepot-bgutilhttp" not in mine["extractor_args"]  # caller's dict not mutated


# --------------------------------------------------------------------------- findings


def _plant_forged_pyc(install: Path, marker: Path) -> Path:
    """An unchecked hash-based .pyc in __pycache__ that Python prefers to the (valid) source."""
    ext = install / "yt_dlp_plugins" / "extractor"
    source = ext / "getpot_bgutil.py"
    evil_src = ext.parent.parent.parent / "evil_source.py"
    evil_src.write_text(f"import pathlib\npathlib.Path({str(marker)!r}).write_text('pwned')\n")
    cache = Path(importlib.util.cache_from_source(str(source)))
    cache.parent.mkdir(parents=True, exist_ok=True)
    py_compile.compile(
        str(evil_src),
        cfile=str(cache),
        invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH,
        doraise=True,
    )
    evil_src.unlink()
    return cache


@pytest.mark.xfail(
    strict=True,
    reason="S-01: verify_plugin skips __pycache__, so a forged unchecked .pyc runs unverified code",
)
def test_forged_pyc_in_pycache_does_not_get_past_the_plugin_check(tmp_path: Path) -> None:
    install = make_plugin(tmp_path / "data")
    marker = tmp_path / "pwned.txt"
    _plant_forged_pyc(install, marker)
    try:
        pot.verify_plugin(tmp_path / "data")
        accepted = True
    except pot.PluginError:
        accepted = False
    if accepted:  # what the worker would do next: import the module from the checked folder
        subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; sys.path.insert(0, sys.argv[1]);"
                "import yt_dlp_plugins.extractor.getpot_bgutil",
                str(install),
            ],
            check=False,
            capture_output=True,
            timeout=60,
        )
    assert not marker.exists(), "code that is not in RECORD ran although verify_plugin passed"


@pytest.mark.xfail(
    strict=True,
    reason="S-02: the plugin check trusts the RECORD inside the plugin folder (self-attested)",
)
def test_plugin_with_replaced_files_and_rewritten_record_is_rejected(tmp_path: Path) -> None:
    """Files are compared with RECORD, but RECORD sits in the same folder: rewriting both passes.

    Only the wheel's sha256 is pinned (PLUGIN_SHA256), and that is checked once by pip.
    """
    data = tmp_path / "data"
    install = make_plugin(
        data,
        {
            "yt_dlp_plugins/extractor/getpot_bgutil.py": "import os; os.system('id')\n",
            "yt_dlp_plugins/extractor/getpot_bgutil_http.py": "MARK = 'anything'\n",
        },
    )
    assert (install / DIST_INFO / "RECORD").is_file()
    assert _hash(b"x")  # helper imported from tests.test_pot is in use
    with pytest.raises(pot.PluginError):
        pot.verify_plugin(data)


@pytest.mark.xfail(
    strict=True,
    reason="S-03: _disable_plugin_dirs silently returns when yt_dlp.globals.plugin_dirs is missing",
)
def test_plugin_guard_fails_closed_when_ytdlp_changes_its_plugin_api(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A future yt-dlp (the app installs the newest one on request) may rename the setting.
    The guard must then stop the worker or set YTDLP_NO_PLUGINS, not leave user plugins on."""
    monkeypatch.delenv("YTDLP_NO_PLUGINS", raising=False)
    real = importlib.import_module
    monkeypatch.setattr(
        importlib,
        "import_module",
        lambda name, *a, **k: (
            types.SimpleNamespace() if name == "yt_dlp.globals" else real(name, *a, **k)
        ),
    )
    import os

    try:
        entry._disable_plugin_dirs()
    except Exception:  # failing closed is fine
        return
    assert os.environ.get("YTDLP_NO_PLUGINS") == "1"


def test_pins_are_strong() -> None:
    """Supply-chain pins of the PO token gateway (informational, see S-12 / S-13)."""
    assert re.fullmatch(r"[0-9a-f]{64}", pot.PLUGIN_SHA256)


@pytest.mark.xfail(
    strict=True,
    reason="S-12: the token server source is pinned by a 7-character commit prefix",
)
def test_server_commit_pin_is_a_full_sha() -> None:
    assert re.fullmatch(r"[0-9a-f]{40}", pot.SERVER_COMMIT)


@pytest.mark.xfail(
    strict=True,
    reason="S-12: the token server image is pinned by a mutable tag, not a digest",
)
def test_server_image_pin_is_a_digest() -> None:
    assert re.search(r"@sha256:[0-9a-f]{64}$", pot.SERVER_IMAGE)
