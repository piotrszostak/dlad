"""Interface language: Polish (the source texts) or English.

Every text shown to the user is written in Polish in the code and wrapped:

    tr("Plik już istnieje: {path}.", path=rel)      translated now
    N_("Za mało miejsca na dysku.")                 constant, translated later with tr(CONST)
    plural(n, "utwór", "utwory", "utworów")         the right word form, without the number

The Polish text is the key of the English catalogs `app/locales/en/<area>.json`
(plural key: "utwór|utwory|utworów" -> "track|tracks"). The browser has its own copy of
this scheme in static/js/i18n.js. tests/test_i18n.py finds texts without a translation.

Which language: the user's choice (setting `language`), and for "auto" the browser of the
current request, then the browser that last changed something (jobs resumed after a
restart), then the system locale (`python -m app.cli`). Task and helper processes get the
language from the pool.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Mapping
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.config import data_dir

log = logging.getLogger("dlad.i18n")

LANGUAGES = ("pl", "en")
LANGUAGE_CHOICES = ("auto", *LANGUAGES)
CATALOG_DIR = Path(__file__).parent / "locales" / "en"
_LOCALE_VARS = ("DLAD_LANG", "LC_ALL", "LC_MESSAGES", "LANG")

_request_lang: ContextVar[str | None] = ContextVar("dlad_request_lang", default=None)
_choice = "auto"
_seen: str | None = None  # language of the browser that last changed something


# ---------------------------------------------------------------- choosing


def _state_file() -> Path:
    """One line "<choice> <seen>"; the `dlad` script reads the first word."""
    return data_dir() / "language"


def _store() -> None:
    path = _state_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{_choice} {_seen or '-'}\n", encoding="utf-8")
    except OSError as exc:
        log.warning("Cannot write %s: %s", path, exc)


def startup(choice: str) -> None:
    """Called once by the server and the CLI, with the stored setting."""
    global _seen
    try:
        words = _state_file().read_text(encoding="utf-8").split()
    except (OSError, UnicodeDecodeError):
        words = []
    _seen = words[1] if len(words) > 1 and words[1] in LANGUAGES else None
    set_choice(choice)


def set_choice(choice: str) -> None:
    """The `language` setting changed: "auto", "pl" or "en"."""
    global _choice
    _choice = choice
    _store()


def use(lang: str) -> None:
    """Fix the language of this process (task and helper processes); stores nothing."""
    global _choice
    _choice = lang


def reset() -> None:
    """For tests: forget everything learned at run time."""
    global _choice, _seen
    _choice, _seen = "auto", None
    _request_lang.set(None)


def from_accept_language(header: str | None) -> str | None:
    """ "pl" when Polish is the browser's first language, "en" for any other, None without one."""
    best, best_q = "", 0.0
    for part in (header or "").split(","):
        tag, _, params = part.strip().partition(";")
        name, _, value = params.strip().partition("=")
        try:
            q = float(value) if name.strip() == "q" else 1.0
        except ValueError:
            continue
        if tag.strip() and q > best_q:
            best, best_q = tag.strip().lower(), q
    if not best or best == "*":
        return None
    return "pl" if best.split("-")[0] == "pl" else "en"


def enter_request(accept_language: str | None, *, changes_state: bool) -> None:
    """Set the language for the current request and the tasks it starts."""
    global _seen
    lang = from_accept_language(accept_language)
    _request_lang.set(lang)
    if changes_state and lang is not None and lang != _seen:
        _seen = lang
        _store()


def _system_language(env: Mapping[str, str] = os.environ) -> str:
    value = next((env[var] for var in _LOCALE_VARS if env.get(var)), "")
    return "pl" if value.lower().startswith("pl") else "en"


def current() -> str:
    if _choice in LANGUAGES:
        return _choice
    return _request_lang.get() or _seen or _system_language()


# ---------------------------------------------------------------- translating


@lru_cache(maxsize=1)
def _catalog() -> dict[str, str]:
    merged: dict[str, str] = {}
    for path in sorted(CATALOG_DIR.glob("*.json")):
        merged.update(json.loads(path.read_text(encoding="utf-8")))
    return merged


@lru_cache(maxsize=1)
def _reverse_catalog() -> dict[str, str]:
    return {en: pl for pl, en in _catalog().items() if "{" not in pl and "|" not in pl}


def N_(text: str) -> str:  # noqa: N802 - the usual gettext name
    """Mark a constant for the catalog; translate it with tr() where it is shown."""
    return text


def tr(text: str, /, **params: Any) -> str:
    out = _catalog().get(text, text) if current() == "en" else text
    return out.format(**params) if params else out


def plural(n: int, one: str, few: str, many: str) -> str:
    """The word form for `n` (without the number)."""
    if current() == "en":
        forms = _catalog().get(f"{one}|{few}|{many}")
        if forms is not None:
            singular, plural_form = forms.split("|")
            return singular if n == 1 else plural_form
    if n == 1:
        return one
    return few if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else many


def begins_like(text: str, template: str) -> bool:
    """True when `text` was made from `template` in either language (compared up to the first {)."""
    versions = (template, _catalog().get(template, template))
    return any(text.startswith(v.split("{", 1)[0]) for v in versions)


def localize(stored: str | None) -> str | None:
    """A sentence stored in the database, in the current language when it has no variables.

    Stored sentences keep the language they were written in (docs/decyzje.md 2026-12-26);
    fixed ones can still be found in the catalog in both directions.
    """
    if stored is None:
        return None
    table = _catalog() if current() == "en" else _reverse_catalog()
    return table.get(stored, stored)
