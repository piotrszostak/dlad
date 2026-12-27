"""GET /api/system/status: the same checks as `dlad doctor` plus mode and folders (T08)."""

from __future__ import annotations

import asyncio
import importlib.metadata
import logging
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from fastapi import APIRouter

from app import paths, pool, pot, settings
from app.config import APP_VERSION, get_config

log = logging.getLogger("dlad.api.system")
router = APIRouter()

CACHE_TTL_S = 30.0
TOOL_TIMEOUT_S = 10.0
VERSIONS_TIMEOUT_S = 10.0
DENO_MIN = (2, 3, 0)

_cache: tuple[float, dict] | None = None


def _run_version(argv: list[str]) -> str | None:
    """First output line of `<program> <flag>`; None when missing or failing."""
    exe = shutil.which(argv[0])
    if exe is None:
        return None
    try:
        proc = subprocess.run(
            [exe, *argv[1:]],
            capture_output=True,
            text=True,
            timeout=TOOL_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    lines = (proc.stdout or proc.stderr).strip().splitlines()
    return lines[0] if lines else None


def parse_ffmpeg_version(line: str | None) -> str | None:
    m = re.search(r"ffmpeg version (\S+)", line or "")
    return m.group(1) if m else None


def parse_deno_version(line: str | None) -> str | None:
    m = re.search(r"deno (\d+\.\d+\.\d+)", line or "")
    return m.group(1) if m else None


def version_tuple(version: str) -> tuple[int, ...]:
    return tuple(int(p) for p in re.findall(r"\d+", version)[:3])


def _tools() -> dict:
    ffmpeg = parse_ffmpeg_version(_run_version(["ffmpeg", "-version"]))
    deno = parse_deno_version(_run_version(["deno", "--version"]))
    try:
        ytmusicapi: str | None = importlib.metadata.version("ytmusicapi")
    except importlib.metadata.PackageNotFoundError:
        ytmusicapi = None
    return {
        "ffmpeg": {"ok": ffmpeg is not None, "version": ffmpeg},
        "deno": {
            "ok": deno is not None and version_tuple(deno) >= DENO_MIN,
            "version": deno,
            "min": ".".join(map(str, DENO_MIN)),
        },
        "ytmusicapi": {"ok": ytmusicapi is not None, "version": ytmusicapi},
    }


async def _versions() -> dict | None:
    try:
        return await asyncio.wait_for(pool.get_pool().versions(), timeout=VERSIONS_TIMEOUT_S)
    except Exception:
        log.debug("pool.versions() unavailable", exc_info=True)
        return None


async def _cached_checks() -> dict:
    """Program versions are cached for CACHE_TTL_S (they spawn processes)."""
    global _cache
    now = time.monotonic()
    if _cache is not None and now - _cache[0] < CACHE_TTL_S:
        return _cache[1]
    tools, versions = await asyncio.gather(asyncio.to_thread(_tools), _versions())
    result = {"tools": tools, "versions": versions}
    _cache = (now, result)
    return result


def reset_cache() -> None:
    """For tests."""
    global _cache
    _cache = None


def _folder(path: Path, role: str) -> dict:
    exists = path.is_dir()
    try:
        free = paths.free_space(path) if exists else None
    except OSError:
        free = None
    return {
        "path": str(path),
        "role": role,
        "exists": exists,
        "writable": exists and os.access(path, os.W_OK | os.X_OK),
        "free": free,
    }


@router.get("/system/status")
async def get_system_status() -> dict:
    cfg = get_config()
    checks = await _cached_checks()
    folders = [_folder(cfg.library, "library")]
    folders += [_folder(p, "extra") for p in cfg.allowed_roots if p != cfg.library]
    return {
        "app_version": APP_VERSION,
        "mode": cfg.mode,
        "port": cfg.port,
        "folders": folders,
        "data_dir": _folder(cfg.data_dir, "data"),
        "versions": checks["versions"],
        "tools": checks["tools"],
        "cookies": {"present": settings.cookie_file() is not None},
        # == T24: PO token gateway status (reads files only) ==
        "pot": pot.status(cfg.data_dir),
    }
