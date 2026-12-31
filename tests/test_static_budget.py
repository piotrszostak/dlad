"""Frontend budget and safety rules (T15): size of JS + CSS, no HTML injection APIs."""

from __future__ import annotations

import gzip
import re
from pathlib import Path

from fastapi.testclient import TestClient

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"
BUDGET_BYTES = 100 * 1024
FORBIDDEN = re.compile(
    r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|setAttribute\(\s*['\"]style['\"]"
)


def _files(*suffixes: str) -> list[Path]:
    return sorted(p for p in STATIC.rglob("*") if p.is_file() and p.suffix in suffixes)


def test_js_and_css_within_budget() -> None:
    files = _files(".js", ".css")
    assert files, "no frontend files found"
    # Budget counts bytes sent to the browser: the server gzips static files (user decision
    # 2026-12-09, docs/decyzje.md).
    total = sum(len(gzip.compress(p.read_bytes(), 9)) for p in files)
    assert total < BUDGET_BYTES, f"JS + CSS gzip = {total} B (limit {BUDGET_BYTES} B)"


def test_static_files_are_served_gzipped(database) -> None:
    from tests.api_client import api_client

    with api_client() as client:
        r = client.get("/static/js/ui.js", headers={"Accept-Encoding": "gzip"})
    assert r.status_code == 200
    assert r.headers.get("content-encoding") == "gzip"


def test_no_html_injection_in_js() -> None:
    offenders = [
        f"{p.relative_to(STATIC)}:{n}"
        for p in _files(".js")
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), start=1)
        if FORBIDDEN.search(line)
    ]
    assert not offenders, f"forbidden DOM APIs: {offenders}"


def test_no_inline_scripts_or_styles_in_html() -> None:
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert "<style" not in html
    assert " style=" not in html
    assert re.search(r"<script(?![^>]*\bsrc=)", html) is None


def test_icons_are_symbols() -> None:
    svg = (STATIC / "icons.svg").read_text(encoding="utf-8")
    for name in ("download", "queue", "library", "settings"):
        assert f'<symbol id="{name}"' in svg
    assert "ISC" in svg


def test_ui_mock_serves_screen_and_preview() -> None:
    from tests.ui_mock import create_mock_app

    with TestClient(create_mock_app(), base_url="http://127.0.0.1:8766") as client:
        index = client.get("/")
        assert index.status_code == 200
        assert "default-src 'self'" in index.headers["content-security-policy"]
        token = client.cookies.get("dlad_csrf")
        assert token
        assert client.get("/static/js/app.js").headers["content-type"].startswith("text/javascript")
        assert client.post("/api/preview", json={"url": "https://youtu.be/x"}).status_code == 403
        headers = {"X-CSRF-Token": token}
        res = client.post("/api/preview", json={"url": "https://youtu.be/x"}, headers=headers)
        assert res.status_code == 202
        preview = client.get(f"/api/preview/{res.json()['id']}").json()
        assert preview["tracks"] and preview["paths"]
        channel = client.post(
            "/api/preview", json={"url": "https://www.youtube.com/@x"}, headers=headers
        )
        assert channel.status_code == 409
        assert channel.json()["detail"]["code"] == "is_channel"


def test_static_files_revalidate_after_update(database) -> None:
    # Modules are imported by plain relative URLs, so a browser must revalidate them on every
    # load (ETag -> 304) or it keeps running old code after an update.
    from tests.api_client import api_client

    with api_client() as client:
        for url in ("/", "/static/js/app.js", "/static/style.css", "/static/icons.svg"):
            r = client.get(url)
            assert r.status_code == 200, url
            assert r.headers.get("cache-control") == "no-cache", url
        first = client.get("/static/js/ui.js")
        again = client.get("/static/js/ui.js", headers={"If-None-Match": first.headers["etag"]})
    assert again.status_code == 304


def test_tab_icon_is_linked_and_served(database) -> None:
    from tests.api_client import api_client

    with api_client() as client:
        assert (
            '<link rel="icon" href="/static/favicon.svg" type="image/svg+xml">'
            in client.get("/").text
        )
        icon = client.get("/static/favicon.svg")
    assert icon.status_code == 200
    assert icon.headers["content-type"].startswith("image/svg+xml")


def _palette(css: str, selector: str) -> dict[str, str]:
    block = css.split(f"\n{selector} {{", 1)[1].split("\n}", 1)[0]
    return dict(re.findall(r"--([\w-]+): (#[0-9a-f]{6});", block))


def _contrast(a: str, b: str) -> float:
    def luminance(color: str) -> float:
        parts = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in parts)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_text_is_readable_in_both_themes() -> None:
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    light, dark = _palette(css, ":root"), _palette(css, ':root[data-theme="dark"]')
    assert light.keys() == dark.keys()  # no light colour left over in the dark theme
    pairs = [(fg, bg) for fg in ("fg", "fg-2", "fg-3", "warn") for bg in ("bg", "bg-2", "bg-3")]
    pairs += [
        ("fg", "bg-4"),
        ("fg-2", "bg-4"),
        ("accent-fg", "accent"),
        ("accent-fg", "accent-hover"),
    ]
    pairs += [("accent-fg", "warn")]
    for name, colors in (("light", light), ("dark", dark)):
        for fg, bg in pairs:
            ratio = _contrast(colors[fg], colors[bg])
            assert ratio >= 4.5, f"{name}: --{fg} on --{bg} = {ratio:.2f}"
        assert _contrast(colors["focus"], colors["bg"]) >= 3, name


def test_theme_is_set_before_the_first_paint() -> None:
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    script = '<script src="/static/js/theme.js"></script>'  # not a module: modules run too late
    assert html.index(script) < html.index('rel="stylesheet"')
