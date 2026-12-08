"""Settings and presets (T08).

Settings keys (with defaults in DEFAULT_SETTINGS) and preset data:
    preset data = {"name", "format", "template": str|None (None = inherit global),
                   "target_root": str|None (None = library), "sponsorblock": bool,
                   "replaygain": bool, "ydl_extra": dict}
"""

from __future__ import annotations

from pathlib import Path

from app.models import TEMPLATE_DEFAULT, TEMPLATE_FLAT

DEFAULT_SETTINGS: dict = {
    "default_format": "opus",
    "template": TEMPLATE_DEFAULT,
    "default_preset": "album-opus",
    "cover_sources_order": ["coverartarchive", "itunes", "deezer", "youtube"],
    "replaygain": True,
    "sponsorblock_categories": ["music_offtopic"],
    "parallel_albums": 1,  # 1 or 2
    "parallel_tracks": 3,
    "rate_limit_bps": None,
    "retries": 5,
    "queue_autostart": True,
    "download_immediately": False,
    "collision_policy": "skip",
}

BUILTIN_PRESETS: list[dict] = [
    {
        "id": "album-opus",
        "name": "Album opus",
        "data": {
            "format": "opus",
            "template": None,
            "target_root": None,
            "sponsorblock": True,
            "replaygain": True,
            "ydl_extra": {},
        },
    },
    {
        "id": "album-mp3-car",
        "name": "Album mp3 do auta",
        "data": {
            "format": "mp3",
            "template": TEMPLATE_FLAT,
            "target_root": None,
            "sponsorblock": True,
            "replaygain": True,
            "ydl_extra": {},
        },
    },
]


def get_settings() -> dict:
    raise NotImplementedError


def update_settings(patch: dict) -> dict:
    """Validate and store; raises ValueError with a Polish message."""
    raise NotImplementedError


def list_presets() -> list[dict]:
    """[{"id", "name", "builtin", "position", "data"}]"""
    raise NotImplementedError


def get_preset(preset_id: str) -> dict | None:
    raise NotImplementedError


def save_preset(preset: dict) -> dict:
    raise NotImplementedError


def delete_preset(preset_id: str) -> None:
    raise NotImplementedError


def resolve_job_options(preset_id: str | None, overrides: dict | None = None) -> dict:
    """Effective options for a job: {"preset_id", "format", "template", "target_root",
    "sponsorblock": list[str]|None, "replaygain", "ydl_extra", "collision_policy"}.

    Template inheritance: preset template or the global one. target_root must be allowed.
    """
    raise NotImplementedError


def validate_ydl_extra(options: dict) -> dict:
    """Whitelist with type checks; raises ValueError (Polish) for forbidden keys/types."""
    raise NotImplementedError


def cookie_file() -> Path | None:
    """Path of cookies.txt when it exists (never returned by the API)."""
    raise NotImplementedError
