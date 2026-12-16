"""Fixtures for the T26 security review tests (no network, isolated XDG folders)."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator

import pytest

from app import config, pool
from app.worker import entry


class HelperPool:
    """Only the helper process: runs naming in-process (as tests/test_library.py does)."""

    async def helper(self, fn: str, payload: dict) -> dict:
        return await asyncio.to_thread(entry.run_helper, fn, payload)


@pytest.fixture
def helper_pool(database: config.Config) -> Iterator[config.Config]:
    pool.set_pool(HelperPool())  # type: ignore[arg-type]
    yield database
    pool.set_pool(None)


@pytest.fixture
def lenient_client():
    """TestClient (valid Host/Origin/CSRF) that returns 500 instead of re-raising server errors."""
    from fastapi.testclient import TestClient

    from app.main import app
    from app.security import CSRF_COOKIE, CSRF_HEADER, new_token
    from tests.api_client import base_url

    token = new_token()
    client = TestClient(
        app,
        base_url=base_url(),
        headers={"Origin": base_url(), CSRF_HEADER: token},
        raise_server_exceptions=False,
    )
    client.cookies.set(CSRF_COOKIE, token)
    return client
