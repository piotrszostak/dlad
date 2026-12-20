"""XDG paths and configuration written by the `dlad` script (TOML).

Config file: ${XDG_CONFIG_HOME:-~/.config}/dlad/config.toml

    mode = "native"            # "native" | "container"
    port = 8765                # external port (also checked in the Host header)
    library = "/home/me/Music"
    folders = ["/run/media/me/USB"]   # additional writable folders
    mb_contact = "me@example.com"     # optional, MusicBrainz User-Agent

Environment overrides: DLAD_PORT (external port), DLAD_BIND (listen address),
DLAD_MODE, DLAD_BLOCKED_PEERS (comma-separated IP addresses whose connections
are refused; compose sets the token server's address, S-13).
"""

from __future__ import annotations

import ipaddress
import os
import tomllib
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Literal

APP_NAME = "dlad"
APP_VERSION = "0.1.0"
DEFAULT_PORT = 8765


def _xdg(var: str, fallback: str) -> Path:
    value = os.environ.get(var)
    if value and os.path.isabs(value):
        return Path(value)
    return Path.home() / fallback


def default_library() -> Path:
    """Library used without `library` in config.toml; `dlad install` proposes the same."""
    return _xdg("XDG_MUSIC_DIR", "Music") / APP_NAME


def data_dir() -> Path:
    return _xdg("XDG_DATA_HOME", ".local/share") / APP_NAME


def config_dir() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / APP_NAME


@dataclass(frozen=True)
class Config:
    mode: Literal["native", "container"]
    port: int
    library: Path
    folders: tuple[Path, ...]
    mb_contact: str | None
    data_dir: Path
    config_dir: Path
    bind_host: str = "127.0.0.1"
    blocked_peers: tuple[ipaddress.IPv4Address | ipaddress.IPv6Address, ...] = ()
    extra: dict = field(default_factory=dict)

    @property
    def allowed_roots(self) -> list[Path]:
        """Folders the app may write music to (library first)."""
        roots = [self.library, *self.folders]
        seen: list[Path] = []
        for r in roots:
            if r not in seen:
                seen.append(r)
        return seen

    @property
    def db_path(self) -> Path:
        return self.data_dir / "dlad.sqlite3"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def tmp_dir(self) -> Path:
        """Temporary job folders for removable/slow targets."""
        return self.data_dir / "tmp"

    @property
    def cookies_path(self) -> Path:
        return self.data_dir / "cookies.txt"

    @property
    def pylib_dir(self) -> Path:
        return self.data_dir / "pylib"

    @property
    def config_file(self) -> Path:
        return self.config_dir / "config.toml"


def _blocked_peers(value: str) -> tuple[ipaddress.IPv4Address | ipaddress.IPv6Address, ...]:
    try:
        return tuple(ipaddress.ip_address(v.strip()) for v in value.split(",") if v.strip())
    except ValueError as exc:
        raise ValueError(f"DLAD_BLOCKED_PEERS: {exc}") from exc


def load_config() -> Config:
    cdir = config_dir()
    raw: dict = {}
    cfile = cdir / "config.toml"
    if cfile.is_file():
        with cfile.open("rb") as fh:
            raw = tomllib.load(fh)

    mode = os.environ.get("DLAD_MODE") or raw.get("mode") or "native"
    if mode not in ("native", "container"):
        mode = "native"
    port_env = os.environ.get("DLAD_PORT")
    port = int(port_env) if port_env and port_env.isdigit() else int(raw.get("port", DEFAULT_PORT))
    library = Path(raw.get("library") or default_library()).expanduser()
    folders = tuple(Path(p).expanduser() for p in raw.get("folders", []) if p)
    contact = raw.get("mb_contact") or None
    bind = os.environ.get("DLAD_BIND") or ("0.0.0.0" if mode == "container" else "127.0.0.1")
    known = {"mode", "port", "library", "folders", "mb_contact"}
    return Config(
        mode=mode,  # type: ignore[arg-type]
        port=port,
        library=library,
        folders=folders,
        mb_contact=contact,
        data_dir=data_dir(),
        config_dir=cdir,
        bind_host=bind,
        blocked_peers=_blocked_peers(os.environ.get("DLAD_BLOCKED_PEERS", "")),
        extra={k: v for k, v in raw.items() if k not in known},
    )


@lru_cache(maxsize=1)
def get_config() -> Config:
    """Process-wide configuration (read once at startup)."""
    return load_config()


def reset_config_cache() -> None:
    """For tests: forget the cached configuration."""
    get_config.cache_clear()
