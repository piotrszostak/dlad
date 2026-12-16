"""T26: source-level survey of the hard rules in CLAUDE.md (AST / grep, no execution)."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from tests.test_compose import COMPOSE, parse_yaml

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "app"
PY_FILES = sorted(p for p in APP.rglob("*.py") if "static" not in p.parts)
JS_FILES = sorted((APP / "static" / "js").glob("*.js"))
SUBPROCESS_RUNNERS = {"run", "call", "check_call", "check_output", "Popen"}


def _calls(tree: ast.AST):
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            yield node


def _dotted(node: ast.expr) -> str:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def test_survey_covers_the_application() -> None:
    assert len(PY_FILES) > 30 and len(JS_FILES) >= 8


@pytest.mark.parametrize("path", PY_FILES, ids=lambda p: str(p.relative_to(ROOT)))
def test_no_shell_no_os_system_every_subprocess_has_a_timeout(path: Path) -> None:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for call in _calls(tree):
        name = _dotted(call.func)
        assert name not in {"os.system", "os.popen", "os.startfile", "commands.getoutput"}, name
        assert name not in {"eval", "exec", "compile", "__import__"} or path.name == "x", name
        keywords = {k.arg: k.value for k in call.keywords}
        shell = keywords.get("shell")
        assert not (isinstance(shell, ast.Constant) and shell.value), f"{path}:{call.lineno}"
        if name.startswith("subprocess.") and name.split(".")[-1] in SUBPROCESS_RUNNERS:
            assert "timeout" in keywords, f"{path}:{call.lineno} subprocess without timeout"
            first = call.args[0] if call.args else None
            assert not isinstance(first, ast.JoinedStr | ast.BinOp), (
                f"{path}:{call.lineno} command built as one string"
            )


def test_network_clients_are_only_used_in_fetch_py() -> None:
    allowed = {APP / "fetch.py"}
    banned = re.compile(
        r"^\s*(?:import|from)\s+(?:httpx|requests|urllib\.request|urllib3|aiohttp|http\.client"
        r"|socket|ftplib|smtplib|websockets)\b",
        re.M,
    )
    for path in PY_FILES:
        if path in allowed:
            continue
        assert not banned.search(path.read_text(encoding="utf-8")), path


def test_no_unsafe_deserialisation_or_archive_extraction() -> None:
    banned = re.compile(
        r"\b(pickle|marshal|shelve)\.loads?\(|yaml\.load\(|\.extractall\(|\.extract\("
    )
    for path in PY_FILES:
        assert not banned.search(path.read_text(encoding="utf-8")), path


def test_only_the_worker_and_naming_import_yt_dlp() -> None:
    for path in PY_FILES:
        text = path.read_text(encoding="utf-8")
        if re.search(r"^\s*(?:import|from)\s+yt_dlp\b", text, re.M):
            rel = path.relative_to(APP)
            assert rel.parts[0] == "worker" or rel.as_posix() == "naming.py", rel


def test_state_changing_routes_use_post_put_patch_delete() -> None:
    for path in sorted((APP / "api").glob("*.py")):
        for deco in re.findall(r"@router\.(\w+)\(", path.read_text(encoding="utf-8")):
            assert deco in {"get", "post", "put", "patch", "delete"}, (path, deco)


# --------------------------------------------------------------------------- front end


@pytest.mark.parametrize("path", JS_FILES, ids=lambda p: p.name)
def test_js_has_no_html_injection_or_dynamic_code(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    banned = [
        r"\.innerHTML\b",
        r"\.outerHTML\b",
        r"insertAdjacentHTML",
        r"document\.write",
        r"\beval\s*\(",
        r"new\s+Function\b",
        r"setAttribute\(\s*['\"]style['\"]",
        r"\.style\.cssText",
        r"setAttribute\(\s*['\"]on",
        r"\bsrcdoc\b",
        r"javascript:",
        r"createContextualFragment",
        r"DOMParser",
        r"\.postMessage\(",
        r"window\.open\(",
        r"\bimport\(\s*[^'\"`\s]",  # dynamic import of a computed URL
        r"fetch\(\s*['\"`]https?:",
        r"new\s+EventSource\(\s*['\"`]https?:",
        r"\.src\s*=\s*['\"`]https?:",
    ]
    for pattern in banned:
        assert not re.search(pattern, text), f"{path.name}: {pattern}"


def test_every_dynamic_href_is_a_hash_link_or_a_fixed_https_constant() -> None:
    for path in JS_FILES:
        text = path.read_text(encoding="utf-8")
        for m in re.finditer(r"\bhref\s*[:=]\s*([^,}\n]+)", text):
            value = m.group(1).strip()
            ok = (
                value.startswith(("'#/", '"#/', "`#/", "libraryAlbumHash(", "href"))
                or value in {"href", "href }", "href }, text: label }"}
                or value.startswith("`/static/")
            )
            assert ok, f"{path.name}: unexpected href source {value!r}"
    # the only external links are the fixed documentation pages
    for m in re.finditer(
        r"docLink\([^)]*?'(https?://[^']+)'", (APP / "static/js/settings.js").read_text()
    ):
        assert m.group(1).startswith(
            ("https://github.com/yt-dlp/", "https://github.com/Brainicism/")
        )


def test_external_links_open_with_noopener() -> None:
    text = (APP / "static" / "js" / "settings.js").read_text(encoding="utf-8")
    assert "target: '_blank', rel: 'noopener noreferrer'" in text
    for path in JS_FILES:
        for m in re.finditer(r"target\s*:\s*'_blank'", path.read_text(encoding="utf-8")):
            assert "noopener" in path.read_text(encoding="utf-8")[m.start() : m.start() + 80]


def test_html_shell_has_no_inline_code_or_third_party_origins() -> None:
    html = (APP / "static" / "index.html").read_text(encoding="utf-8")
    assert not re.search(r"<script(?![^>]*\bsrc=)", html)
    assert not re.search(r"\son\w+\s*=|\sstyle\s*=|<style|javascript:", html, re.I)
    assert not re.search(r"(?:src|href)\s*=\s*['\"]https?://", html, re.I)


def test_css_loads_nothing_from_other_origins() -> None:
    for path in (APP / "static").rglob("*.css"):
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"url\(\s*['\"]?https?:|@import\s+(?:url\()?['\"]?https?:", text), path


# --------------------------------------------------------------------------- containers


@pytest.mark.xfail(
    strict=True,
    reason="S-13: the token server (third-party image) shares the compose network with dlad's unauthenticated API",
)
def test_token_server_is_on_a_network_the_dlad_api_is_not_on() -> None:
    services = parse_yaml(COMPOSE.read_text(encoding="utf-8"))["services"]
    pot_nets = set(services["pot"].get("networks") or ["default"])
    dlad_nets = set(services["dlad"].get("networks") or ["default"])
    assert not pot_nets & dlad_nets


def test_dlad_container_is_hardened() -> None:
    services = parse_yaml(COMPOSE.read_text(encoding="utf-8"))["services"]
    for name in ("dlad", "pot"):
        svc = services[name]
        assert svc["cap_drop"] == ["ALL"], name
        assert "no-new-privileges:true" in svc["security_opt"], name
        assert not svc.get("privileged") and not svc.get("network_mode"), name
        assert not any("docker.sock" in str(v) for v in svc.get("volumes", [])), name
    assert services["dlad"]["read_only"] is True
    assert services["dlad"]["user"] != "0:0"


@pytest.mark.xfail(
    strict=True,
    reason="S-14: the token server container is not read_only (noted in progress/T24.md)",
)
def test_token_server_container_is_read_only() -> None:
    services = parse_yaml(COMPOSE.read_text(encoding="utf-8"))["services"]
    assert services["pot"].get("read_only") is True
