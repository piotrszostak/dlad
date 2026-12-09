"""Test helper (T08): a TestClient that passes the Host, Origin and CSRF checks.

from tests.api_client import api_client

def test_something(database):
    with api_client() as client:
        r = client.post("/api/presets", json={...})
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config import get_config
from app.security import CSRF_COOKIE, CSRF_HEADER, new_token


def base_url() -> str:
    return f"http://127.0.0.1:{get_config().port}"


def api_client(app: FastAPI | None = None, *, token: str | None = None) -> TestClient:
    """TestClient with base_url on the configured port, a matching Origin,
    the `dlad_csrf` cookie and the same token in X-CSRF-Token.

    Use it as a context manager to run the app's startup/shutdown hooks.
    """
    if app is None:
        from app.main import app as main_app

        app = main_app
    token = token or new_token()
    url = base_url()
    client = TestClient(app, base_url=url, headers={"Origin": url, CSRF_HEADER: token})
    client.cookies.set(CSRF_COOKIE, token)
    return client
