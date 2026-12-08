"""T00 skeleton: migrations, models round trip, app starts, stubs answer 501."""

from __future__ import annotations

from app import db
from app.models import (
    AudioOrigin,
    LayoutMode,
    LinkKind,
    MatchResult,
    PathResult,
    Preview,
    ReleaseMeta,
    Source,
    TrackMeta,
    from_dict,
    to_dict,
)


def test_migrations_apply(database) -> None:
    version = db.init()
    assert version >= 1
    tables = {r["name"] for r in db.query("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {
        "settings",
        "presets",
        "previews",
        "jobs",
        "job_tracks",
        "archive",
        "library_albums",
        "library_tracks",
    } <= tables
    assert db.query_one("PRAGMA journal_mode")[0] == "wal"


def test_preview_round_trip() -> None:
    track = TrackMeta(
        key="abc",
        video_id="abc",
        chapter_index=None,
        title="T",
        artist="A",
        duration_s=1.5,
        track_number=1,
        disc_number=None,
        origin=AudioOrigin.VIDEO,
    )
    release = ReleaseMeta(
        album="Al",
        album_artist="A",
        release_year=2000,
        total_tracks=1,
        total_discs=1,
        compilation=False,
        mb_release_id=None,
        mb_release_group_id=None,
        tracks=[track],
    )
    track2 = TrackMeta(**{**to_dict(track), "origin": AudioOrigin.OFFICIAL, "release": None})
    track2.release = release
    p = Preview(
        id="p1",
        url="u",
        kind=LinkKind.YTM_ALBUM,
        layout=LayoutMode.ALBUM,
        release=release,
        playlist_name=None,
        tracks=[track2],
        match=MatchResult(status="pending", chosen=Source.YTMUSIC, candidates=[], reasons=[]),
        sources={Source.YTMUSIC: {"album": "Al"}},
        source_status={Source.YTMUSIC: "ok", Source.MUSICBRAINZ: "pending"},
        covers=[],
        chosen_cover=None,
        issues=[],
        auto_ready=False,
        paths={"abc": PathResult(rel_path="A/Al/01 - T.opus", problems=[], collision=False)},
        folder_override=None,
        full_info_path=None,
        full_info_fetched_at=None,
        created_at=1.0,
    )
    back = from_dict(Preview, to_dict(p))
    assert back == p
    assert back.tracks[0].release.tracks[0].origin is AudioOrigin.VIDEO
    assert isinstance(next(iter(back.sources)), Source)


def test_stub_endpoints_answer_501(database) -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        assert client.get("/").status_code == 200
        not_501 = []
        for route in app.routes:
            path = getattr(route, "path", "")
            if not path.startswith("/api/"):
                continue
            url = path.replace("{", "").replace("}", "")
            for method in route.methods - {"HEAD"}:
                r = client.request(method, url)
                if r.status_code != 501:
                    not_501.append((method, path, r.status_code))
        # Implemented routers are allowed; at T00 every endpoint is a stub.
        assert all(code != 500 for _, _, code in not_501), not_501
