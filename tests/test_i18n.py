"""Interface language (app/i18n.py, static/js/i18n.js): choosing it and a complete translation."""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

from app import i18n, models, pool, settings
from app.config import data_dir
from app.i18n import plural, tr
from tests.api_client import api_client

ROOT = Path(__file__).resolve().parent.parent
JS_DIR = ROOT / "app" / "static" / "js"
JS_CATALOGS = ROOT / "app" / "static" / "locales" / "en"
POLISH = re.compile("[ąćęłńóśźżĄĆĘŁŃÓŚŹŻ„]")
PLACEHOLDER = re.compile(r"\{[^}]*\}")

# Polish on purpose: folder names and tags must not depend on the language; the rest is
# data used for recognising names, never shown.
PY_NOT_TRANSLATED = {
    "Rozdział ",
    "różni wykonawcy", "ł", "Ł",
}  # fmt: skip
# Names that are the same in both languages.
JS_SAME = {
    "Album", "album", "Format", "Log", "Start", "SponsorBlock", "ReplayGain", "Cookies", "YouTube",
    "YouTube Music", "Deezer", "iTunes", "Cover Art Archive", "Deno", "Menu", "dlad", "yt-dlp",
    "opus", "m4a", "mp3", "kB/s", "1 album", "Polski", "English", "Sponsor", "https://…", "Język / Language",
}  # fmt: skip


def _merged(folder: Path) -> dict[str, str]:
    merged: dict[str, str] = {}
    for path in sorted(folder.glob("*.json")):
        for key, value in json.loads(path.read_text(encoding="utf-8")).items():
            assert merged.get(key, value) == value, f"two translations of {key!r}"
            merged[key] = value
    return merged


# ---------------------------------------------------------------- source texts


def _python_files() -> list[Path]:
    return [p for p in sorted((ROOT / "app").rglob("*.py")) if p.name != "i18n.py"]


def _python_texts() -> tuple[set[str], list[str]]:
    """Catalog keys used in the server code, and the Polish literals that are not wrapped."""
    keys: set[str] = set()
    loose: list[str] = []
    for path in _python_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        skip: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                args = [a for a in node.args if isinstance(a, ast.Constant)]
                if node.func.id in ("tr", "N_") and args:
                    keys.add(args[0].value)
                    skip.add(id(args[0]))
                elif node.func.id == "plural":
                    keys.add("|".join(a.value for a in args[-3:]))
                    skip.update(id(a) for a in args)
            elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
                skip.add(id(node.value))  # docstring
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in skip
                and POLISH.search(node.value)
                and node.value not in PY_NOT_TRANSLATED
                and "\\s*" not in node.value  # a pattern
            ):
                loose.append(f"{path.relative_to(ROOT)}:{node.lineno}: {node.value!r}")
    return keys, loose


_JS_TOKEN = re.compile(r"//[^\n]*|/\*.*?\*/|'(?:[^'\\\n]|\\.)*'|`(?:[^`\\]|\\.)*`", re.S)
_JS_TR = re.compile(r"\btr\($")
_JS_PLURAL = re.compile(r"\b(?:plural|counted)\((?:[^()']|\([^()]*\))*?((?:, '[^']*'){3})\)")
_JS_LABEL = re.compile(
    r"\b(?:text|title|label|hint|placeholder|empty|alt|message)'?: '([^']*[A-Za-z]{2}[^']*)'"
)


def _js_texts() -> tuple[set[str], list[str]]:
    keys: set[str] = set()
    loose: list[str] = []
    for path in sorted(JS_DIR.glob("*.js")):
        if path.name == "i18n.js":
            continue
        source = path.read_text(encoding="utf-8")
        forms: set[str] = set()
        for m in _JS_PLURAL.finditer(source):
            words = re.findall(r"'([^']*)'", m[1])
            keys.add("|".join(words))
            forms.update(words)
        for m in _JS_TOKEN.finditer(source):
            token = m[0]
            if token[0] not in "'`":
                continue
            text = token[1:-1].replace("\\'", "'")
            if _JS_TR.search(source, 0, m.start()):
                keys.add(text)
            elif token[0] == "'" and POLISH.search(text) and text not in forms | JS_SAME:
                loose.append(f"{path.name}: {text!r}")
            elif token[0] == "`":
                plain = re.sub(r"'(?:[^'\\]|\\.)*'", "", text)
                if POLISH.search(plain):
                    loose.append(f"{path.name}: {text!r}")
                keys.update(re.findall(r"\btr\('([^']*)'", text))
        loose += [f"{path.name}: {t!r}" for t in _JS_LABEL.findall(source) if t not in JS_SAME]
    return keys, loose


@pytest.mark.parametrize(
    ("texts", "folder"),
    [(_python_texts, i18n.CATALOG_DIR), (_js_texts, JS_CATALOGS)],
    ids=["server", "browser"],
)
def test_every_text_has_an_english_version(texts, folder: Path) -> None:
    keys, loose = texts()
    catalog = _merged(folder)
    assert loose == [], "wrap these texts in tr()"
    assert sorted(keys - catalog.keys()) == [], "missing in locales/en"
    assert sorted(catalog.keys() - keys) == [], "no longer used"
    for key, value in catalog.items():
        assert not POLISH.search(value), value
        if "|" in key and "{" not in key and "dlad" not in key:
            assert (key.count("|"), value.count("|")) == (2, 1), key
        else:
            assert sorted(PLACEHOLDER.findall(key)) == sorted(PLACEHOLDER.findall(value)), key
        assert key[len(key.rstrip()) :] == value[len(value.rstrip()) :], key


def test_browser_loads_every_catalog() -> None:
    source = (JS_DIR / "i18n.js").read_text(encoding="utf-8")
    areas = re.findall(r"'(\w+)'", re.search(r"const AREAS = \[(.*?)\]", source)[1])
    assert sorted(areas) == sorted(p.stem for p in JS_CATALOGS.glob("*.json"))


def test_every_dlad_message_has_both_languages() -> None:
    calls = re.compile(
        r"\b(?:info|warn|die|status_ok|status_bad|confirm|ask|t) "
        r'"((?:[^"\\]|\\.)*)"(?:(?: | \\\n\t+)"((?:[^"\\]|\\.)*)")?'
    )
    found = 0
    for m in calls.finditer((ROOT / "dlad").read_text(encoding="utf-8")):
        if POLISH.search(m[1]):
            found += 1
            assert "$(" in m[1] or m[2], m[1]  # $(…) hides the second text from this pattern
            assert not POLISH.search(m[2] or ""), m[1]
    assert found > 80


# ---------------------------------------------------------------- choosing the language


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("pl-PL,pl;q=0.9,en-US;q=0.8", "pl"),
        ("en-US,en;q=0.9,pl;q=0.8", "en"),
        ("de-DE,de;q=0.9,pl;q=0.5", "en"),
        ("en;q=0.5,pl;q=0.9", "pl"),
        ("pl;q=x", None),
        ("*", None),
        ("", None),
        (None, None),
    ],
)
def test_language_from_the_browser(header: str | None, expected: str | None) -> None:
    assert i18n.from_accept_language(header) == expected


@pytest.fixture
def client() -> Iterator[object]:
    with api_client() as c:
        yield c


def test_page_and_messages_follow_the_browser(client) -> None:
    en, pl = {"Accept-Language": "en-GB"}, {"Accept-Language": "pl"}
    page = client.get("/", headers=en)
    assert '<html lang="en">' in page.text
    assert "Accept-Language" in page.headers["vary"]
    assert '<html lang="pl">' in client.get("/", headers=pl).text
    missing = "/api/jobs/nope/log"
    en_text = client.get(missing, headers=en).json()["detail"]["message_pl"]
    pl_text = client.get(missing, headers=pl).json()["detail"]["message_pl"]
    assert en_text != pl_text
    assert i18n._catalog()[pl_text] == en_text


def test_own_choice_beats_the_browser(client) -> None:
    pl = {"Accept-Language": "pl"}
    assert client.get("/api/settings").json()["language"] == "auto"
    assert client.put("/api/settings", json={"language": "en"}, headers=pl).status_code == 200
    assert '<html lang="en">' in client.get("/", headers=pl).text
    assert (data_dir() / "language").read_text().split()[0] == "en"
    assert client.put("/api/settings", json={"language": "de"}, headers=pl).status_code == 400
    assert client.put("/api/settings", json={"language": "auto"}, headers=pl).status_code == 200
    assert '<html lang="pl">' in client.get("/", headers=pl).text


def test_background_work_uses_the_last_active_browser(database) -> None:
    i18n.startup("auto")
    i18n.enter_request("en-US", changes_state=False)
    assert not (data_dir() / "language").read_text().startswith("auto en")
    i18n.enter_request("en-US", changes_state=True)
    i18n.reset()  # restart
    i18n.startup(settings.get_settings()["language"])
    assert i18n.current() == "en"


async def test_helper_process_uses_the_language_of_each_call(app_env) -> None:
    workers = pool.WorkerPool()
    try:
        for lang, expected in (("en", "Invalid name template"), ("pl", "Błędny szablon nazwy")):
            i18n.set_choice(lang)
            answer = await workers.helper("naming.preview_template", {"template": "%(nope"})
            assert expected in str(answer)
    finally:
        await workers.stop()


# ---------------------------------------------------------------- translating


def test_translation_and_plural_forms() -> None:
    assert (
        tr("Folder {name} jest już innym albumem.", name="X") == "Folder X jest już innym albumem."
    )
    assert [plural(n, "utwór", "utwory", "utworów") for n in (1, 2, 5, 12, 22)] == [
        "utwór", "utwory", "utworów", "utworów", "utwory",
    ]  # fmt: skip
    i18n.set_choice("en")
    assert (
        tr("Folder {name} jest już innym albumem.", name="X")
        == "The folder X is already another album."
    )
    assert [plural(n, "utwór", "utwory", "utworów") for n in (1, 2)] == ["track", "tracks"]
    assert models.error_message("no_space") == "Not enough disk space."


def test_stored_sentences_are_shown_in_the_current_language_when_possible() -> None:
    stored = "Nie udało się zapisać tagów."
    i18n.set_choice("en")
    assert i18n.localize(stored) == "Could not save the tags."
    assert i18n.localize("Plik już istnieje: a.mp3.") == "Plik już istnieje: a.mp3."
    i18n.set_choice("pl")
    assert i18n.localize("Could not save the tags.") == stored
    assert i18n.localize(None) is None


def test_own_sentences_are_recognised_in_both_languages() -> None:
    from app.library import MISSING_REASON

    english = i18n._catalog()[MISSING_REASON]
    assert i18n.begins_like(english.format(missing=2, word="tracks"), MISSING_REASON)
    assert i18n.begins_like(MISSING_REASON.format(missing=2, word="utworów"), MISSING_REASON)
    assert not i18n.begins_like("inny tytuł", MISSING_REASON)
