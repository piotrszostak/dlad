"""T26: attempts to bypass the Host / Origin / CSRF middleware and the "GET changes nothing" rule."""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app import db
from app.main import app, create_app
from app.security import CSRF_COOKIE, CSRF_HEADER, check_request, new_token
from tests.api_client import api_client

ROOT = Path(__file__).resolve().parents[2]
GOOD_HOST = "127.0.0.1:8765"
GOOD_ORIGIN = "http://127.0.0.1:8765"


def _headers(**extra: str) -> dict[str, str]:
    token = new_token()
    base = {
        "host": GOOD_HOST,
        "origin": GOOD_ORIGIN,
        "cookie": f"{CSRF_COOKIE}={token}",
        CSRF_HEADER.lower(): token,
    }
    base.update(extra)
    return base


def test_baseline_headers_are_accepted() -> None:
    assert check_request("POST", _headers()) is None


@pytest.mark.parametrize(
    "host",
    [
        "",
        "127.0.0.1",
        "127.0.0.1:8765.evil.example",
        "127.0.0.1:8765@evil.example",
        "evil.example:8765",
        "evil.example#127.0.0.1:8765",
        "127.0.0.1:8765, evil.example",
        "127.0.0.1:8765\tevil.example",
        "127.0.0.1:08765",
        "127.0.0.1:8765:8765",
        "[::1]:8765",
        "localhost.:8765",
        "127.1:8765",
        "2130706433:8765",
        "0x7f.1:8765",
        "127.0.0.1.nip.io:8765",
        "LOCALHOST.evil.example:8765",
    ],
)
def test_host_variants_are_rejected(host: str) -> None:
    result = check_request("GET", {"host": host})
    assert result is not None and result[1] == "bad_host"


@pytest.mark.parametrize(
    "origin",
    [
        "",
        "null",
        "http://127.0.0.1:8765/",
        "http://127.0.0.1:8765.evil.example",
        "http://evil.example#@127.0.0.1:8765",
        "http://evil.example",
        "https://127.0.0.1:8765",
        "http://127.0.0.1:8766",
        "http://localhost:3000",
        "http://127.0.0.1",
        "http://127.0.0.1:8765, http://evil.example",
        "file://",
    ],
)
@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE"])
def test_origin_variants_are_rejected_for_every_unsafe_method(method: str, origin: str) -> None:
    result = check_request(method, _headers(origin=origin))
    assert result is not None and result[1] == "bad_origin"


@pytest.mark.parametrize(
    "cookie_token,header_token",
    [
        ("a" * 32, "b" * 32),
        ("a" * 31, "a" * 31),  # too short to be one of ours
        ("a" * 129, "a" * 129),
        ("a b" + "a" * 32, "a b" + "a" * 32),
        ("", ""),
        ("a" * 32, ""),
        ("../" + "a" * 32, "../" + "a" * 32),
    ],
)
def test_csrf_token_variants_are_rejected(cookie_token: str, header_token: str) -> None:
    result = check_request(
        "POST",
        _headers(cookie=f"{CSRF_COOKIE}={cookie_token}", **{CSRF_HEADER.lower(): header_token}),
    )
    assert result is not None and result[1] == "csrf"


def test_csrf_cookie_planted_by_another_localhost_service_is_not_enough() -> None:
    """Cookies ignore ports: a page on http://localhost:3000 can set `dlad_csrf` itself, but the
    browser then sends `Origin: http://localhost:3000`, which is refused."""
    token = new_token()
    result = check_request(
        "POST",
        _headers(
            origin="http://localhost:3000",
            cookie=f"{CSRF_COOKIE}={token}",
            **{CSRF_HEADER.lower(): token},
        ),
    )
    assert result is not None and result[1] == "bad_origin"


def test_duplicate_cookie_cannot_smuggle_a_second_token() -> None:
    good, evil = new_token(), new_token()
    result = check_request(
        "POST",
        _headers(
            cookie=f"{CSRF_COOKIE}={evil}; {CSRF_COOKIE}={good}", **{CSRF_HEADER.lower(): good}
        ),
    )
    # Either answer is fine as long as both sides agree on ONE value; the point is that a
    # request carrying two different values is not accepted for a third one.
    third = check_request(
        "POST",
        _headers(
            cookie=f"{CSRF_COOKIE}={evil}; {CSRF_COOKIE}={good}",
            **{CSRF_HEADER.lower(): new_token()},
        ),
    )
    assert third is not None and third[1] == "csrf"
    assert result is None or result[1] == "csrf"


def test_websocket_connections_are_refused(database) -> None:
    from starlette.websockets import WebSocketDisconnect

    with TestClient(app, base_url=GOOD_ORIGIN) as client:
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect("/api/events"):
                pass


def test_method_override_headers_do_not_turn_a_get_into_a_write(database) -> None:
    with TestClient(app, base_url=GOOD_ORIGIN) as client:
        r = client.get(
            "/api/presets",
            headers={"X-HTTP-Method-Override": "DELETE", "X-Method-Override": "DELETE"},
        )
    assert r.status_code == 200


def test_cors_headers_are_never_sent(database) -> None:
    """No CORS: a foreign page cannot read any response, even of a GET it could trigger."""
    with api_client() as client:
        r = client.get("/api/settings", headers={"Origin": "http://evil.example"})
        pre = client.options(
            "/api/settings",
            headers={
                "Origin": "http://evil.example",
                "Access-Control-Request-Method": "PUT",
            },
        )
    assert "access-control-allow-origin" not in r.headers
    assert pre.status_code == 403
    assert "access-control-allow-origin" not in pre.headers


@pytest.mark.parametrize(
    "path",
    [
        "/static/../main.py",
        "/static/%2e%2e/main.py",
        "/static/js/..%2f..%2fmain.py",
        "/static/js/%2e%2e/%2e%2e/main.py",
        "/static//etc/passwd",
        "/static/..%5cmain.py",
        "/static/js/app.js%00.png",
    ],
)
def test_static_files_do_not_escape_the_static_folder(database, path: str) -> None:
    with api_client() as client:
        r = client.get(path)
    assert b"create_app" not in r.content and b"root:" not in r.content
    assert r.status_code in (400, 404)


def test_openapi_and_docs_are_not_exposed(database) -> None:
    with api_client() as client:
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert client.get(path).status_code == 404


def test_listen_address_is_loopback_in_native_mode_and_published_on_loopback_in_compose() -> None:
    unit = (ROOT / "packaging" / "dlad.service").read_text(encoding="utf-8")
    assert "--host 127.0.0.1" in unit
    compose = (ROOT / "packaging" / "compose.yaml").read_text(encoding="utf-8")
    ports = re.findall(r'^\s+- "([^"]*:\$\{DLAD_PORT\}:\d+)"', compose, re.M)
    assert ports and all(p.startswith("127.0.0.1:") for p in ports)
    # The token server never publishes a port on the host.
    pot_block = compose.split("  pot:")[1]
    assert "ports:" not in pot_block


# --------------------------------------------------------------------------- GET changes nothing


def _snapshot(root: Path) -> dict[str, str]:
    """Hash of every row of every table except the caches, plus all library files."""
    state: dict[str, str] = {}
    tables = [
        r["name"]
        for r in db.query(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    ]
    for name in tables:
        if name in {"http_cache", "covers", "preview_cache"}:
            continue
        rows = db.query(f"SELECT * FROM {name}")  # noqa: S608 (names come from sqlite_master)
        digest = hashlib.sha256(repr([tuple(r) for r in rows]).encode()).hexdigest()
        state[f"db:{name}"] = digest
    for dirpath, _dirs, files in os.walk(root):
        for f in files:
            p = Path(dirpath) / f
            state[f"file:{p}"] = f"{p.stat().st_size}:{p.stat().st_mtime_ns}"
    return state


_SKIP_GET = {"/api/events"}  # endless stream


def _fill(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "1", path)


def _api_routes(fresh) -> list[tuple[str, set[str]]]:
    """(path with /api prefix, methods) of every API route, read from the routers."""
    out: list[tuple[str, set[str]]] = []
    for module in fresh.state.api_modules:
        for r in module.router.routes:
            if isinstance(r, APIRoute):
                out.append((f"/api{r.path}", set(r.methods)))
    return out


def test_no_get_route_changes_application_state(database, tmp_path: Path) -> None:
    fresh = create_app()
    get_routes = [p for p, m in _api_routes(fresh) if "GET" in m and p not in _SKIP_GET]
    assert len(get_routes) >= 15  # the survey really found the API
    library = database.library
    with api_client(fresh) as client:
        before = _snapshot(library)
        before_db = {k: v for k, v in before.items() if k.startswith("db:")}
        for route in get_routes:
            url = _fill(route)
            query = "?q=a" if "folders" in url else ""
            client.get(url + query)
        after = _snapshot(library)
    # The scan started at startup writes library tables; compare everything else strictly.
    ignore = {"db:library_albums", "db:library_tracks", "db:library_scan", "db:update_state"}
    for key, value in before_db.items():
        if key in ignore:
            continue
        assert after[key] == value, f"GET changed {key}"
    assert {k: v for k, v in before.items() if k.startswith("file:")} == {
        k: v for k, v in after.items() if k.startswith("file:")
    }


def test_every_mutating_route_is_not_a_get() -> None:
    """Static survey: routes that can change state are POST/PUT/PATCH/DELETE only."""
    fresh = create_app()
    for path, methods in _api_routes(fresh):
        if "GET" in methods:
            assert not re.search(
                r"(delete|remove|start|cancel|retry|apply|move|install|scan|clear)", path
            ), path


# --------------------------------------------------------------------------- headers


def test_csp_has_every_directive_required_by_the_specification() -> None:
    from app.security import CSP

    directives = {d.split()[0]: d.split()[1:] for d in CSP.split("; ")}
    assert directives["default-src"] == ["'self'"]
    assert directives["script-src"] == ["'self'"]
    assert directives["style-src"] == ["'self'"]
    assert directives["img-src"] == ["'self'", "blob:"]
    assert directives["media-src"] == ["'self'"]
    assert directives["connect-src"] == ["'self'"]
    assert directives["frame-ancestors"] == ["'none'"]
    assert directives["object-src"] == ["'none'"]
    assert directives["base-uri"] == ["'none'"]
    assert "'unsafe-inline'" not in CSP and "'unsafe-eval'" not in CSP and "*" not in CSP
    assert "data:" not in CSP and "http:" not in CSP


@pytest.mark.parametrize(
    "method,path,status",
    [
        ("GET", "/", 200),
        ("GET", "/nope", 404),
        ("GET", "/api/nope", 404),
        ("GET", "/static/js/app.js", 200),
        ("GET", "/static/missing.js", 404),
        ("GET", "/api/settings", 200),
        ("GET", "/api/jobs/not-there/log", 404),
        ("POST", "/api/jobs", 422),
        ("DELETE", "/api/settings/cookies", 200),
        ("GET", "/api/library/999/tracks/999/audio", 404),
    ],
)
def test_security_headers_are_on_every_kind_of_response(
    database, method: str, path: str, status: int
) -> None:
    from app.security import CSP

    with api_client() as client:
        r = client.request(method, path, json={} if method == "POST" else None)
    assert r.status_code == status, r.text
    assert r.headers["content-security-policy"] == CSP
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert r.headers["x-frame-options"] == "DENY"


def test_rejected_requests_also_carry_the_headers(database) -> None:
    from app.security import CSP

    with TestClient(app, base_url="http://evil.example:8765") as client:
        r = client.post("/api/settings/cookies")
    assert r.status_code == 400
    assert r.headers["content-security-policy"] == CSP
    assert r.headers["x-content-type-options"] == "nosniff"


def test_api_error_responses_do_not_leak_tracebacks_or_paths(
    database, lenient_client, monkeypatch
) -> None:
    from app import library

    async def broken(album_id: int) -> dict:
        raise RuntimeError(f"boom in {database.data_dir}/app/x.py")

    monkeypatch.setattr(library, "get_album", broken)
    r = lenient_client.get("/api/library/1")
    assert r.status_code == 500
    assert (
        "Traceback" not in r.text and "/app/" not in r.text and str(database.data_dir) not in r.text
    )
