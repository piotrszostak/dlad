"""T26: option injection into yt-dlp (presets, job overrides, worker payload, links)."""

from __future__ import annotations

import pytest

from app import links, settings
from app.worker import download
from tests.api_client import api_client

FORBIDDEN_BY_PROMPT = [
    "exec",
    "exec_cmd",
    "postprocessors",
    "postprocessor_args",
    "external_downloader",
    "external_downloader_args",
    "outtmpl",
    "paths",
    "cookiefile",
    "load_info_filename",
    "plugin_dirs",
]
# Everything else that would run a program, change where yt-dlp talks or writes.
DANGEROUS_EXTRA = [
    "ffmpeg_location",
    "proxy",
    "source_address",
    "http_headers",
    "cachedir",
    "compat_opts",
    "match_filter",
    "download_ranges",
    "enable_file_urls",
    "allowed_extractors",
    "ignoreerrors",
    "dump_single_json",
    "writeinfojson",
    "format",
    "final_ext",
    "__class__",
]


@pytest.mark.parametrize("key", [*FORBIDDEN_BY_PROMPT, *DANGEROUS_EXTRA])
def test_preset_cannot_carry_non_whitelisted_ytdlp_options(database, key: str) -> None:
    with api_client() as client:
        r = client.post(
            "/api/presets",
            json={"name": "evil", "data": {"ydl_extra": {key: "/tmp/evil"}}},
        )
        assert r.status_code == 400, r.text
        listed = [p for p in client.get("/api/presets").json() if p["name"] == "evil"]
        assert listed == []


@pytest.mark.parametrize(
    "extractor_args",
    [
        {"youtubepot-bgutilhttp": {"base_url": ["http://evil.example"]}},
        {"youtube": {"player_client": ["web"], "po_token": ["web+AAAA"]}},
        {"youtube": {"player_client": ["web"]}, "generic": {"impersonate": ["x"]}},
        {"youtube": {"player_client": "web"}},
        {"youtube": {"player_client": []}},
        {"youtube": {"player_client": ["a b"]}},
        {"youtube": {"player_client": ["web;rm"]}},
        {"youtube": {"player_client": ["../x"]}},
        {"youtube": {"player_client": [1]}},
        {"youtube": ["player_client"]},
        {"youtube": {"player_client": ["web"] * 11}},
        {},
    ],
)
def test_extractor_args_are_limited_to_the_youtube_client_list(extractor_args: dict) -> None:
    with pytest.raises(ValueError):
        settings.validate_ydl_extra({"extractor_args": extractor_args})


@pytest.mark.parametrize(
    "value",
    [True, False, "3", None, [3], {"a": 1}, float("nan"), float("inf"), -1, 101, 3.5],
)
def test_numeric_options_reject_odd_types_and_values(value) -> None:
    with pytest.raises(ValueError):
        settings.validate_ydl_extra({"retries": value})


@pytest.mark.parametrize("value", [True, "1", None, float("nan"), float("inf"), -1, 3601])
def test_float_options_reject_odd_types_and_values(value) -> None:
    with pytest.raises(ValueError):
        settings.validate_ydl_extra({"sleep_interval": value})


def test_job_overrides_are_validated_like_presets(database) -> None:
    for overrides in (
        {"ydl_extra": {"exec": "id"}},
        {"ydl_extra": {"extractor_args": {"youtubepot-bgutilhttp": {"base_url": ["http://x"]}}}},
        {"template": "x" * 5000},
        {"target_root": "/etc"},
        {"target_root": "~"},
        {"cookiefile": "/etc/passwd"},
        {"unknown": 1},
        {"sponsorblock": ["a;b"]},
    ):
        with pytest.raises(ValueError):
            settings.resolve_job_options(None, overrides)


def test_worker_always_sets_its_own_output_location_and_postprocessors(tmp_path) -> None:
    payload = {
        "format": "opus",
        "tmp_dir": str(tmp_path),
        "track_key": "../../etc/passwd",
        "url": "https://www.youtube.com/watch?v=aaaaaaaaaaa",
        "ydl_extra": {
            "outtmpl": "/etc/%(title)s",
            "paths": {"home": "/"},
            "postprocessors": [{"key": "Exec", "exec_cmd": "id"}],
            "exec_cmd": ["id"],
            "external_downloader": "curl",
            "cookiefile": "/etc/passwd",
        },
    }
    opts = download.build_ydl_opts(payload)
    assert opts["paths"] == {"home": str(tmp_path), "temp": str(tmp_path)}
    assert opts["outtmpl"] == {"default": "etc_passwd.%(ext)s"}
    assert [p["key"] for p in opts["postprocessors"]] == ["FFmpegExtractAudio"]
    for key in ("exec_cmd", "external_downloader", "cookiefile"):
        assert key not in opts


@pytest.mark.xfail(
    strict=True,
    reason="S-11: the worker only has a deny-list; non-listed options in the payload reach yt-dlp",
)
def test_worker_applies_the_same_whitelist_as_the_settings(tmp_path) -> None:
    """Defence in depth: a job row edited in the database must not smuggle in `ffmpeg_location`
    (an executable yt-dlp runs), `proxy` or `http_headers`."""
    payload = {
        "format": "opus",
        "tmp_dir": str(tmp_path),
        "track_key": "k",
        "ydl_extra": {
            "ffmpeg_location": "/tmp/evil-ffmpeg",
            "proxy": "http://127.0.0.1:1",
            "http_headers": {"Cookie": "x"},
        },
    }
    opts = download.build_ydl_opts(payload)
    assert not {"ffmpeg_location", "proxy", "http_headers"} & set(opts)


@pytest.mark.xfail(
    strict=True,
    reason="S-10: _PLAYER_CLIENT_RE is anchored with '$', which also matches a trailing newline",
)
def test_player_client_with_trailing_newline_is_rejected() -> None:
    with pytest.raises(ValueError):
        settings.validate_ydl_extra({"extractor_args": {"youtube": {"player_client": ["web\n"]}}})


@pytest.mark.xfail(
    strict=True,
    reason="S-10: MusicBrainz id check uses '$' and accepts a trailing newline",
)
def test_release_id_with_trailing_newline_is_rejected() -> None:
    from app import cover_sources

    assert cover_sources._MBID_RE.match("2f1af2dd-854f-5eab-bda6-22e350e96776\n") is None


# --------------------------------------------------------------------------- links


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example/watch?v=aaaaaaaaaaa",
        "https://youtube.com.evil.example/watch?v=aaaaaaaaaaa",
        "https://www.youtube.com@evil.example/watch?v=aaaaaaaaaaa",
        "https://evil.example\\@www.youtube.com/watch?v=aaaaaaaaaaa",
        "https://user:pw@www.youtube.com/watch?v=aaaaaaaaaaa",
        "https://www.youtube.com:8080/watch?v=aaaaaaaaaaa",
        "file:///etc/passwd",
        "ftp://www.youtube.com/watch?v=aaaaaaaaaaa",
        "javascript:alert(1)//www.youtube.com/watch?v=aaaaaaaaaaa",
        "--exec=id",
        "-o /tmp/x https://www.youtube.com/watch?v=aaaaaaaaaaa",
        "https://www.youtube.com/watch?v=aaaaaaaaaaa --exec id",
        "https://www.youtube.com/watch?v=aaaaaaaaaaa\n--exec id",
        "https://уoutube.com/watch?v=aaaaaaaaaaa",  # Cyrillic y
        "https://www.youtube.com.。evil.example/watch?v=aaaaaaaaaaa",
    ],
)
def test_foreign_or_option_like_links_are_rejected(url: str) -> None:
    with pytest.raises(links.LinkError):
        links.classify(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/watch?v=aaaaaaaaaaa&list=PLabc&x=%0a--exec",
        "https://youtu.be/aaaaaaaaaaa?t=1&x=--exec",
        "https://music.youtube.com/playlist?list=OLAK5uy_abcdef&si=%22;id",
        "https://www.youtube.com/@name?x=y",
        "https://www.youtube.com/channel/UCaaaaaaaaaaaaaaaaaaaaaa/releases?x=1",
    ],
)
def test_accepted_links_are_rebuilt_from_validated_parts(url: str) -> None:
    link = links.classify(url)
    assert link.url.startswith(("https://www.youtube.com/", "https://music.youtube.com/"))
    assert not set(link.url) & set(" \n\r\t\"'`;|&<>\\$")  # nothing the user typed leaks through
    assert "exec" not in link.url and "%0a" not in link.url.lower()


# --------------------------------------------------------------------------- templates


@pytest.mark.xfail(
    strict=True,
    reason="S-15: a field width in the name template (%(album)50000s) freezes the naming helper",
)
@pytest.mark.parametrize(
    "template", ["%(album)99999s/%(title)s", "%(title)0999999d", "%(title)999999s"]
)
def test_template_with_huge_field_width_is_rejected_when_saved(template: str) -> None:
    """Measured: width 10 000 -> 5.6 s, 50 000 -> more than 60 s (the helper call limit)."""
    with pytest.raises(ValueError):
        settings.validate_template(template)


def test_template_length_is_limited() -> None:
    with pytest.raises(ValueError):
        settings.validate_template("%(title)s" * 100)
    with pytest.raises(ValueError):
        settings.validate_template("a\x00b")


def test_open_folder_passes_the_folder_to_gdbus_percent_encoded(monkeypatch, tmp_path) -> None:
    """The folder reaches a GVariant string: quotes and brackets in a name must not break out."""
    import subprocess

    from app import library

    seen: list[list[str]] = []

    def fake_run(argv, **kwargs):
        seen.append(argv)
        assert kwargs.get("timeout") and not kwargs.get("shell")
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    monkeypatch.setattr(library.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(library.subprocess, "run", fake_run)
    folder = tmp_path / "x'], ['file:///etc"
    assert library._open_sync(folder) == "dbus"
    arg = seen[0][-2]
    assert arg.startswith("['file:///") and arg.endswith("']") and arg.count("'") == 2
