"""Shared fixtures. Every test runs with isolated XDG folders (never the real data)."""

from __future__ import annotations

import builtins
import io
import os
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from app import config, db, i18n


@pytest.fixture(autouse=True)
def app_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[config.Config]:
    """Isolated data/config folders and a library folder under tmp_path."""
    data_home = tmp_path / "xdg-data"
    config_home = tmp_path / "xdg-config"
    library = tmp_path / "library"
    extra = tmp_path / "extra"
    for p in (data_home, config_home / "dlad", library, extra):
        p.mkdir(parents=True)
    (config_home / "dlad" / "config.toml").write_text(
        f'mode = "native"\nport = 8765\nlibrary = "{library}"\nfolders = ["{extra}"]\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("XDG_DATA_HOME", str(data_home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config_home))
    monkeypatch.delenv("DLAD_PORT", raising=False)
    monkeypatch.delenv("DLAD_MODE", raising=False)
    monkeypatch.delenv("DLAD_BIND", raising=False)
    monkeypatch.delenv("DLAD_BLOCKED_PEERS", raising=False)
    monkeypatch.setenv("DLAD_LANG", "pl")  # tests/test_i18n.py covers English
    i18n.reset()
    config.reset_config_cache()
    db.set_db_path(None)
    yield config.get_config()
    config.reset_config_cache()


@pytest.fixture
def ignores_case(app_env: config.Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """The library folder behaves like exFAT: a name in another letter case is the same file,
    it is created as typed and keeps its first spelling."""
    root = str(app_env.library.resolve())
    listdir = os.listdir

    def real(path: Any) -> Any:
        if not isinstance(path, (str, os.PathLike)) or not os.fspath(path).startswith(root + "/"):
            return path
        current = root
        for name in os.fspath(path)[len(root) + 1 :].split("/"):
            twins = (
                [n for n in listdir(current) if n.casefold() == name.casefold()]
                if os.path.isdir(current)
                else []
            )
            current = f"{current}/{twins[0] if twins else name}"
        return current

    def one(func: Any) -> Any:
        return lambda path, *a, **kw: func(real(path), *a, **kw)

    def two(func: Any) -> Any:
        # Linux does nothing when both names are the same file, so the spelling stays.
        return lambda src, dst, **kw: func(real(src), real(dst), **kw)

    for name in ("stat", "lstat", "mkdir", "rmdir", "unlink", "remove", "open", "scandir", "utime"):
        monkeypatch.setattr(os, name, one(getattr(os, name)))
    monkeypatch.setattr(os, "listdir", lambda path=".": listdir(real(path)))
    for name in ("rename", "replace"):
        monkeypatch.setattr(os, name, two(getattr(os, name)))
    opened = one(open)
    for module in (builtins, io):
        monkeypatch.setattr(module, "open", opened)


@pytest.fixture(autouse=True)
def no_network() -> Iterator[None]:
    """Tests never reach the network: fetch.py fails unless a test sets its own transport (T19)."""
    import httpx

    from app import fetch

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("network disabled in tests", request=request)

    fetch.set_transport(httpx.MockTransport(refuse))
    yield
    fetch.set_transport(None)


@pytest.fixture
def database(app_env: config.Config) -> config.Config:
    """Migrated SQLite database in the isolated data folder."""
    db.init()
    return app_env


_SINE_ARGS: dict[str, list[str]] = {
    "opus": ["-c:a", "libopus", "-b:a", "96k"],
    "m4a": ["-c:a", "aac", "-b:a", "128k"],
    "mp3": ["-c:a", "libmp3lame", "-q:a", "0"],
}


@pytest.fixture(scope="session")
def _sine_cache(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not installed")
    out = tmp_path_factory.mktemp("sine")
    files: dict[str, Path] = {}
    for fmt, codec in _SINE_ARGS.items():
        dst = out / f"sine.{fmt}"
        subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=1000:sample_rate=48000:duration=3",
                "-af",
                "volume=-20dB",
                *codec,
                str(dst),
            ],
            check=True,
            timeout=60,
        )
        files[fmt] = dst
    return files


@pytest.fixture
def sine_files(_sine_cache: dict[str, Path], tmp_path: Path) -> dict[str, Path]:
    """Fresh copies of 3 s 1 kHz sine files: {"opus": Path, "m4a": Path, "mp3": Path}."""
    dst_dir = tmp_path / "sine"
    dst_dir.mkdir()
    return {fmt: Path(shutil.copy2(src, dst_dir / src.name)) for fmt, src in _sine_cache.items()}
