"""T09: yt-dlp options, format choice, error codes, download_track/extract_full flow (no network)."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import pytest

from app import models, paths
from app.worker import download, extract

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "ytdlp"


def _fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _payload(tmp_dir: Path, fmt: str = "opus", **extra: Any) -> dict:
    payload = {
        "track_key": "rel1/01-intro",
        "video_id": "dQw4w9WgXcQ",
        "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "format": fmt,
        "tmp_dir": str(tmp_dir),
        "info_path": None,
        "cookiefile": None,
        "rate_limit_bps": None,
        "retries": 5,
        "sponsorblock": None,
        "ydl_extra": {},
    }
    payload.update(extra)
    return payload


@pytest.fixture
def tmp_dir() -> Path:
    path = paths.allowed_roots()[0] / ".dlad-tmp" / "job1"
    path.mkdir(parents=True)
    return path


# ---------------------------------------------------------------- options


@pytest.mark.parametrize(
    ("fmt", "codec", "quality"),
    [("opus", "opus", None), ("m4a", "m4a", None), ("mp3", "mp3", "0")],
)
def test_options_per_format(tmp_dir: Path, fmt: str, codec: str, quality: str | None) -> None:
    opts = download.build_ydl_opts(_payload(tmp_dir, fmt))
    assert opts["format"] == download.FORMAT_SELECTORS[fmt]
    assert opts["postprocessors"] == [
        {"key": "FFmpegExtractAudio", "preferredcodec": codec, "preferredquality": quality}
    ]
    assert opts["final_ext"] == fmt
    assert opts["paths"] == {"home": str(tmp_dir), "temp": str(tmp_dir)}
    assert opts["outtmpl"] == {"default": "rel1_01-intro.%(ext)s"}
    assert opts["noplaylist"] is True
    assert opts["retries"] == opts["fragment_retries"] == opts["extractor_retries"] == 5
    assert set(opts["retry_sleep_functions"]) == {"http", "fragment", "extractor"}
    assert "deno" in opts["js_runtimes"]
    assert "ratelimit" not in opts
    assert "cookiefile" not in opts


def test_forbidden_options_absent_and_extra_filtered(tmp_dir: Path) -> None:
    extra = {
        "exec": "rm -rf /",
        "postprocessor_args": {"ffmpeg": ["-i", "x"]},
        "outtmpl": "/etc/%(title)s",
        "paths": {"home": "/"},
        "writethumbnail": True,
        "concurrent_fragment_downloads": 8,
        "download_archive": "/tmp/a.txt",
        "format": "worst",
        "sleep_interval": 2,
    }
    opts = download.build_ydl_opts(_payload(tmp_dir, "mp3", ydl_extra=extra))
    for key in (
        "exec",
        "postprocessor_args",
        "writethumbnail",
        "writesubtitles",
        "writedescription",
        "writeinfojson",
        "concurrent_fragment_downloads",
        "download_archive",
        "embedthumbnail",
        "addmetadata",
        "parse_metadata",
        "external_downloader",
        "load_info_filename",
    ):
        assert key not in opts, key
    assert opts["outtmpl"] == {"default": "rel1_01-intro.%(ext)s"}
    assert opts["paths"]["home"] == str(tmp_dir)
    assert opts["format"] == "bestaudio"
    assert opts["sleep_interval"] == 2  # allowed extras pass through
    assert [pp["key"] for pp in opts["postprocessors"]] == ["FFmpegExtractAudio"]


def test_rate_limit_cookies_and_retry_backoff(tmp_dir: Path) -> None:
    opts = download.build_ydl_opts(
        _payload(tmp_dir, rate_limit_bps=500_000, cookiefile="/data/cookies.txt")
    )
    assert opts["ratelimit"] == 500_000
    assert opts["cookiefile"] == "/data/cookies.txt"
    sleep = opts["retry_sleep_functions"]["http"]
    assert [sleep(n) for n in range(8)] == [1, 2, 4, 8, 16, 32, 60, 60]


@pytest.mark.parametrize("kind", ["http", "fragment", "extractor"])
def test_retry_pause_is_called_by_ytdlp(
    tmp_dir: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    """yt-dlp calls the pause function itself (`sleep_func(n=…)`): use its code, not ours."""
    from yt_dlp.utils import RetryManager
    from yt_dlp.utils import _utils as ytdlp_utils

    slept: list[float] = []
    monkeypatch.setattr(ytdlp_utils.time, "sleep", slept.append)
    sleep = download.build_ydl_opts(_payload(tmp_dir))["retry_sleep_functions"][kind]
    for count in (1, 2, 3):
        RetryManager.report_retry(
            "connection lost", count, 5, sleep_func=sleep, info=str, warn=str, error=str
        )
    assert slept == [1, 2, 4]


def test_unknown_format_rejected(tmp_dir: Path) -> None:
    with pytest.raises(download.YtdlpError):
        download.build_ydl_opts(_payload(tmp_dir, "flac"))


def test_safe_basename() -> None:
    assert download.safe_basename("../../etc/passwd") == "etc_passwd"
    assert download.safe_basename("ąę/..") == "track"
    assert len(download.safe_basename("x" * 500)) == 80


def test_options_accepted_by_yt_dlp(tmp_dir: Path) -> None:
    import yt_dlp

    with yt_dlp.YoutubeDL(download.build_ydl_opts(_payload(tmp_dir, "m4a"))) as ydl:
        assert ydl.params["format"] == download.FORMAT_SELECTORS["m4a"]


# ---------------------------------------------------------------- format choice


@pytest.mark.parametrize(
    ("fixture", "fmt", "format_id", "reencoded"),
    [
        ("formats_opus_and_aac.json", "opus", "251", False),
        ("formats_opus_and_aac.json", "m4a", "140", False),
        ("formats_opus_and_aac.json", "mp3", "251", True),
        ("formats_aac_only.json", "opus", "140", True),
        ("formats_aac_only.json", "m4a", "140", False),
        ("formats_opus_only.json", "m4a", "251", True),
        ("formats_opus_only.json", "opus", "251", False),
    ],
)
def test_format_selection_on_recorded_lists(
    fixture: str, fmt: str, format_id: str, reencoded: bool
) -> None:
    import yt_dlp

    info = _fixture(fixture)
    with yt_dlp.YoutubeDL({"quiet": True}) as ydl:
        ydl.sort_formats(info)
        selected = ydl._select_formats(
            info["formats"], ydl.build_format_selector(download.FORMAT_SELECTORS[fmt])
        )
    assert [f["format_id"] for f in selected] == [format_id]
    assert selected[0]["vcodec"] == "none"
    assert download.codec_matches(fmt, selected[0]["acodec"]) is not reencoded


# ---------------------------------------------------------------- errors


@pytest.mark.parametrize("case", _fixture("error_messages.json")["cases"], ids=lambda c: c["code"])
def test_classify_error(case: dict) -> None:
    assert download.classify_error(case["message"]) == case["code"]
    assert case["code"] in models.ERROR_CODES


def test_missing_js_runtime_warning_then_format_error() -> None:
    warning = "No supported JavaScript runtime could be found. Only deno is enabled by default"
    message = "ERROR: [youtube] abc: Requested format is not available. Use --list-formats"
    assert download.classify_error(message) == "unknown"
    assert download.classify_error(message, warnings=[warning]) == "no_js_runtime"


def test_redact_shortens_stream_urls() -> None:
    text = (
        "ERROR: unable to download https://rr1---sn-x.googlevideo.com/videoplayback?"
        "expire=1&id=o-AAA&sig=SECRET&lsig=X and https://www.youtube.com/watch?v=dQw4w9WgXcQ&pp=Q"
    )
    out = download.redact(text)
    assert "SECRET" not in out and "expire" not in out and "pp=" not in out
    assert "rr1---sn-x.googlevideo.com/id=o-AAA" in out
    assert "www.youtube.com/v=dQw4w9WgXcQ" in out


# ---------------------------------------------------------------- hooks


def test_progress_and_postprocess_events() -> None:
    ev = download.progress_event(
        "k",
        {
            "status": "downloading",
            "downloaded_bytes": 250,
            "total_bytes": 1000,
            "speed": 1234.5,
            "eta": 3,
        },
    )
    assert ev == {
        "type": "progress",
        "track_key": "k",
        "stage": "download",
        "percent": 25.0,
        "speed_bps": 1234.5,
        "eta_s": 3,
        "message": "Pobieranie",
    }
    done = download.progress_event("k", {"status": "finished"})
    assert done is not None and done["percent"] == 100.0
    assert download.progress_event("k", {"status": "error"}) is None
    pp = download.postprocess_event("k", {"status": "started", "postprocessor": "ExtractAudio"})
    assert pp is not None and pp["stage"] == "postprocess" and pp["percent"] is None
    assert download.postprocess_event("k", {"status": "weird"}) is None


# ---------------------------------------------------------------- download_track flow


class FakeYDL:
    """Stand-in for yt_dlp.YoutubeDL: writes the output file and calls the hooks."""

    calls: list[str] = []
    fail_with: str | None = None
    acodec = "opus"

    def __init__(self, opts: dict) -> None:
        self.opts = opts

    def __enter__(self) -> FakeYDL:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    @staticmethod
    def sanitize_info(info: dict, remove_private_keys: bool = False) -> dict:
        return dict(info)

    def _run(self, info: dict) -> dict:
        if self.fail_with:
            import yt_dlp

            raise yt_dlp.utils.DownloadError(self.fail_with)
        stem = self.opts["outtmpl"]["default"].replace(".%(ext)s", "")
        out = Path(self.opts["paths"]["home"]) / f"{stem}.{self.opts['final_ext']}"
        out.write_bytes(b"audio")
        for hook in self.opts["progress_hooks"]:
            hook({"status": "downloading", "downloaded_bytes": 1, "total_bytes": 2})
            hook({"status": "finished"})
        for hook in self.opts["postprocessor_hooks"]:
            hook({"status": "started", "postprocessor": "ExtractAudio"})
            hook({"status": "finished", "postprocessor": "ExtractAudio"})
        return {
            **info,
            "acodec": self.acodec,
            "duration": 213,
            "requested_downloads": [{"filepath": str(out)}],
        }

    def extract_info(self, url: str, download: bool = True) -> dict:
        FakeYDL.calls.append("extract_info")
        return self._run({"id": "dQw4w9WgXcQ"})

    def process_ie_result(self, info: dict, download: bool = True) -> dict:
        FakeYDL.calls.append("process_ie_result")
        return self._run(info)


@pytest.fixture
def fake_ydl(monkeypatch: pytest.MonkeyPatch) -> type[FakeYDL]:
    import yt_dlp

    FakeYDL.calls = []
    FakeYDL.fail_with = None
    FakeYDL.acodec = "opus"
    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
    monkeypatch.setattr(download.shutil, "which", lambda name: f"/usr/bin/{name}")
    return FakeYDL


def test_download_track_returns_file_in_tmp_dir(tmp_dir: Path, fake_ydl: type[FakeYDL]) -> None:
    events: list[dict] = []
    result = download.download_track(_payload(tmp_dir, "opus"), events.append)
    assert result == {
        "path": str(tmp_dir / "rel1_01-intro.opus"),
        "reencoded": False,
        "duration_s": 213.0,
        "acodec": "opus",
    }
    assert fake_ydl.calls == ["extract_info"]
    stages = [e["stage"] for e in events if e["type"] == "progress"]
    assert "download" in stages and "postprocess" in stages
    assert not [e for e in events if e["type"] == "log"]
    assert sorted(p.name for p in tmp_dir.iterdir()) == ["rel1_01-intro.opus"]


def test_download_track_logs_reencoding(tmp_dir: Path, fake_ydl: type[FakeYDL]) -> None:
    fake_ydl.acodec = "mp4a.40.2"
    events: list[dict] = []
    result = download.download_track(_payload(tmp_dir, "opus"), events.append)
    assert result["reencoded"] is True
    assert any("mp4a.40.2" in e["message"] for e in events if e["type"] == "log")


def test_download_track_uses_fresh_info_only(tmp_dir: Path, fake_ydl: type[FakeYDL]) -> None:
    cache = paths.allowed_roots()[0] / "info.json"
    cache.write_text(json.dumps({"id": "dQw4w9WgXcQ"}), encoding="utf-8")
    download.download_track(_payload(tmp_dir, info_path=str(cache)), lambda e: None)
    assert fake_ydl.calls == ["process_ie_result"]

    old = time.time() - download.INFO_MAX_AGE_S - 60
    os.utime(cache, (old, old))
    fake_ydl.calls = []
    download.download_track(_payload(tmp_dir, info_path=str(cache)), lambda e: None)
    assert fake_ydl.calls == ["extract_info"]


def test_download_track_error_code_and_redacted_detail(
    tmp_dir: Path, fake_ydl: type[FakeYDL]
) -> None:
    fake_ydl.fail_with = (
        "ERROR: unable to download video data: HTTP Error 403: Forbidden "
        "https://rr1.googlevideo.com/videoplayback?id=o-A&sig=SECRET"
    )
    with pytest.raises(download.YtdlpError) as err:
        download.download_track(_payload(tmp_dir), lambda e: None)
    assert err.value.error_code == "http_403"
    assert "SECRET" not in str(err.value)


def test_download_track_without_ffmpeg(tmp_dir: Path, fake_ydl: type[FakeYDL], monkeypatch) -> None:
    monkeypatch.setattr(download.shutil, "which", lambda name: None)
    with pytest.raises(download.YtdlpError) as err:
        download.download_track(_payload(tmp_dir), lambda e: None)
    assert err.value.error_code == "no_ffmpeg"
    assert fake_ydl.calls == []


def test_download_track_rejects_tmp_dir_outside_allowed(fake_ydl: type[FakeYDL]) -> None:
    with pytest.raises(download.YtdlpError) as err:
        download.download_track(_payload(Path("/etc/dlad-test")), lambda e: None)
    assert err.value.error_code == "folder_denied"


def test_extract_full_writes_info_cache(app_env, fake_ydl: type[FakeYDL], monkeypatch) -> None:
    def fake_extract_info(self: FakeYDL, url: str, download: bool = True) -> dict:
        assert download is False
        assert self.opts["noplaylist"] is True and self.opts["skip_download"] is True
        return {"id": "dQw4w9WgXcQ", "extractor_key": "Youtube", "title": "T"}

    monkeypatch.setattr(FakeYDL, "extract_info", fake_extract_info)
    payload = {"url": "https://youtu.be/dQw4w9WgXcQ", "cookiefile": None}
    result = extract.extract_full({**payload, "cache_dir": str(app_env.cache_dir)}, lambda e: None)
    path = Path(result["info_path"])
    assert path.parent == app_env.cache_dir / extract.INFO_SUBDIR
    assert path.name == "Youtube-dQw4w9WgXcQ.info.json"
    assert json.loads(path.read_text(encoding="utf-8"))["title"] == "T"
    assert abs(result["fetched_at"] - time.time()) < 60
    assert download.load_fresh_info(str(path)) == result["info"]


def test_extract_flat_uses_in_playlist(fake_ydl: type[FakeYDL], monkeypatch) -> None:
    seen: dict = {}

    def fake_extract_info(self: FakeYDL, url: str, download: bool = True) -> dict:
        seen.update(self.opts)
        return {"_type": "playlist", "id": "PL1", "entries": [{"id": "a", "_type": "url"}]}

    monkeypatch.setattr(FakeYDL, "extract_info", fake_extract_info)
    result = extract.extract_flat({"url": "https://www.youtube.com/playlist?list=PL1"}, print)
    assert seen["extract_flat"] == "in_playlist"
    assert result["info"]["entries"][0]["id"] == "a"


def test_worker_entry_maps_error_code(tmp_dir: Path, fake_ydl: type[FakeYDL]) -> None:
    from app.worker import entry

    fake_ydl.fail_with = "ERROR: [youtube] x: Sign in to confirm you're not a bot."
    result = entry.run_task("download_track", _payload(tmp_dir), lambda e: None)
    assert result["error"]["code"] == "bot_check"
    assert result["error"]["message_pl"] == models.ERROR_MESSAGES_PL["bot_check"]
