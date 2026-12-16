"""T26: cookies and other secrets (API, logs, file permissions), log redaction."""

from __future__ import annotations

import logging
import os
import re
import stat
from pathlib import Path

import pytest
from fastapi.routing import APIRoute

from app import db, jobs, settings
from app.main import create_app
from app.worker import download
from tests.api_client import api_client

SECRET = "SECRETVALUE0123456789"
COOKIES = (
    "# Netscape HTTP Cookie File\n"
    f".youtube.com\tTRUE\t/\tTRUE\t2000000000\tSID\t{SECRET}\n"
    f"#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t2000000000\t__Secure-3PSID\t{SECRET}2\n"
)


def _mode(path: Path) -> int:
    return stat.S_IMODE(os.stat(path).st_mode)


def _upload(client, body: str = COOKIES):
    return client.post("/api/settings/cookies", files={"file": ("cookies.txt", body.encode())})


# --------------------------------------------------------------------------- cookies file


def test_cookie_file_is_0600_even_with_a_permissive_umask(database) -> None:
    old = os.umask(0)
    try:
        with api_client() as client:
            assert _upload(client).status_code == 200
    finally:
        os.umask(old)
    assert _mode(database.cookies_path) == 0o600
    leftovers = [p for p in database.data_dir.iterdir() if p.name.endswith(".tmp")]
    assert leftovers == []


def test_replacing_a_cookie_file_keeps_0600(database) -> None:
    with api_client() as client:
        _upload(client)
        os.chmod(database.cookies_path, 0o644)  # someone loosened it
        _upload(client)
    assert _mode(database.cookies_path) == 0o600


def test_cookie_upload_through_a_symlink_does_not_write_elsewhere(database, tmp_path: Path) -> None:
    victim = tmp_path / "victim.txt"
    victim.write_text("keep")
    database.data_dir.mkdir(parents=True, exist_ok=True)
    database.cookies_path.symlink_to(victim)
    with api_client() as client:
        assert _upload(client).status_code == 200
    assert victim.read_text() == "keep"  # the link itself was replaced, not followed


@pytest.mark.parametrize(
    "body",
    [
        "x" * (settings.MAX_COOKIES_BYTES + 1),
        "\x00" + COOKIES,
        f"not a cookie file {SECRET}\n",
        f".youtube.com\tTRUE\t/\tmaybe\t0\tSID\t{SECRET}\n",
        "# only comments\n",
    ],
)
def test_bad_cookie_uploads_are_refused_without_echoing_content(database, body: str) -> None:
    with api_client() as client:
        r = _upload(client, body)
    assert r.status_code == 400
    assert SECRET not in r.text
    assert not database.cookies_path.exists()


def test_cookie_values_never_appear_in_any_api_response_or_log(database, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    fresh = create_app()
    with api_client(fresh) as client:
        assert _upload(client).status_code == 200
        urls = [
            f"/api{r.path}"
            for m in fresh.state.api_modules
            for r in m.router.routes
            if isinstance(r, APIRoute)
            and "GET" in r.methods
            and "{" not in r.path
            and r.path != "/events"
        ]
        assert "/api/system/status" in urls and "/api/settings" in urls
        for url in urls:
            body = client.get(url).text
            assert SECRET not in body, url
        status = client.get("/api/system/status").json()
        assert status["cookies"] == {"present": True}
        assert str(database.cookies_path) not in client.get("/api/settings").text
    assert SECRET not in caplog.text


def test_settings_validation_error_does_not_echo_values(database) -> None:
    with api_client() as client:
        r = client.put("/api/settings", json={"template": f"{SECRET}\x00"})
    assert r.status_code == 400
    assert SECRET not in r.text


# --------------------------------------------------------------------------- permissions


@pytest.mark.xfail(
    strict=True,
    reason="S-05: data folder is 0755 and dlad.sqlite3 is 0644 (history, links, paths readable by other users)",
)
def test_data_folder_and_database_are_private(database) -> None:
    db.init()
    assert _mode(database.data_dir) & 0o077 == 0
    assert _mode(database.db_path) & 0o077 == 0


def test_nothing_in_the_data_folder_is_world_writable(database) -> None:
    db.init()
    with api_client() as client:
        _upload(client)
    for path in [database.data_dir, *database.data_dir.rglob("*")]:
        assert _mode(path) & 0o002 == 0, path


def test_extractor_info_files_and_http_cache_files_are_private(database, monkeypatch) -> None:
    """The yt-dlp info.json can hold stream URLs and cookies; mkstemp keeps it 0600."""
    from app.worker import extract

    monkeypatch.setattr(
        extract,
        "_extract",
        lambda payload, emit, extra: {"id": "abc", "extractor_key": "Youtube", "cookies": SECRET},
    )
    out = extract.extract_full({"cache_dir": str(database.cache_dir), "url": "x"}, lambda e: None)
    assert _mode(Path(out["info_path"])) == 0o600


# --------------------------------------------------------------------------- redaction

_SIG = "AOq0QJ8wRgIhAKsecretsig"


@pytest.mark.parametrize("redact", [jobs.redact, download.redact])
@pytest.mark.parametrize(
    "text",
    [
        f"GET https://rr1---sn-abc.googlevideo.com/videoplayback?expire=1&sig={_SIG}&lsig=x HTTP/1.1",
        f"HTTP Error 403: Forbidden (https://rr1.googlevideo.com/videoplayback?sig={_SIG})",
        f"url='https://rr1.googlevideo.com/videoplayback?sig={_SIG}'",
        f"<https://rr1.googlevideo.com/videoplayback?sig={_SIG}>",
        f"see https://rr1.googlevideo.com/videoplayback?sig={_SIG}.",
        f"https://user:{_SIG}@example.com/x",
        f"https://rr1.googlevideo.com/a?x=1\nhttps://rr2.googlevideo.com/b?sig={_SIG}",
        f"https://www.youtube.com/watch?v=dQw4w9WgXcQ&si={_SIG}",
    ],
)
def test_stream_url_parameters_are_removed_from_messages(redact, text: str) -> None:
    assert _SIG not in redact(text)


def test_job_log_redaction_hides_cookie_headers() -> None:
    for text in (f"Cookie: SID={SECRET}", f"set-cookie: SID={SECRET}; Path=/", f"cookie={SECRET}"):
        assert SECRET not in jobs.redact(text)


@pytest.mark.xfail(
    strict=True,
    reason="S-09: Cookie/Authorization in dict-style header dumps and in worker messages are not redacted",
)
@pytest.mark.parametrize(
    "redact,text",
    [
        (jobs.redact, f"headers {{'Cookie': '{SECRET}', 'User-Agent': 'x'}}"),
        (jobs.redact, f'http_headers: {{"Cookie": "{SECRET}"}}'),
        (download.redact, f"Cookie: SID={SECRET}"),
        (download.redact, f"Authorization: Bearer {SECRET}"),
    ],
)
def test_cookie_headers_in_other_spellings_are_redacted(redact, text: str) -> None:
    assert SECRET not in redact(text)


def test_job_log_file_goes_through_redaction(database) -> None:
    manager = jobs.JobManager(resume=False)
    manager._log("job1", f"Cookie: SID={SECRET}")
    manager._log("job1", f"GET https://x.googlevideo.com/v?sig={_SIG}")
    text = (database.logs_dir / "job1.log").read_text(encoding="utf-8")
    assert SECRET not in text and _SIG not in text
    assert re.search(r"x\.googlevideo\.com", text)
