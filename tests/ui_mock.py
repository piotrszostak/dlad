"""Mock API server for manual UI checks (T15). Not collected by pytest.

Run from the repository root:  python tests/ui_mock.py  ->  http://127.0.0.1:8766

Serves app/static with the real CSP and CSRF cookie, the real SSE router (app/api/events.py)
and canned answers: presets, settings, system status, queue, previews that fill in over a few
seconds (YouTube Music -> Deezer -> MusicBrainz with "Do sprawdzenia" issues) and fake jobs.
Links: any youtube.com / youtu.be URL works; "clean" in the URL gives a preview without issues
(auto_ready), "/@" or "/channel/" gives 409 is_channel, other domains give 400 bad_link.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import mimetypes
import secrets
import sys
import time
import uuid
from pathlib import Path
from typing import Annotated, Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi import Body, FastAPI, HTTPException, Request  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse, Response  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

from app.api import events as events_api  # noqa: E402
from app.events import get_bus  # noqa: E402
from app.security import CSP, CSRF_COOKIE, CSRF_HEADER  # noqa: E402
from app.settings import BUILTIN_PRESETS, DEFAULT_SETTINGS  # noqa: E402

STATIC = ROOT / "app" / "static"
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("image/svg+xml", ".svg")
PORT = 8766
JsonBody = Annotated[dict, Body()]

ALBUM = {
    "album": "Kind of Blue",
    "album_artist": "Miles Davis",
    "release_year": 1959,
    "tracks": [
        ("So What", 562.0),
        ("Freddie Freeloader", 589.0),
        ("Blue in Green", 337.0),
        ("All Blues", 693.0),
        ("Flamenco Sketches", 566.0),
    ],
}

previews: dict[str, dict] = {}
jobs: dict[str, dict] = {}
_tasks: set[asyncio.Task] = set()


def _spawn(coro: Any) -> None:
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


def publish(topic: str, type_: str, data: Any) -> None:
    get_bus().publish(topic, type_, data)


def _cover(cover_id: str, source: str, size: int) -> dict:
    return {
        "id": cover_id,
        "source": source,
        "width": size,
        "height": size,
        "thumb_url": f"/api/covers/{cover_id}/thumb",
        "full_url": f"/api/covers/{cover_id}/full",
    }


def _ext(p: dict) -> str:
    return p.get("_format", "opus")


def recompute_paths(p: dict) -> None:
    rel = p["release"]
    folder = p["folder_override"] or f"{rel['album_artist']}/{rel['album']}"
    paths = {}
    for t in p["tracks"]:
        name = t["name_override"] or f"{t['track_number']:02d} - {t['title']}"
        problems = ["usunięto znaki"] if "/" in t["title"] else []
        paths[t["key"]] = {
            "rel_path": f"{folder}/{name}.{_ext(p)}",
            "problems": problems,
            "collision": t["track_number"] == 2,
        }
    p["paths"] = paths


def refresh_auto_ready(p: dict) -> None:
    mb_done = p["source_status"].get("musicbrainz") in ("ok", "empty", "error")
    p["auto_ready"] = mb_done and not any(i["resolved"] is None for i in p["issues"])


def new_preview(url: str) -> dict:
    pid = uuid.uuid4().hex[:12]
    tracks = []
    for n, (title, dur) in enumerate(ALBUM["tracks"], start=1):
        vid = f"vid{pid[:4]}{n:02d}"
        tracks.append(
            {
                "key": vid,
                "video_id": vid,
                "chapter_index": None,
                "title": title,
                "artist": "Miles Davis" if n != 4 else "Miles Davis, John Coltrane",
                "duration_s": dur,
                "track_number": n,
                "disc_number": None,
                "mb_recording_id": None,
                "origin": "official",
                "original_video_id": "pastedVideo" if n == 3 else None,
                "chapter_start_s": None,
                "chapter_end_s": None,
                "sponsorblock_cut_s": 0.0,
                "playlist_position": None,
                "release": None,
                "selected": True,
                "name_override": None,
            }
        )
    release = {
        "album": ALBUM["album"],
        "album_artist": ALBUM["album_artist"],
        "release_year": None,
        "total_tracks": len(tracks),
        "total_discs": 1,
        "compilation": False,
        "mb_release_id": None,
        "mb_release_group_id": None,
        "tracks": tracks,
        "cover_url": None,
    }
    p = {
        "id": pid,
        "url": url,
        "kind": "ytm_album",
        "layout": "album",
        "release": release,
        "playlist_name": None,
        "tracks": tracks,
        "match": {"status": "pending", "chosen": "ytmusic", "candidates": [], "reasons": []},
        "sources": {},
        "source_status": {"ytmusic": "pending", "deezer": "pending", "musicbrainz": "pending"},
        "covers": [],
        "chosen_cover": None,
        "issues": [],
        "auto_ready": False,
        "paths": {},
        "folder_override": None,
        "full_info_path": None,
        "full_info_fetched_at": None,
        "created_at": time.time(),
        "_clean": "clean" in url,
    }
    recompute_paths(p)
    previews[pid] = p
    return p


def public(p: dict) -> dict:
    return {k: v for k, v in p.items() if not k.startswith("_")}


def push(p: dict) -> None:
    publish(f"preview:{p['id']}", "preview.updated", copy.deepcopy(public(p)))


async def fill_preview(p: dict) -> None:
    await asyncio.sleep(0.6)
    p["source_status"]["ytmusic"] = "ok"
    p["sources"]["ytmusic"] = {
        "album": ALBUM["album"],
        "album_artist": ALBUM["album_artist"],
        "release_year": None,
        "total_tracks": 5,
        "total_discs": 1,
    }
    p["covers"].append(_cover(f"yt{p['id']}", "ytmusic", 544))
    p["chosen_cover"] = p["covers"][0]["id"]
    push(p)
    await asyncio.sleep(1.2)
    p["source_status"]["deezer"] = "ok"
    p["sources"]["deezer"] = {
        "album": "Kind Of Blue (Legacy Edition)",
        "album_artist": "Miles Davis",
        "release_year": 1959,
        "total_tracks": 6,
        "total_discs": 1,
    }
    p["release"]["release_year"] = 1959
    p["covers"].append(_cover(f"dz{p['id']}", "deezer", 1000))
    push(p)
    await asyncio.sleep(1.5)
    p["source_status"]["musicbrainz"] = "ok"
    p["sources"]["musicbrainz"] = {
        "album": ALBUM["album"],
        "album_artist": ALBUM["album_artist"],
        "release_year": 1959,
        "total_tracks": 5,
        "total_discs": 1,
    }
    if p["_clean"]:
        p["match"] = {
            "status": "confident",
            "chosen": "musicbrainz",
            "candidates": [],
            "reasons": [],
        }
        p["chosen_cover"] = p["covers"][1]["id"]
    else:
        p["match"] = {
            "status": "uncertain",
            "chosen": "ytmusic",
            "candidates": [
                {
                    "source": "musicbrainz",
                    "ref": "mb-1",
                    "album": "Kind of Blue",
                    "album_artist": "Miles Davis",
                    "release_year": 1959,
                    "total_tracks": 5,
                    "total_discs": 1,
                    "differences": [],
                },
                {
                    "source": "deezer",
                    "ref": "dz-2",
                    "album": "Kind Of Blue (Legacy Edition)",
                    "album_artist": "Miles Davis",
                    "release_year": 1959,
                    "total_tracks": 6,
                    "total_discs": 1,
                    "differences": ["1 utwór więcej", "inna nazwa albumu"],
                },
            ],
            "reasons": ["Różna liczba utworów w źródłach"],
        }
        p["issues"] = [
            {
                "id": "i1",
                "kind": "release_match",
                "message": "Niepewne dopasowanie albumu w MusicBrainz (Deezer ma 6 utworów).",
                "actions": [
                    {"id": "use_mb", "label": "Użyj MusicBrainz"},
                    {"id": "keep_yt", "label": "Zostaw z YouTube"},
                    {"id": "choose_manual", "label": "Wybierz ręcznie"},
                ],
                "track_key": None,
                "resolved": None,
            },
            {
                "id": "i2",
                "kind": "cover_low_res",
                "message": "Okładka ma tylko 544×544 px (zalecane co najmniej 600×600).",
                "actions": [
                    {"id": "use_best", "label": "Użyj okładki z Deezera"},
                    {"id": "choose_manual", "label": "Wybierz ręcznie"},
                    {"id": "keep", "label": "Zostaw"},
                ],
                "track_key": None,
                "resolved": None,
            },
            {
                "id": "i3",
                "kind": "audio_match",
                "message": "Niepewne dopasowanie oficjalnego audio (różnica długości 14 s).",
                "actions": [
                    {"id": "use_official", "label": "Użyj oficjalnego audio"},
                    {"id": "use_video", "label": "Zostaw film"},
                ],
                "track_key": p["tracks"][2]["key"],
                "resolved": None,
            },
        ]
    refresh_auto_ready(p)
    push(p)


def apply_patch(p: dict, body: dict) -> None:
    rel = p["release"]
    if "release" in body:
        for k in ("album", "album_artist", "release_year"):
            if k in body["release"]:
                rel[k] = body["release"][k]
    for key, value in (body.get("selected") or {}).items():
        for t in p["tracks"]:
            if t["key"] == key:
                t["selected"] = bool(value)
    for key, value in (body.get("names") or {}).items():
        for t in p["tracks"]:
            if t["key"] == key:
                t["name_override"] = value or None
    if "folder" in body:
        p["folder_override"] = body["folder"] or None
    if "cover" in body:
        p["chosen_cover"] = body["cover"]
    if "format" in body:
        p["_format"] = body["format"]
    for key, version in (body.get("track_version") or {}).items():
        for t in p["tracks"]:
            if t["key"] == key:
                t["origin"] = "official" if version == "official" else "video"
    if "issue" in body:
        issue = next((i for i in p["issues"] if i["id"] == body["issue"]["id"]), None)
        if issue is None:
            raise HTTPException(404, {"code": "not_found", "message_pl": "Nie ma takiej sprawy."})
        issue["resolved"] = body["issue"]["action"]
        if issue["kind"] == "cover_low_res" and body["issue"]["action"] != "keep":
            p["chosen_cover"] = body["issue"].get("value") or p["covers"][-1]["id"]
        if issue["kind"] == "release_match" and body["issue"]["action"] != "keep_yt":
            p["match"]["status"] = "confident"
            p["match"]["chosen"] = "musicbrainz"
    recompute_paths(p)
    refresh_auto_ready(p)


async def run_job(job: dict) -> None:
    def state(s: str) -> None:
        job["state"] = s
        publish(f"job:{job['id']}", "job.state", copy.deepcopy(job))
        publish("queue", "queue.changed", queue_status())

    await asyncio.sleep(1.0)
    state("downloading")
    for n in range(1, job["progress"]["total"] + 1):
        await asyncio.sleep(0.8)
        job["progress"]["done"] = n
        job["progress"]["percent"] = 100.0 * n / job["progress"]["total"]
        publish(f"job:{job['id']}", "job.state", copy.deepcopy(job))
    state("tagging")
    await asyncio.sleep(0.8)
    job["finished_at"] = time.time()
    state("done")


def queue_status() -> dict:
    active = sum(1 for j in jobs.values() if j["state"] in ("downloading", "processing", "tagging"))
    queued = sum(1 for j in jobs.values() if j["state"] == "queued")
    return {"active": active, "queued": queued, "brake": None}


def _svg_cover(seed: str, size: int) -> bytes:
    h = hashlib.sha256(seed.encode()).hexdigest()
    a, b = f"#{h[:6]}", f"#{h[6:12]}"
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 100 100">'
        f'<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{a}"/>'
        f'<stop offset="1" stop-color="{b}"/></linearGradient></defs>'
        f'<rect width="100" height="100" fill="url(#g)"/>'
        f'<circle cx="50" cy="50" r="28" fill="none" stroke="#fff" stroke-opacity=".35" stroke-width="3"/>'
        f"</svg>"
    ).encode()


def create_mock_app() -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def security(request: Request, call_next: Any) -> Response:
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            cookie = request.cookies.get(CSRF_COOKIE)
            header = request.headers.get(CSRF_HEADER)
            if not cookie or cookie != header:
                return JSONResponse(
                    {"detail": {"code": "csrf", "message_pl": "Brak tokenu CSRF."}}, 403
                )
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-cache"  # like the real server for static files
        return response

    @app.get("/", include_in_schema=False)
    async def index(request: Request) -> FileResponse:
        response = FileResponse(STATIC / "index.html", media_type="text/html")
        if not request.cookies.get(CSRF_COOKIE):
            response.set_cookie(CSRF_COOKIE, secrets.token_urlsafe(24), samesite="strict", path="/")
        return response

    app.include_router(events_api.router, prefix="/api")

    @app.get("/api/presets")
    async def presets() -> list[dict]:
        return [{**p, "builtin": True, "position": i} for i, p in enumerate(BUILTIN_PRESETS)]

    @app.get("/api/settings")
    async def settings() -> dict:
        return DEFAULT_SETTINGS

    @app.get("/api/system/status")
    async def status() -> dict:
        return {
            "mode": "native",
            "port": PORT,
            "folders": [
                {"path": "/home/user/Muzyka", "role": "library", "exists": True, "writable": True},
                {"path": "/run/media/user/USB", "role": "extra", "exists": True, "writable": True},
            ],
            "versions": {"app": "0.1.0", "yt_dlp": "2026.11.01"},
            "tools": {},
            "cookies": {"present": False},
        }

    @app.get("/api/queue")
    async def queue() -> dict:
        return queue_status()

    @app.get("/api/library/folders")
    async def library_folders() -> None:
        raise HTTPException(501, {"code": "not_implemented", "message_pl": "Jeszcze niedostępne."})

    @app.post("/api/preview", status_code=202)
    async def create_preview(body: JsonBody) -> dict:
        url = str(body.get("url", ""))
        if "youtube.com" not in url and "youtu.be" not in url:
            raise HTTPException(
                400, {"code": "bad_link", "message_pl": "To nie jest link do YouTube."}
            )
        if "/@" in url or "/channel/" in url:
            raise HTTPException(409, {"code": "is_channel"})
        p = new_preview(url)
        _spawn(fill_preview(p))
        return {"id": p["id"]}

    @app.get("/api/preview/{pid}")
    async def get_preview(pid: str) -> dict:
        if pid not in previews:
            raise HTTPException(404, {"code": "not_found", "message_pl": "Nie ma podglądu."})
        return public(previews[pid])

    @app.patch("/api/preview/{pid}")
    async def patch_preview(pid: str, body: JsonBody) -> dict:
        p = previews.get(pid)
        if p is None:
            raise HTTPException(404, {"code": "not_found", "message_pl": "Nie ma podglądu."})
        apply_patch(p, body)
        push(p)
        return public(p)

    @app.post("/api/jobs", status_code=201)
    async def create_job(body: JsonBody) -> dict:
        p = previews.get(str(body.get("preview_id")))
        if p is None:
            raise HTTPException(404, {"code": "not_found", "message_pl": "Nie ma podglądu."})
        jid = uuid.uuid4().hex[:12]
        selected = [t for t in p["tracks"] if t["selected"]]
        job = {
            "id": jid,
            "preview_id": p["id"],
            "state": "queued",
            "title": p["release"]["album"],
            "artist": p["release"]["album_artist"],
            "cover_thumb": None,
            "format": body.get("format"),
            "target_root": body.get("target_root"),
            "folder": None,
            "created_at": time.time(),
            "started_at": None,
            "finished_at": None,
            "error": None,
            "needs_review": False,
            "review_reasons": [],
            "progress": {"done": 0, "total": len(selected), "percent": 0.0},
            "tracks": [],
        }
        jobs[jid] = job
        publish("queue", "queue.changed", queue_status())
        _spawn(run_job(job))
        return {"id": jid}

    @app.get("/api/covers/{cover_id}/{variant}")
    async def cover(cover_id: str, variant: str) -> Response:
        size = 300 if variant == "thumb" else 1000
        return Response(_svg_cover(cover_id, size), media_type="image/svg+xml")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


app = create_mock_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
