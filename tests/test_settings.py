"""T08: settings, presets, yt-dlp whitelist, template preview, cookies, system status."""

from __future__ import annotations

import stat

import pytest

from app import config, models, pool, settings
from app.api import system as system_api
from app.models import TEMPLATE_DEFAULT, TEMPLATE_FLAT
from tests.api_client import api_client

COOKIES = (
    "# Netscape HTTP Cookie File\n"
    ".youtube.com\tTRUE\t/\tTRUE\t1893456000\tSECRET_SID\tsupersecretvalue123\n"
    "#HttpOnly_.youtube.com\tTRUE\t/\tTRUE\t0\tHSID\tanothersecret456\n"
)


# ------------------------------------------------------------------- settings


def test_defaults_and_update(database) -> None:
    assert settings.get_settings() == settings.DEFAULT_SETTINGS
    out = settings.update_settings({"default_format": "mp3", "rate_limit_bps": 500_000})
    assert out["default_format"] == "mp3"
    assert out["rate_limit_bps"] == 500_000
    assert settings.get_settings()["parallel_tracks"] == 3


def test_sponsorblock_cuts_every_cuttable_category_by_default(database) -> None:
    cuttable = settings.SPONSORBLOCK_CUT_CATEGORIES
    assert set(cuttable) == set(settings.SPONSORBLOCK_CATEGORIES) - {"poi_highlight", "chapter"}
    assert "hook" in cuttable and "music_offtopic" in cuttable
    assert settings.get_settings()["sponsorblock_categories"] == list(cuttable)
    opts = settings.resolve_job_options(None)
    assert opts["sponsorblock"] == list(cuttable)


def test_stored_sponsorblock_choice_survives_new_default(database) -> None:
    settings.update_settings({"sponsorblock_categories": ["music_offtopic"]})
    assert settings.get_settings()["sponsorblock_categories"] == ["music_offtopic"]


@pytest.mark.parametrize(
    "patch",
    [
        {"unknown": 1},
        {"default_format": "flac"},
        {"parallel_albums": 3},
        {"parallel_tracks": True},
        {"retries": "5"},
        {"replaygain": 1},
        {"template": ""},
        {"cover_sources_order": ["deezer", "nope"]},
        {"sponsorblock_categories": ["sponsor", "sponsor"]},
        {"collision_policy": "delete"},
        {"release_discs": "vinyl"},
        {"default_preset": "missing"},
    ],
)
def test_invalid_settings_rejected(database, patch: dict) -> None:
    with pytest.raises(ValueError):
        settings.update_settings(patch)
    assert settings.get_settings() == settings.DEFAULT_SETTINGS


def test_mb_contact_comes_from_config_until_set_here(database, app_env) -> None:
    assert settings.get_settings()["mb_contact"] == ""
    cfg = app_env.config_file
    cfg.write_text(cfg.read_text() + 'mb_contact = "old@example.com"\n', encoding="utf-8")
    config.reset_config_cache()
    assert settings.get_settings()["mb_contact"] == "old@example.com"
    assert settings.update_settings({"retries": 3})["mb_contact"] == "old@example.com"
    assert settings.update_settings({"mb_contact": " a@b.pl "})["mb_contact"] == "a@b.pl"
    assert settings.update_settings({"mb_contact": ""})["mb_contact"] == ""  # cleared, not the old


@pytest.mark.parametrize(
    "value",
    [None, 5, "me", "me@", "a b@c.pl", "a@b.pl\r\nX: y", "a@b.pl)", "ą@b.pl", "a" * 260 + "@b.pl"],
)
def test_mb_contact_rejects_what_breaks_the_header(database, value) -> None:
    with pytest.raises(ValueError):
        settings.update_settings({"mb_contact": value})


def test_settings_api(database) -> None:
    with api_client() as client:
        assert client.get("/api/settings").json()["template"] == TEMPLATE_DEFAULT
        r = client.put("/api/settings", json={"retries": "x"})
        assert r.status_code == 400
        assert r.json()["detail"]["message_pl"]
        r = client.put("/api/settings", json={"replaygain": False})
        assert r.status_code == 200 and r.json()["replaygain"] is False


# -------------------------------------------------------------------- presets


def test_builtin_presets(database) -> None:
    presets = settings.list_presets()
    assert [p["id"] for p in presets] == ["album-opus", "album-mp3-car"]
    assert all(p["builtin"] for p in presets)
    assert presets[1]["data"]["template"] == TEMPLATE_FLAT
    assert presets[0]["data"]["template"] is None
    assert db_rows() == 0  # reading writes nothing


def db_rows() -> int:
    from app import db

    return db.query_one("SELECT COUNT(*) FROM presets")[0]


def test_builtin_cannot_be_deleted_but_can_be_edited(database) -> None:
    with pytest.raises(ValueError):
        settings.delete_preset("album-opus")
    edited = settings.save_preset({"id": "album-opus", "data": {"replaygain": False}})
    assert edited["builtin"] is True and edited["name"] == "Album opus"
    assert edited["data"]["replaygain"] is False
    with pytest.raises(ValueError):
        settings.delete_preset("album-opus")
    assert len(settings.list_presets()) == 2


def test_create_update_delete_preset(database, app_env) -> None:
    p = settings.save_preset(
        {"name": "Pendrive", "data": {"format": "m4a", "target_root": str(app_env.folders[0])}}
    )
    assert p["builtin"] is False and p["position"] == 2
    assert p["data"]["format"] == "m4a" and p["data"]["template"] is None
    settings.update_settings({"default_preset": p["id"]})
    settings.save_preset({"id": p["id"], "name": "Pendrive 2"})
    assert settings.get_preset(p["id"])["name"] == "Pendrive 2"
    assert settings.get_preset(p["id"])["data"]["format"] == "m4a"
    settings.delete_preset(p["id"])
    assert settings.get_preset(p["id"]) is None
    assert settings.get_settings()["default_preset"] == settings.FALLBACK_PRESET
    with pytest.raises(KeyError):
        settings.delete_preset(p["id"])


def test_preset_target_root_must_be_allowed(database, tmp_path) -> None:
    other = tmp_path / "elsewhere"
    other.mkdir()
    with pytest.raises(ValueError, match="dlad folder add"):
        settings.save_preset({"name": "X", "data": {"target_root": str(other)}})
    with pytest.raises(ValueError):
        settings.save_preset({"name": "X", "data": {"target_root": "relative/path"}})
    with pytest.raises(ValueError):
        settings.save_preset(
            {"name": "X", "data": {"target_root": str(tmp_path / "library" / "..")}}
        )


def test_preset_bad_fields(database) -> None:
    for data in ({"format": "wav"}, {"bogus": 1}, {"sponsorblock": "yes"}, {"ydl_extra": []}):
        with pytest.raises(ValueError):
            settings.save_preset({"name": "X", "data": data})
    with pytest.raises(ValueError):
        settings.save_preset({"name": "", "data": {}})


def test_presets_api(database) -> None:
    with api_client() as client:
        r = client.post("/api/presets", json={"name": "Nowy", "data": {"format": "mp3"}})
        assert r.status_code == 201
        pid = r.json()["id"]
        assert client.put(f"/api/presets/{pid}", json={"name": "Inny"}).json()["name"] == "Inny"
        assert client.put("/api/presets/nope", json={"name": "a"}).status_code == 404
        bad = client.post("/api/presets", json={"name": "Z", "data": {"ydl_extra": {"exec": "x"}}})
        assert bad.status_code == 400
        r = client.delete("/api/presets/album-opus")
        assert r.status_code == 400 and r.json()["detail"]["code"] == "builtin"
        assert client.delete(f"/api/presets/{pid}").status_code == 200
        assert client.delete(f"/api/presets/{pid}").status_code == 404
        assert len(client.get("/api/presets").json()) == 2


# ------------------------------------------------------------ job resolution


def test_template_inheritance(database) -> None:
    opts = settings.resolve_job_options("album-opus")
    assert opts["template"] == TEMPLATE_DEFAULT  # None in preset -> global
    custom = "%(album)s/%(track_number)02d %(title)s"
    settings.update_settings({"template": custom})
    assert settings.resolve_job_options("album-opus")["template"] == custom
    assert settings.resolve_job_options("album-mp3-car")["template"] == TEMPLATE_FLAT
    over = settings.resolve_job_options("album-mp3-car", {"template": "%(title)s"})
    assert over["template"] == "%(title)s"


def test_resolve_job_options(database, app_env) -> None:
    opts = settings.resolve_job_options(None)
    assert opts == {
        "preset_id": "album-opus",
        "format": "opus",
        "template": TEMPLATE_DEFAULT,
        "target_root": str(app_env.library),
        "sponsorblock": list(settings.SPONSORBLOCK_CUT_CATEGORIES),
        "replaygain": True,
        "ydl_extra": {},
        "collision_policy": "skip",
    }
    opts = settings.resolve_job_options(
        "album-mp3-car",
        {
            "format": "m4a",
            "target_root": str(app_env.folders[0]),
            "sponsorblock": False,
            "ydl_extra": {"retries": 3},
            "collision_policy": "number",
        },
    )
    assert opts["format"] == "m4a"
    assert opts["target_root"] == str(app_env.folders[0])
    assert opts["sponsorblock"] is None
    assert opts["ydl_extra"] == {"retries": 3}
    assert opts["collision_policy"] == "number"
    assert settings.resolve_job_options(None, {"sponsorblock": ["sponsor"]})["sponsorblock"] == [
        "sponsor"
    ]
    with pytest.raises(ValueError):
        settings.resolve_job_options("missing")
    with pytest.raises(ValueError):
        settings.resolve_job_options(None, {"target_root": "/etc"})
    with pytest.raises(ValueError):
        settings.resolve_job_options(None, {"ydl_extra": {"outtmpl": "x"}})


# ------------------------------------------------------------ yt-dlp whitelist


def test_ydl_extra_allowed() -> None:
    opts = {
        "ratelimit": 1_000_000,
        "retries": 10,
        "fragment_retries": 3,
        "sleep_interval": 1,
        "max_sleep_interval": 2.5,
        "sleep_interval_requests": 0.5,
        "extractor_args": {"youtube": {"player_client": ["default", "-tv", "web_safari"]}},
    }
    clean = settings.validate_ydl_extra(opts)
    assert clean["sleep_interval"] == 1.0 and clean["ratelimit"] == 1_000_000
    assert clean["extractor_args"] == opts["extractor_args"]


@pytest.mark.parametrize(
    "key",
    [
        "exec",
        "postprocessor_args",
        "external_downloader",
        "external_downloader_args",
        "outtmpl",
        "paths",
        "cookiefile",
        "load_info_filename",
        "plugin_dirs",
        "proxy",
        "anything_else",
    ],
)
def test_ydl_extra_forbidden(key: str) -> None:
    with pytest.raises(ValueError):
        settings.validate_ydl_extra({key: "x"})


@pytest.mark.parametrize(
    "opts",
    [
        {"ratelimit": "1M"},
        {"retries": True},
        {"retries": 2.5},
        {"retries": -1},
        {"sleep_interval": float("nan")},
        {"sleep_interval": "1"},
        {"max_sleep_interval": 5},
        {"sleep_interval": 5, "max_sleep_interval": 1},
        {"extractor_args": {"youtube": {"player_client": "web"}}},
        {"extractor_args": {"youtube": {"player_client": ["web; rm -rf"]}}},
        {"extractor_args": {"youtube": {"po_token": ["x"]}}},
        {"extractor_args": {"generic": {"player_client": ["web"]}}},
        {"extractor_args": {"youtube": {"player_client": ["web"]}, "other": {}}},
    ],
)
def test_ydl_extra_bad_types(opts: dict) -> None:
    with pytest.raises(ValueError):
        settings.validate_ydl_extra(opts)


# ------------------------------------------------------------ template preview


class _FakePool:
    def __init__(self, result=None, exc: Exception | None = None) -> None:
        self.result, self.exc, self.calls = result, exc, []

    async def helper(self, fn: str, payload: dict) -> dict:
        self.calls.append((fn, payload))
        if self.exc:
            raise self.exc
        return self.result

    async def versions(self) -> dict:
        return {"yt_dlp": "2026.12.06", "yt_dlp_ejs": "0.3.0", "source": "base"}


@pytest.fixture
def fake_pool():
    created: list[_FakePool] = []

    def make(**kw) -> _FakePool:
        p = _FakePool(**kw)
        pool.set_pool(p)  # type: ignore[arg-type]
        created.append(p)
        return p

    yield make
    pool.set_pool(None)


def test_template_preview(database, fake_pool) -> None:
    fp = fake_pool(result={"examples": ["A/B/01 - C.opus"]})
    with api_client() as client:
        r = client.post("/api/settings/template-preview", json={"template": "%(title)s"})
    assert r.status_code == 200 and r.json() == {"examples": ["A/B/01 - C.opus"]}
    assert fp.calls == [("naming.preview_template", {"template": "%(title)s"})]


def test_template_preview_pool_unavailable(database, fake_pool) -> None:
    fake_pool(exc=RuntimeError("boom"))
    with api_client() as client:
        r = client.post("/api/settings/template-preview", json={"template": "%(title)s"})
    assert r.status_code == 503
    assert r.json()["detail"]["message_pl"].startswith("Podgląd szablonu")


def test_template_preview_names_the_mistake(database, fake_pool) -> None:
    """The helper reports a ValueError as "unknown" with the reason only in `detail`."""
    reason = "Błędny szablon nazwy: incomplete format"
    fake_pool(result=models.error_dict("unknown", detail=f"ValueError: {reason}"))
    with api_client() as client:
        r = client.post("/api/settings/template-preview", json={"template": "%(x"})
    assert r.status_code == 400
    assert r.json()["detail"]["message_pl"] == reason


def test_template_preview_helper_error(database, fake_pool) -> None:
    fake_pool(result={"error": {"code": "unknown", "message_pl": "Zły szablon."}})
    with api_client() as client:
        r = client.post("/api/settings/template-preview", json={"template": "%(x"})
    assert r.status_code == 400 and r.json()["detail"]["message_pl"] == "Zły szablon."


# --------------------------------------------------------------------- cookies


def test_cookies_upload_0600_and_never_returned(database, app_env) -> None:
    with api_client() as client:
        r = client.post(
            "/api/settings/cookies", files={"file": ("cookies.txt", COOKIES, "text/plain")}
        )
        assert r.status_code == 200
        assert r.json() == {"present": True}
        assert "supersecret" not in r.text
        path = app_env.cookies_path
        assert path.read_text(encoding="utf-8") == COOKIES
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert settings.cookie_file() == path
        for url in ("/api/settings", "/api/system/status", "/api/presets"):
            body = client.get(url).text
            assert "supersecret" not in body and "SECRET_SID" not in body
        assert client.get("/api/system/status").json()["cookies"] == {"present": True}

        r = client.delete("/api/settings/cookies")
        assert r.json() == {"present": False}
        assert not path.exists() and settings.cookie_file() is None
        assert client.delete("/api/settings/cookies").status_code == 200


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"# only comments\n",
        b"<html>not cookies</html>\n",
        b".youtube.com\tMAYBE\t/\tTRUE\t0\tA\tB\n",
        b"\xff\xfe\x00binary",
        b"# Netscape\n" + b"x" * (settings.MAX_COOKIES_BYTES + 1),
    ],
)
def test_cookies_invalid_rejected(database, app_env, content: bytes) -> None:
    with api_client() as client:
        r = client.post("/api/settings/cookies", files={"file": ("c.txt", content, "text/plain")})
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "bad_cookies"
    assert not app_env.cookies_path.exists()


# ---------------------------------------------------------------- system status


def test_system_status(database, app_env, fake_pool) -> None:
    fake_pool()
    system_api.reset_cache()
    with api_client() as client:
        data = client.get("/api/system/status").json()
    assert data["mode"] == "native" and data["port"] == 8765
    free = data["folders"][0].pop("free")
    assert isinstance(free, int) and free > 0
    assert data["folders"][0] == {
        "path": str(app_env.library),
        "role": "library",
        "exists": True,
        "writable": True,
    }
    assert data["folders"][1]["role"] == "extra"
    assert data["versions"]["yt_dlp"] == "2026.12.06"
    assert set(data["tools"]) == {"ffmpeg", "deno", "ytmusicapi"}
    assert data["tools"]["deno"]["min"] == "2.3.0"
    assert data["cookies"] == {"present": False}
    system_api.reset_cache()


def test_system_status_versions_unavailable(database, monkeypatch) -> None:
    from app import pool

    async def broken(self):
        raise RuntimeError("pool down")

    monkeypatch.setattr(pool.WorkerPool, "versions", broken)
    system_api.reset_cache()
    with api_client() as client:
        r = client.get("/api/system/status")
    assert r.status_code == 200 and r.json()["versions"] is None
    system_api.reset_cache()


def test_system_status_cached(database, monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(system_api, "_tools", lambda: calls.append(1) or {})
    system_api.reset_cache()
    with api_client() as client:
        client.get("/api/system/status")
        client.get("/api/system/status")
    assert len(calls) == 1
    system_api.reset_cache()


def test_version_parsing() -> None:
    assert system_api.parse_ffmpeg_version("ffmpeg version n7.1.1 Copyright") == "n7.1.1"
    assert system_api.parse_deno_version("deno 2.5.6 (stable, release, x86_64)") == "2.5.6"
    assert system_api.parse_deno_version(None) is None
    assert (
        system_api.version_tuple("2.2.9") < system_api.DENO_MIN <= system_api.version_tuple("2.3.0")
    )
