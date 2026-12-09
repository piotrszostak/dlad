"""T08: Host / Origin / CSRF middleware, security headers, MIME types."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.security import CSP, CSRF_COOKIE, CSRF_HEADER, new_token
from tests.api_client import api_client, base_url

# A state-changing endpoint owned by T08 that succeeds with an empty patch.
WRITE = ("PUT", "/api/settings")


def _raw(host: str = "127.0.0.1:8765") -> TestClient:
    return TestClient(app, base_url=f"http://{host}")


@pytest.mark.parametrize(
    "host", ["evil.example:8765", "127.0.0.1:9999", "localhost", "attacker.localhost:8765"]
)
def test_foreign_host_rejected(database, host: str) -> None:
    with _raw(host) as client:
        r = client.get("/")
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "bad_host"
    assert r.headers["content-security-policy"] == CSP


@pytest.mark.parametrize("host", ["127.0.0.1:8765", "localhost:8765", "LOCALHOST:8765"])
def test_local_hosts_accepted(database, host: str) -> None:
    with _raw(host) as client:
        assert client.get("/").status_code == 200


def test_external_port_from_env(database, monkeypatch) -> None:
    from app import config

    monkeypatch.setenv("DLAD_PORT", "18080")
    config.reset_config_cache()
    with _raw("127.0.0.1:18080") as client:
        assert client.get("/").status_code == 200
    with _raw("127.0.0.1:8765") as client:
        assert client.get("/").status_code == 400


def test_foreign_origin_rejected(database) -> None:
    with api_client() as client:
        r = client.request(*WRITE, json={}, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "bad_origin"


def test_missing_origin_rejected(database) -> None:
    token = new_token()
    with _raw() as client:
        client.cookies.set(CSRF_COOKIE, token)
        r = client.request(*WRITE, json={}, headers={CSRF_HEADER: token})
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "bad_origin"


def test_missing_token_rejected(database) -> None:
    token = new_token()
    with _raw() as client:
        client.cookies.set(CSRF_COOKIE, token)
        r = client.request(*WRITE, json={}, headers={"Origin": base_url()})
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "csrf"


def test_missing_cookie_rejected(database) -> None:
    with _raw() as client:
        r = client.request(
            *WRITE, json={}, headers={"Origin": base_url(), CSRF_HEADER: new_token()}
        )
    assert r.status_code == 403


def test_token_not_matching_cookie_rejected(database) -> None:
    with api_client() as client:
        r = client.request(*WRITE, json={}, headers={CSRF_HEADER: new_token()})
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "csrf"


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_every_write_method_is_checked(database, method: str) -> None:
    with _raw() as client:
        r = client.request(method, "/api/settings/cookies", headers={"Origin": base_url()})
    assert r.status_code == 403


def test_valid_request_passes(database) -> None:
    with api_client() as client:
        r = client.request(*WRITE, json={"retries": 7})
    assert r.status_code == 200
    assert r.json()["retries"] == 7


def test_localhost_origin_also_accepted(database) -> None:
    with api_client() as client:
        r = client.request(*WRITE, json={}, headers={"Origin": "http://localhost:8765"})
    assert r.status_code == 200


def test_index_sets_csrf_cookie_and_headers(database) -> None:
    with _raw() as client:
        r = client.get("/")
    assert r.status_code == 200
    assert r.headers["content-security-policy"] == CSP
    assert "default-src 'self'" in CSP and "frame-ancestors 'none'" in CSP
    assert "'unsafe-inline'" not in CSP
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "no-referrer"
    cookie = r.headers["set-cookie"]
    assert cookie.startswith(f"{CSRF_COOKIE}=")
    assert "SameSite=Strict" in cookie and "Path=/" in cookie
    assert "httponly" not in cookie.lower()


def test_cookie_not_reissued_when_present(database) -> None:
    with _raw() as client:
        client.cookies.set(CSRF_COOKIE, new_token())
        r = client.get("/")
    assert "set-cookie" not in r.headers


def test_cookie_from_index_works_for_writes(database) -> None:
    with _raw() as client:
        client.get("/")
        token = client.cookies[CSRF_COOKIE]
        r = client.request(*WRITE, json={}, headers={"Origin": base_url(), CSRF_HEADER: token})
    assert r.status_code == 200


def test_api_responses_have_security_headers(database) -> None:
    with api_client() as client:
        r = client.get("/api/settings")
    assert r.headers["content-security-policy"] == CSP
    assert r.headers["x-content-type-options"] == "nosniff"


def test_static_js_mime_type(database) -> None:
    with api_client() as client:
        r = client.get("/static/js/app.js")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/javascript")


def test_static_css_mime_type(database) -> None:
    with api_client() as client:
        r = client.get("/static/style.css")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/css")
