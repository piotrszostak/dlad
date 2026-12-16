"""T26: SQL / path / header injection through query strings and path parameters."""

from __future__ import annotations

import pytest

from app import db

PAYLOADS = [
    "' OR 1=1 --",
    "'; DROP TABLE jobs; --",
    "%' ESCAPE '\\' UNION SELECT 1,2,3 --",
    "\\",
    "%",
    "_",
    "\x00",
    "../../etc/passwd",
    "%2e%2e%2f",
    "a" * 5000,
    "\ud800".encode("utf-8", "surrogatepass").decode("utf-8", "replace"),
    "1; ATTACH DATABASE '/tmp/x' AS x",
]


@pytest.mark.parametrize("payload", PAYLOADS)
def test_query_parameters_never_reach_sql_or_cause_server_errors(
    database, lenient_client, payload: str
) -> None:
    tables_before = {
        r["name"] for r in db.query("SELECT name FROM sqlite_master WHERE type='table'")
    }
    client = lenient_client
    if True:
        for url, params in (
            ("/api/jobs", {"q": payload}),
            ("/api/jobs", {"state": payload}),
            ("/api/jobs", {"cursor": payload}),
            ("/api/library", {"q": payload}),
            ("/api/library", {"cursor": payload}),
            ("/api/library", {"filter": payload}),
            ("/api/library/folders", {"q": payload}),
            ("/api/events", {"topics": payload}),
        ):
            r = client.get(url, params=params)
            assert r.status_code < 500, (url, params, r.status_code)
    tables_after = {
        r["name"] for r in db.query("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert tables_after == tables_before


_PATH_PAYLOADS = ["..", "%2e%2e", "1 OR 1=1", "0x1", "-1", "x'y", "1.5", "9" * 18]


def _path_urls(payload: str) -> tuple[str, ...]:
    return (
        f"/api/jobs/{payload}",
        f"/api/jobs/{payload}/log",
        f"/api/library/{payload}",
        f"/api/library/{payload}/tracks/{payload}/audio",
        f"/api/preview/{payload}",
        f"/api/covers/{payload}/thumb",
        f"/api/covers/{payload}/full",
    )


@pytest.mark.parametrize("payload", _PATH_PAYLOADS)
def test_path_parameters_never_cause_server_errors(database, lenient_client, payload: str) -> None:
    for url in _path_urls(payload):
        r = lenient_client.get(url)
        assert r.status_code < 500, (url, r.status_code)


@pytest.mark.xfail(
    strict=True,
    reason="S-16: an integer id above 2**63 raises OverflowError in sqlite3 (HTTP 500)",
)
def test_oversized_integer_ids_are_a_clean_404(database, lenient_client) -> None:
    for url in _path_urls("9" * 40)[2:4]:
        assert lenient_client.get(url).status_code < 500, url
