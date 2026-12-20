"""PO token gateway (T24): the one allowed yt-dlp plugin and its on/off state.

Off by default (user decision 2026-12-13). `dlad pot on` installs the plugin with
pip into <data_dir>/pot/plugin/<PLUGIN_NAME>/ (wheel only, pinned version and
hash), starts the token server and writes <data_dir>/pot/enabled with the
server address. The worker (app/worker/entry.py) then points yt-dlp's plugin
search at <data_dir>/pot/plugin and nothing else; the server only reads the
state for GET /api/system/status. This module never imports yt_dlp.

Sources checked 2026-12-13:
- https://pypi.org/project/bgutil-ytdlp-pot-provider/ : 2.0.2 released
  2026-10-07, wheel bgutil_ytdlp_pot_provider-2.0.2-py3-none-any.whl (sha256
  below), GPLv3, needs yt-dlp >= 2025.05.22.
- https://github.com/Brainicism/bgutil-ytdlp-pot-provider (README, tag 2.0.2):
  HTTP server on port 4416, plugin address via the extractor argument
  `youtubepot-bgutilhttp:base_url` (default http://127.0.0.1:4416, read only
  from extractor args in plugin/yt_dlp_plugins/extractor/getpot_bgutil_http.py).
- https://hub.docker.com/r/brainicism/bgutil-ytdlp-pot-provider/tags : tag
  2.0.2-deno (server/Dockerfile stage server_deno, binds 0.0.0.0:4416 inside
  the container, runs as user deno).
- `dlad` and packaging/compose.yaml read the pins from this file / repeat the
  image tag; tests/test_pot.py keeps them equal.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import re
from dataclasses import asdict, dataclass
from pathlib import Path

PLUGIN_NAME = "bgutil-ytdlp-pot-provider"
PLUGIN_VERSION = "2.0.2"
PLUGIN_SHA256 = "4f488008d25a715837df79472aad06ea052d20e14ad3a02609bbb0fbd746b8be"
# Digest of the multi-arch index of tag 2.0.2-deno, read 2026-12-20 from the Docker Hub
# registry API (registry-1.docker.io, Docker-Content-Digest of the manifest).
# The `dlad` script reads these constants line by line: keep each on one line.
SERVER_IMAGE = "docker.io/brainicism/bgutil-ytdlp-pot-provider:2.0.2-deno@sha256:addc137188b8f2be54b17bb0a919a3847cd417d143162e74d2fe9b410e586bcd"
# Native server: source of the same release (git tag, full commit SHA).
SERVER_REPO = "https://github.com/Brainicism/bgutil-ytdlp-pot-provider.git"
# Full SHA of tag 2.0.2, from `git ls-remote <SERVER_REPO> refs/tags/2.0.2`, 2026-12-20.
SERVER_COMMIT = "26475e9d3665b972c4aeb83b4dbaafcf64b88438"
SERVER_PORT = 4416
# Extractor-args key of the plugin's HTTP provider (lower case, as yt-dlp looks it up).
PROVIDER_ARG_KEY = "youtubepot-bgutilhttp"
DEFAULT_BASE_URL = f"http://127.0.0.1:{SERVER_PORT}"
# Native: user service on localhost. Container: compose service `pot` (not published).
ALLOWED_BASE_URLS = frozenset({DEFAULT_BASE_URL, f"http://pot:{SERVER_PORT}"})

_DIST_INFO = f"{PLUGIN_NAME.replace('-', '_')}-{PLUGIN_VERSION}.dist-info"
_PACKAGE = "yt_dlp_plugins"


def pot_dir(data_dir: Path) -> Path:
    return data_dir / "pot"


def plugin_root(data_dir: Path) -> Path:
    """Folder given to yt-dlp as its only plugin directory."""
    return pot_dir(data_dir) / "plugin"


def flag_file(data_dir: Path) -> Path:
    return pot_dir(data_dir) / "enabled"


class PluginError(Exception):
    """The plugin folder is not exactly the pinned plugin."""


def _record_entries(dist_info: Path) -> dict[str, str]:
    """RECORD of the wheel: relative path -> "sha256=<urlsafe b64>" (may be empty)."""
    text = (dist_info / "RECORD").read_text(encoding="utf-8")
    return {row[0]: row[1] for row in csv.reader(io.StringIO(text)) if row}


def _file_hash(path: Path) -> str:
    digest = hashlib.sha256(path.read_bytes()).digest()
    return "sha256=" + base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def verify_plugin(data_dir: Path) -> Path:
    """Check the plugin folder; return the plugin root for yt-dlp or raise PluginError.

    Allowed: plugin/<PLUGIN_NAME>/ with only `yt_dlp_plugins/` and the pinned
    dist-info; every file in `yt_dlp_plugins/` (outside __pycache__, whose
    sourceless .pyc files Python never imports) listed in RECORD with a matching
    hash. Symlinks anywhere are refused.
    """
    root = plugin_root(data_dir)
    if root.is_symlink() or not root.is_dir():
        raise PluginError("wtyczka nie jest zainstalowana")
    children = sorted(p.name for p in root.iterdir())
    if children != [PLUGIN_NAME]:
        raise PluginError(f"nieoczekiwana zawartość folderu wtyczek: {', '.join(children)}")
    install = root / PLUGIN_NAME
    if install.is_symlink() or not install.is_dir():
        raise PluginError("wtyczka nie jest zainstalowana")
    entries = {p.name for p in install.iterdir()}
    if _DIST_INFO not in entries:
        raise PluginError(f"brak {PLUGIN_NAME} {PLUGIN_VERSION}")
    if entries != {_PACKAGE, _DIST_INFO}:
        raise PluginError(f"nieoczekiwane pliki: {', '.join(sorted(entries - {_DIST_INFO}))}")
    try:
        record = _record_entries(install / _DIST_INFO)
    except (OSError, csv.Error, UnicodeDecodeError) as exc:
        raise PluginError("nie da się odczytać listy plików wtyczki") from exc
    for path in sorted((install / _PACKAGE).rglob("*")):
        if path.is_symlink():
            raise PluginError(f"dowiązanie w folderze wtyczki: {path.name}")
        rel = path.relative_to(install)
        if path.is_dir() or "__pycache__" in rel.parts:
            continue
        expected = record.get(rel.as_posix())
        if not expected or _file_hash(path) != expected:
            raise PluginError(f"plik spoza wtyczki: {rel.as_posix()}")
    return root


def read_base_url(data_dir: Path) -> str | None:
    """Server address from the `enabled` file; None when off or not allowed."""
    flag = flag_file(data_dir)
    if flag.is_symlink() or not flag.is_file():
        return None
    try:
        text = flag.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return text if text in ALLOWED_BASE_URLS else None


def worker_plugin(data_dir: Path) -> tuple[Path, str] | None:
    """(plugin root, server address) when the gateway is on and the plugin checks out."""
    base_url = read_base_url(data_dir)
    if base_url is None:
        return None
    try:
        return verify_plugin(data_dir), base_url
    except (PluginError, OSError):
        return None


@dataclass(frozen=True)
class PotStatus:
    enabled: bool
    plugin: str
    version: str
    plugin_ok: bool
    problem: str | None


def status(data_dir: Path) -> dict:
    """What GET /api/system/status reports (reads files only, changes nothing)."""
    flag = flag_file(data_dir)
    enabled = flag.is_file() and not flag.is_symlink()
    problem: str | None = None
    try:
        verify_plugin(data_dir)
        plugin_ok = True
    except (PluginError, OSError) as exc:
        plugin_ok = False
        problem = str(exc) if enabled else None
    if enabled and read_base_url(data_dir) is None:
        problem = problem or "nieprawidłowy adres serwera tokenów (uruchom: dlad pot on)"
    if problem and re.search(r"[\x00-\x1f]", problem):
        problem = "nieprawidłowa zawartość folderu wtyczki"
    return asdict(
        PotStatus(
            enabled=enabled and plugin_ok and problem is None,
            plugin=PLUGIN_NAME,
            version=PLUGIN_VERSION,
            plugin_ok=plugin_ok,
            problem=problem,
        )
    )
