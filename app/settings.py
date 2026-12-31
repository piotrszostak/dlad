"""Settings and presets (T08).

Settings keys (with defaults in DEFAULT_SETTINGS) and preset data:
    preset data = {"name", "format", "template": str|None (None = inherit global),
                   "target_root": str|None (None = library), "sponsorblock": bool,
                   "replaygain": bool, "ydl_extra": dict}

Storage: table `settings` (one JSON value per key; missing keys use the
defaults) and table `presets`. Built-in presets live in code until edited, so
reading never writes to the database.
"""

from __future__ import annotations

import copy
import os
import re
import secrets
from pathlib import Path
from typing import Any

from app import db, i18n, ydl_options
from app.config import get_config
from app.i18n import N_, tr
from app.models import TEMPLATE_DEFAULT, TEMPLATE_FLAT, Format

COVER_SOURCES = ("coverartarchive", "itunes", "deezer", "youtube")
# yt-dlp SponsorBlock categories (yt_dlp/postprocessor/sponsorblock.py, CATEGORIES,
# yt-dlp 2026.12.06 source, checked 2026-12-08).
SPONSORBLOCK_CATEGORIES = (
    "sponsor",
    "intro",
    "outro",
    "selfpromo",
    "preview",
    "filler",
    "interaction",
    "music_offtopic",
    "hook",
    "poi_highlight",
    "chapter",
)
# yt-dlp marks these but never removes them from the audio.
SPONSORBLOCK_NOT_CUT = frozenset({"poi_highlight", "chapter"})
# Default: cut everything that can be cut (user decision 2026-12-13, docs/decyzje.md).
SPONSORBLOCK_CUT_CATEGORIES = tuple(
    c for c in SPONSORBLOCK_CATEGORIES if c not in SPONSORBLOCK_NOT_CUT
)

DEFAULT_SETTINGS: dict = {
    "language": "auto",  # "auto" (browser), "pl" or "en"; see app/i18n.py
    "default_format": "opus",
    "template": TEMPLATE_DEFAULT,
    "default_preset": "album-opus",
    "cover_sources_order": ["coverartarchive", "itunes", "deezer", "youtube"],
    "replaygain": True,
    "sponsorblock_categories": list(SPONSORBLOCK_CUT_CATEGORIES),
    "parallel_albums": 1,  # 1 or 2
    "parallel_tracks": 3,
    "rate_limit_bps": None,
    "retries": 5,
    "download_immediately": False,
    "collision_policy": "skip",
    "release_discs": "single",  # among equal MusicBrainz editions: "single" or "multi"
    # E-mail in the MusicBrainz User-Agent; until set here, the one in config.toml counts
    # (dlad install asked for it before 2026-12-31).
    "mb_contact": "",
}

BUILTIN_PRESETS: list[dict] = [
    {
        "id": "album-opus",
        "name": N_("Album opus"),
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
        "name": N_("Album mp3 do auta"),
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

RELEASE_DISCS = ("single", "multi")
COLLISION_POLICIES = ("skip", "overwrite", "number")
FALLBACK_PRESET = "album-opus"
MAX_TEMPLATE_LEN = 500
MAX_FIELD_WIDTH = 255
_FIELD_WIDTH_RE = re.compile(r"%\([^)]*\)[-+ #0]*(\d*)(?:\.(\d*))?")
_FORMATS = tuple(f.value for f in Format)
_PRESET_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}\Z")
# The address goes into an HTTP header comment: printable ASCII, no spaces or parentheses.
_EMAIL_RE = re.compile(r"[!-'*-?A-~]+@[A-Za-z0-9.-]+\.[A-Za-z0-9-]+")
MAX_EMAIL_LEN = 254
_PRESET_DATA_KEYS = ("format", "template", "target_root", "sponsorblock", "replaygain", "ydl_extra")


# ------------------------------------------------------------------ type checks


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return (_is_int(value) or isinstance(value, float)) and value == value  # rejects NaN


def _int_in(name: str, value: Any, lo: int, hi: int) -> int:
    if not _is_int(value) or not lo <= value <= hi:
        raise ValueError(
            tr("„{name}” musi być liczbą całkowitą od {lo} do {hi}.", name=name, lo=lo, hi=hi)
        )
    return int(value)


def _number_in(name: str, value: Any, lo: float, hi: float) -> float:
    if not _is_number(value) or not lo <= value <= hi:
        raise ValueError(
            tr("„{name}” musi być liczbą od {lo:g} do {hi:g}.", name=name, lo=lo, hi=hi)
        )
    return float(value)


def _bool(name: str, value: Any) -> bool:
    if not isinstance(value, bool):
        raise ValueError(tr("„{name}” musi mieć wartość tak/nie.", name=name))
    return value


def _choice(name: str, value: Any, allowed: tuple[str, ...]) -> str:
    if value not in allowed:
        raise ValueError(
            tr(
                "Nieprawidłowa wartość „{name}”: dozwolone {items}.",
                name=name,
                items=", ".join(allowed),
            )
        )
    return str(value)


def validate_template(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(tr("Szablon nazwy nie może być pusty."))
    if len(value) > MAX_TEMPLATE_LEN or "\x00" in value:
        raise ValueError(tr("Szablon nazwy jest za długi albo zawiera niedozwolone znaki."))
    # A field width like %(album)50000s makes yt-dlp's formatter spin past the helper's
    # time limit; no path component is longer than 255 bytes anyway.
    for m in _FIELD_WIDTH_RE.finditer(value):
        if any(n and int(n) > MAX_FIELD_WIDTH for n in m.groups()):
            raise ValueError(
                tr(
                    "Szerokość pola w szablonie nazwy może mieć najwyżej {max_field_width}.",
                    max_field_width=MAX_FIELD_WIDTH,
                )
            )
    return value


def _email(value: Any) -> str:
    """A trimmed address; empty = none."""
    text = value.strip() if isinstance(value, str) else None
    if text is None or len(text) > MAX_EMAIL_LEN or (text and not _EMAIL_RE.fullmatch(text)):
        raise ValueError(tr("To nie wygląda na adres e-mail. Wpisz go w postaci nazwa@domena.pl."))
    return text


def _str_list(name: str, value: Any, allowed: tuple[str, ...], *, nonempty: bool) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError(tr("„{name}” musi być listą.", name=name))
    if len(set(value)) != len(value):
        raise ValueError(tr("„{name}” zawiera powtórzenia.", name=name))
    unknown = [v for v in value if v not in allowed]
    if unknown:
        raise ValueError(
            tr("Nieznane wartości w „{name}”: {items}.", name=name, items=", ".join(unknown))
        )
    if nonempty and not value:
        raise ValueError(tr("„{name}” nie może być pusta.", name=name))
    return list(value)


# ---------------------------------------------------------------------- settings


def _validate_setting(key: str, value: Any) -> Any:
    match key:
        case "language":
            return _choice(key, value, i18n.LANGUAGE_CHOICES)
        case "default_format":
            return _choice(key, value, _FORMATS)
        case "template":
            return validate_template(value)
        case "default_preset":
            if not isinstance(value, str) or get_preset(value) is None:
                raise ValueError(tr("Wybrany zestaw ustawień nie istnieje."))
            return value
        case "cover_sources_order":
            return _str_list(key, value, COVER_SOURCES, nonempty=True)
        case "sponsorblock_categories":
            return _str_list(key, value, SPONSORBLOCK_CATEGORIES, nonempty=False)
        case "replaygain" | "download_immediately":
            return _bool(key, value)
        case "parallel_albums":
            return _int_in(key, value, 1, 2)
        case "parallel_tracks":
            return _int_in(key, value, 1, 8)
        case "rate_limit_bps":
            return None if value is None else _int_in(key, value, 1024, 10**10)
        case "retries":
            return _int_in(key, value, 0, 50)
        case "collision_policy":
            return _choice(key, value, COLLISION_POLICIES)
        case "release_discs":
            return _choice(key, value, RELEASE_DISCS)
        case "mb_contact":
            return _email(value)
    raise ValueError(tr("Nieznane ustawienie „{key}”.", key=key))


def get_settings() -> dict:
    result = copy.deepcopy(DEFAULT_SETTINGS)
    result["mb_contact"] = (get_config().mb_contact or "").strip()
    for row in db.query("SELECT key, value FROM settings"):
        if row["key"] in result:
            result[row["key"]] = db.loads(row["value"])
    return result


def update_settings(patch: dict) -> dict:
    """Validate and store; raises ValueError with a Polish message."""
    if not isinstance(patch, dict):
        raise ValueError(tr("Nieprawidłowe dane ustawień."))
    clean = {key: _validate_setting(key, value) for key, value in patch.items()}
    with db.tx() as conn:
        for key, value in clean.items():
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, db.dumps(value)),
            )
    if "language" in clean:
        i18n.set_choice(clean["language"])
    return get_settings()


# ----------------------------------------------------------------------- presets


def is_builtin(preset_id: str) -> bool:
    return any(p["id"] == preset_id for p in BUILTIN_PRESETS)


def _row_to_preset(row: Any) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "builtin": bool(row["builtin"]) or is_builtin(row["id"]),
        "position": row["position"],
        "data": db.loads(row["data"], {}),
    }


def list_presets() -> list[dict]:
    """[{"id", "name", "builtin", "position", "data"}]"""
    stored = {r["id"]: _row_to_preset(r) for r in db.query("SELECT * FROM presets")}
    result: list[dict] = []
    for index, preset in enumerate(BUILTIN_PRESETS):
        if preset["id"] not in stored:
            result.append(
                {
                    "id": preset["id"],
                    "name": tr(preset["name"]),
                    "builtin": True,
                    "position": index,
                    "data": copy.deepcopy(preset["data"]),
                }
            )
    result.extend(stored.values())
    result.sort(key=lambda p: (p["position"], p["id"]))
    return result


def get_preset(preset_id: str) -> dict | None:
    for preset in list_presets():
        if preset["id"] == preset_id:
            return preset
    return None


def check_target_root(value: Any) -> str:
    """Return the matching allowed folder (as written in the config) or raise ValueError."""
    if not isinstance(value, str) or not value or not Path(value).expanduser().is_absolute():
        raise ValueError(tr("Folder docelowy musi być pełną ścieżką."))
    wanted = Path(value).expanduser().resolve()
    for root in get_config().allowed_roots:
        if root.expanduser().resolve() == wanted:
            return str(root)
    raise ValueError(
        tr(
            "Folder docelowy musi być jednym z dozwolonych folderów. "
            "Nowy folder dodasz poleceniem: dlad folder add <ścieżka>"
        )
    )


def validate_preset_data(data: Any, base: dict | None = None) -> dict:
    """Merge `data` over `base` (default: the first built-in preset) and validate it."""
    if not isinstance(data, dict):
        raise ValueError(tr("Nieprawidłowe dane zestawu."))
    result = copy.deepcopy(base if base is not None else BUILTIN_PRESETS[0]["data"])
    for key, value in data.items():
        if key == "name":
            continue  # stored next to the data, not inside it
        if key not in _PRESET_DATA_KEYS:
            raise ValueError(tr("Nieznane pole zestawu „{key}”.", key=key))
        result[key] = value
    result["format"] = _choice("format", result.get("format"), _FORMATS)
    if result.get("template") is not None:
        result["template"] = validate_template(result["template"])
    if result.get("target_root") is not None:
        result["target_root"] = check_target_root(result["target_root"])
    result["sponsorblock"] = _bool("sponsorblock", result.get("sponsorblock"))
    result["replaygain"] = _bool("replaygain", result.get("replaygain"))
    extra = result.get("ydl_extra")
    result["ydl_extra"] = validate_ydl_extra({} if extra is None else extra)
    return {key: result.get(key) for key in _PRESET_DATA_KEYS}


def save_preset(preset: dict) -> dict:
    """Create (no or unknown id) or update a preset; returns the stored preset.

    Raises ValueError (Polish) for invalid data.
    """
    if not isinstance(preset, dict):
        raise ValueError(tr("Nieprawidłowe dane zestawu."))
    preset_id = preset.get("id")
    if preset_id is None:
        preset_id = f"p-{secrets.token_hex(4)}"
    elif not isinstance(preset_id, str) or not _PRESET_ID_RE.match(preset_id):
        raise ValueError(tr("Nieprawidłowy identyfikator zestawu."))
    existing = get_preset(preset_id)

    data = preset.get("data") or {}
    if not isinstance(data, dict):
        raise ValueError(tr("Nieprawidłowe dane zestawu."))
    name = preset.get("name", data.get("name"))
    if name is None and existing is not None:
        name = existing["name"]
    if not isinstance(name, str) or not name.strip() or len(name) > 80:
        raise ValueError(tr("Nazwa zestawu musi mieć od 1 do 80 znaków."))
    clean = validate_preset_data(data, existing["data"] if existing else None)

    position = preset.get("position")
    if position is None:
        if existing is not None:
            position = existing["position"]
        else:
            position = max((p["position"] for p in list_presets()), default=-1) + 1
    position = _int_in("position", position, 0, 10_000)

    db.execute(
        "INSERT INTO presets (id, name, data, builtin, position) VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET name = excluded.name, data = excluded.data, "
        "position = excluded.position",
        (preset_id, name.strip(), db.dumps(clean), int(is_builtin(preset_id)), position),
    )
    stored = get_preset(preset_id)
    if stored is None:  # pragma: no cover - just written
        raise RuntimeError("preset not stored")
    return stored


def delete_preset(preset_id: str) -> None:
    """Raises KeyError when missing, ValueError (Polish) for a built-in preset."""
    preset = get_preset(preset_id)
    if preset is None:
        raise KeyError(preset_id)
    if preset["builtin"]:
        raise ValueError(tr("Wbudowanego zestawu nie można usunąć."))
    db.execute("DELETE FROM presets WHERE id = ?", (preset_id,))
    if get_settings()["default_preset"] == preset_id:
        update_settings({"default_preset": FALLBACK_PRESET})


# ------------------------------------------------------------------ job options

_OVERRIDE_KEYS = (*_PRESET_DATA_KEYS, "collision_policy")


def resolve_job_options(preset_id: str | None, overrides: dict | None = None) -> dict:
    """Effective options for a job: {"preset_id", "format", "template", "target_root",
    "sponsorblock": list[str]|None, "replaygain", "ydl_extra", "collision_policy"}.

    Template inheritance: preset template or the global one. target_root must be allowed.
    Overrides (None values are ignored): preset data keys plus "collision_policy";
    "sponsorblock" may be a bool or a list of categories; "ydl_extra" is merged.
    """
    settings = get_settings()
    preset = get_preset(preset_id or settings["default_preset"])
    if preset is None:
        if preset_id is not None:
            raise ValueError(tr("Wybrany zestaw ustawień nie istnieje."))
        preset = get_preset(FALLBACK_PRESET)
        if preset is None:  # pragma: no cover - built-in
            raise RuntimeError("fallback preset missing")
    overrides = {k: v for k, v in (overrides or {}).items() if v is not None}
    unknown = [k for k in overrides if k not in _OVERRIDE_KEYS]
    if unknown:
        raise ValueError(tr("Nieznane opcje zadania: {items}.", items=", ".join(unknown)))
    collision = overrides.pop("collision_policy", settings["collision_policy"])
    sponsorblock_override = overrides.pop("sponsorblock", None)
    ydl_override = overrides.pop("ydl_extra", None)
    data = validate_preset_data(overrides, preset["data"])

    sponsorblock: list[str] | None
    if isinstance(sponsorblock_override, list):
        categories = _str_list(
            "sponsorblock", sponsorblock_override, SPONSORBLOCK_CATEGORIES, nonempty=False
        )
        sponsorblock = categories or None
    else:
        enabled = data["sponsorblock"]
        if sponsorblock_override is not None:
            enabled = _bool("sponsorblock", sponsorblock_override)
        sponsorblock = (list(settings["sponsorblock_categories"]) or None) if enabled else None

    ydl_extra = dict(data["ydl_extra"])
    if ydl_override is not None:
        ydl_extra = validate_ydl_extra({**ydl_extra, **validate_ydl_extra(ydl_override)})

    return {
        "preset_id": preset["id"],
        "format": data["format"],
        "template": data["template"] or settings["template"],
        "target_root": check_target_root(data["target_root"] or str(get_config().library)),
        "sponsorblock": sponsorblock,
        "replaygain": data["replaygain"],
        "ydl_extra": ydl_extra,
        "collision_policy": _choice("collision_policy", collision, COLLISION_POLICIES),
    }


# --------------------------------------------------------------- yt-dlp options

# Option names and types checked in the yt-dlp source: yt_dlp/YoutubeDL.py (class
# docstring, incl. the downloader option list) and yt_dlp/__init__.py for CLI-only
# names (exec_cmd, load_info_filename, plugin_dirs); yt-dlp 2026.12.06, 2026-12-08.
# Only whitelisted keys (app/ydl_options.py, shared with the worker) may come from
# presets; everything else is rejected.
_YDL_INT_OPTIONS = ydl_options.INT_OPTIONS
_YDL_NUMBER_OPTIONS = ydl_options.NUMBER_OPTIONS

# Listed only for a clearer message; anything off the whitelist is rejected anyway.
_YDL_FORBIDDEN = frozenset(
    {
        "exec",
        "exec_cmd",
        "postprocessors",
        "postprocessor_args",
        "external_downloader",
        "external_downloader_args",
        "outtmpl",
        "paths",
        "cookiefile",
        "cookiesfrombrowser",
        "load_info_filename",
        "plugin_dirs",
        "ffmpeg_location",
        "js_runtimes",
        "remote_components",
        "download_archive",
        "proxy",
        "source_address",
        "http_headers",
        "progress_hooks",
        "postprocessor_hooks",
        "match_filter",
        "download_ranges",
        "logger",
    }
)
_PLAYER_CLIENT_RE = re.compile(r"^-?[a-z0-9_]{1,40}\Z")


def _validate_extractor_args(value: Any) -> dict:
    """Only {"youtube": {"player_client": [str, ...]}} is allowed."""
    message = tr("„extractor_args” może zawierać tylko listę klientów YouTube (player_client).")
    if not isinstance(value, dict) or set(value) != {"youtube"}:
        raise ValueError(message)
    youtube = value["youtube"]
    if not isinstance(youtube, dict) or set(youtube) != {"player_client"}:
        raise ValueError(message)
    clients = youtube["player_client"]
    if (
        not isinstance(clients, list)
        or not 1 <= len(clients) <= 10
        or not all(isinstance(c, str) and _PLAYER_CLIENT_RE.match(c) for c in clients)
    ):
        raise ValueError(tr("Nieprawidłowa lista klientów YouTube (player_client)."))
    return {"youtube": {"player_client": list(clients)}}


def validate_ydl_extra(options: dict) -> dict:
    """Whitelist with type checks; raises ValueError (Polish) for forbidden keys/types."""
    if not isinstance(options, dict):
        raise ValueError(tr("Zaawansowane opcje yt-dlp muszą być słownikiem."))
    clean: dict[str, Any] = {}
    for key, value in options.items():
        if not isinstance(key, str):
            raise ValueError(tr("Nieprawidłowa nazwa opcji yt-dlp."))
        if key in _YDL_FORBIDDEN:
            raise ValueError(tr("Opcja yt-dlp „{key}” jest zabroniona.", key=key))
        if key in _YDL_INT_OPTIONS:
            clean[key] = _int_in(key, value, *_YDL_INT_OPTIONS[key])
        elif key in _YDL_NUMBER_OPTIONS:
            clean[key] = _number_in(key, value, *_YDL_NUMBER_OPTIONS[key])
        elif key == ydl_options.EXTRACTOR_ARGS:
            clean[key] = _validate_extractor_args(value)
        else:
            raise ValueError(tr("Opcja yt-dlp „{key}” nie jest dozwolona.", key=key))
    if "max_sleep_interval" in clean:
        if "sleep_interval" not in clean:
            raise ValueError(tr("„max_sleep_interval” wymaga ustawienia „sleep_interval”."))
        if clean["max_sleep_interval"] < clean["sleep_interval"]:
            raise ValueError(tr("„max_sleep_interval” nie może być mniejszy niż „sleep_interval”."))
    return clean


# ----------------------------------------------------------------------- cookies

MAX_COOKIES_BYTES = 1024 * 1024
_NOT_NETSCAPE = N_("To nie jest plik cookies w formacie Netscape (cookies.txt).")


def cookie_file() -> Path | None:
    """Path of cookies.txt when it exists (never returned by the API)."""
    path = get_config().cookies_path
    return path if path.is_file() else None


def validate_cookies_text(raw: bytes) -> str:
    """Simple Netscape cookies.txt check; raises ValueError (Polish)."""
    if len(raw) > MAX_COOKIES_BYTES:
        raise ValueError(tr("Plik cookies jest za duży (limit 1 MB)."))
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(tr("Plik cookies musi być plikiem tekstowym (UTF-8).")) from None
    if "\x00" in text:
        raise ValueError(tr(_NOT_NETSCAPE))
    cookies = 0
    for line in text.splitlines():
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_") :]
        elif not line.strip() or line.lstrip().startswith("#"):
            continue
        fields = line.split("\t")
        if (
            len(fields) != 7
            or fields[1].upper() not in ("TRUE", "FALSE")
            or fields[3].upper() not in ("TRUE", "FALSE")
            or not fields[4].lstrip("-").isdigit()
        ):
            raise ValueError(tr(_NOT_NETSCAPE))
        cookies += 1
    if cookies == 0:
        raise ValueError(tr("Plik cookies nie zawiera żadnych ciasteczek."))
    return text


def save_cookies(raw: bytes) -> Path:
    """Validate and store cookies.txt in the data folder with mode 0600 (atomic replace)."""
    text = validate_cookies_text(raw)
    path = get_config().cookies_path
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return path


def delete_cookies() -> bool:
    """Remove cookies.txt; returns False when there was none."""
    try:
        get_config().cookies_path.unlink()
    except FileNotFoundError:
        return False
    return True
