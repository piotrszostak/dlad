"""Mock API for manual checks of the Queue and Settings screens (T16). Not collected by pytest.

Run from the repository root:  python tests/ui_mock_t16.py  ->  http://127.0.0.1:8767

Extends tests/ui_mock.py (T15) with: job list with sample jobs in every state, cancel / retry /
clear / log, download history, the brake (active for 90 s after start; POST
/api/_mock/brake turns it on again), settings PUT with the real validation, presets CRUD,
template preview (a simplified evaluator), cookies upload/delete.
"""

from __future__ import annotations

import asyncio
import copy
import os
import re
import sys
import time
import uuid
from pathlib import Path
from typing import Annotated, Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi import APIRouter, Body, FastAPI, HTTPException, UploadFile  # noqa: E402
from fastapi.responses import PlainTextResponse  # noqa: E402

from app import settings as settings_mod  # noqa: E402
from tests import ui_mock  # noqa: E402

PORT = int(os.environ.get("DLAD_PORT", "8767"))
JsonBody = Annotated[dict, Body()]
LIBRARY = "/home/user/Muzyka"
FOLDERS = [
    {"path": LIBRARY, "role": "library", "exists": True, "writable": True, "free": 212_400_000_000},
    {"path": "/run/media/user/USB", "role": "extra", "exists": True, "writable": True},
    {"path": "/mnt/nas/muzyka", "role": "extra", "exists": True, "writable": False},
]

mock_settings: dict = copy.deepcopy(settings_mod.DEFAULT_SETTINGS)
presets: list[dict] = [
    {**copy.deepcopy(p), "builtin": True, "position": i}
    for i, p in enumerate(settings_mod.BUILTIN_PRESETS)
]
state: dict[str, Any] = {"cookies": False, "brake_until": time.time() + 90}
jobs = ui_mock.jobs


def queue_status() -> dict:
    active = sum(1 for j in jobs.values() if j["state"] in ("downloading", "processing", "tagging"))
    queued = sum(1 for j in jobs.values() if j["state"] == "queued")
    until = state["brake_until"]
    brake = None
    if until and until > time.time():
        brake = {"reason": "YouTube poprosił o potwierdzenie, że nie jesteś botem.", "until": until}
    return {
        "active": active,
        "queued": queued,
        "brake": brake,
    }


ui_mock.queue_status = queue_status  # run_job publishes queue.changed with this status


def _error(status: int, message: str, code: str = "invalid") -> HTTPException:
    return HTTPException(status, {"code": code, "message_pl": message})


def _track(n: int, title: str, state_: str, error: str | None = None) -> dict:
    return {
        "key": f"t{n}",
        "title": title,
        "state": state_,
        "percent": 100.0 if state_ == "done" else None,
        "error_code": "unavailable" if error else None,
        "error_message": error,
        "final_path": None,
    }


def _job(title: str, artist: str, state_: str, tracks: list[dict], **extra: Any) -> dict:
    jid = uuid.uuid4().hex[:12]
    done = sum(1 for t in tracks if t["state"] in ("done", "skipped"))
    job = {
        "id": jid,
        "preview_id": "p",
        "state": state_,
        "title": title,
        "artist": artist,
        "cover_thumb": f"/api/covers/{jid}/thumb",
        "format": "opus",
        "target_root": LIBRARY,
        "folder": None,
        "created_at": time.time() - len(jobs) * 60,
        "started_at": None,
        "finished_at": None,
        "error": None,
        "needs_review": False,
        "review_reasons": [],
        "progress": {"done": done, "total": len(tracks), "percent": 100.0 * done / len(tracks)},
        "tracks": tracks,
    }
    job.update(extra)
    jobs[jid] = job
    return job


def _list_of(job: dict) -> str:
    if job["state"] in ("queued", "downloading", "processing", "tagging"):
        return "active"
    return "history" if job.get("cleared") else "recent"


def seed() -> None:
    names = ["Intro", "Druga", "Trzecia", "Czwarta", "Piąta", "Szósta"]
    _job("Kind of Blue", "Miles Davis", "done", [_track(i, n, "done") for i, n in enumerate(names)])
    _job(
        "In Rainbows",
        "Radiohead",
        "error",
        [
            _track(0, "15 Step", "done"),
            _track(1, "Bodysnatchers", "error", "Film jest niedostępny."),
        ]
        + [_track(2, "Nude", "error", "Treść niedostępna w Twoim regionie.")],
        error={"code": "partial", "message_pl": "Nie udało się pobrać 2 utworów."},
    )
    _job("Blue Train", "John Coltrane", "cancelled", [_track(0, "Blue Train", "queued")])
    _job(
        "Bardzo długi tytuł albumu, który nie mieści się w jednej linii karty kolejki",
        "Wykonawca",
        "queued",
        [_track(i, n, "queued") for i, n in enumerate(names)],
    )
    for i in range(1, 60):
        state_ = ("done", "cancelled", "error", "done")[i % 4]
        _job(
            f"Dawny album {i}",
            "Wykonawca",
            state_,
            [_track(n, t, "done" if n < 3 else "queued") for n, t in enumerate(names)],
            finished_at=time.time() - i * 86400,
            error={"code": "network", "message_pl": "Brak połączenia z YouTube."}
            if state_ == "error"
            else None,
            cleared=True,
        )
    live = [_track(i, n, "queued") for i, n in enumerate(names[:4])]
    _job("A Love Supreme", "John Coltrane", "downloading", live)


async def animate() -> None:
    """Loop progress of the "downloading" seed job so the bars move."""
    while True:
        for job in list(jobs.values()):
            if job["state"] != "downloading" or not job["tracks"]:
                continue
            tracks = job["tracks"]
            current = next((t for t in tracks if t["state"] != "done"), None)
            if current is None:
                for t in tracks:
                    t["state"], t["percent"] = "queued", None
                job["progress"].update(done=0, percent=0.0)
                current = tracks[0]
            current["state"] = "downloading"
            current["percent"] = (current["percent"] or 0) + 20
            ui_mock.publish(
                f"job:{job['id']}",
                "job.progress",
                {
                    "job_id": job["id"],
                    "track_key": current["key"],
                    "stage": "download",
                    "percent": current["percent"],
                    "speed_bps": 1.6e6,
                    "eta_s": 4,
                    "message": None,
                },
            )
            if current["percent"] >= 100:
                current["state"] = "done"
                done = sum(1 for t in tracks if t["state"] == "done")
                job["progress"].update(done=done, percent=100.0 * done / len(tracks))
                ui_mock.publish(f"job:{job['id']}", "job.state", copy.deepcopy(job))
        await asyncio.sleep(0.7)


def _preview_template(template: str) -> list[str]:
    """Rough stand-in for naming.preview_template (only the fields and forms used here)."""
    pattern = re.compile(r"%\((\w+)(?:&([^|)]*)\|([^)]*))?\)(\d*)([sd])")
    out = []
    for year, disc in ((2024, None), (2024, 2), (None, None)):
        values = {
            "album_artist": "Wykonawca",
            "artist": "Wykonawca",
            "album": "Album",
            "release_year": year,
            "disc_number": disc,
            "track_number": 1,
            "title": "Tytuł utworu",
        }

        def sub(m: re.Match, values: dict = values) -> str:
            field, then, other, width, kind = m.groups()
            if field not in values:
                raise ValueError(f"Nieznane pole szablonu „{field}”.")
            value = values[field]
            if then is not None:
                return then.replace("{}", str(value)) if value else other
            if value is None:
                return "NA"
            return f"{int(value):{width}d}" if kind == "d" else str(value)

        text = pattern.sub(sub, template)
        if "%(" in text:
            raise ValueError("Nieprawidłowy szablon nazwy: niedomknięte pole %(…).")
        out.append(text)
    return out


def create_app() -> FastAPI:
    app = ui_mock.create_mock_app()
    seed()
    animating: list[bool] = []
    router = APIRouter(prefix="/api")

    @router.get("/queue")
    async def queue() -> dict:
        return queue_status()

    @router.post("/queue/resume")
    async def resume() -> dict:
        state["brake_until"] = None
        ui_mock.publish("system", "system.brake", {"reason": None, "until": None})
        ui_mock.publish("queue", "queue.changed", queue_status())
        return {"ok": True}

    @router.post("/_mock/brake")
    async def brake() -> dict:
        state["brake_until"] = time.time() + 600
        ui_mock.publish("system", "system.brake", queue_status()["brake"])
        return {"ok": True}

    @router.get("/jobs")
    async def list_jobs(
        state: str | None = None, q: str = "", cursor: int = 0, limit: int = 50
    ) -> dict:
        if not animating:
            animating.append(True)
            ui_mock._spawn(animate())
        items = [
            j
            for j in jobs.values()
            if state in (None, _list_of(j))
            and q.casefold() in f"{j['title']} {j['artist']}".casefold()
        ]
        more = len(items) > cursor + limit
        return {
            "items": items[cursor : cursor + limit],
            "next_cursor": str(cursor + limit) if more else None,
        }

    @router.delete("/jobs")
    async def clear_jobs(state: str) -> dict:
        if state == "history":
            gone = [k for k, j in jobs.items() if _list_of(j) == "history"]
            for k in gone:
                del jobs[k]
        else:
            states = ("done", "cancelled") if state == "done" else ("error",)
            gone = [k for k, j in jobs.items() if _list_of(j) == "recent" and j["state"] in states]
            for k in gone:
                jobs[k]["cleared"] = True
        ui_mock.publish("queue", "queue.changed", queue_status())
        return {"deleted": len(gone)}

    @router.post("/jobs/retry-failed")
    async def retry_failed() -> dict:
        failed = [j for j in jobs.values() if j["state"] == "error" and _list_of(j) == "recent"]
        for job in failed:
            await retry(job["id"])
        return {"retried": len(failed)}

    def _get(jid: str) -> dict:
        if jid not in jobs:
            raise _error(404, "Nie ma takiego zadania.", "not_found")
        return jobs[jid]

    @router.post("/jobs/{jid}/cancel")
    async def cancel(jid: str) -> dict:
        job = _get(jid)
        job["state"] = "cancelled"
        ui_mock.publish(f"job:{jid}", "job.state", copy.deepcopy(job))
        ui_mock.publish("queue", "queue.changed", queue_status())
        return {"ok": True}

    @router.post("/jobs/{jid}/retry")
    async def retry(jid: str) -> dict:
        job = _get(jid)
        job.update(state="queued", error=None, tracks=[], cleared=False)
        job["progress"].update(done=0, percent=0.0)
        ui_mock.publish(f"job:{jid}", "job.state", copy.deepcopy(job))
        ui_mock._spawn(ui_mock.run_job(job))
        return {"ok": True}

    @router.get("/jobs/{jid}/log", response_class=PlainTextResponse)
    async def job_log(jid: str) -> str:
        job = _get(jid)
        return (
            f"[12:00:01] Start zadania {jid}: {job['title']}\n"
            "[12:00:02] Pobieranie: https://www.youtube.com/watch?v=… (opus)\n"
            "<script>alert('to musi być zwykły tekst')</script>\n"
            "[12:00:09] Gotowe.\n"
        )

    @router.get("/settings")
    async def get_settings() -> dict:
        return mock_settings

    @router.put("/settings")
    async def put_settings(patch: JsonBody) -> dict:
        try:
            for key, value in patch.items():
                if key == "default_preset":
                    if not any(p["id"] == value for p in presets):
                        raise ValueError("Wybrany zestaw ustawień nie istnieje.")
                    clean = value
                else:
                    clean = settings_mod._validate_setting(key, value)
                mock_settings[key] = clean
        except ValueError as exc:
            raise _error(400, str(exc)) from None
        return mock_settings

    @router.post("/settings/template-preview")
    async def template_preview(template: Annotated[str, Body(embed=True)]) -> dict:
        await asyncio.sleep(0.15)
        try:
            return {"examples": _preview_template(settings_mod.validate_template(template))}
        except ValueError as exc:
            raise _error(400, str(exc)) from None

    @router.get("/presets")
    async def get_presets() -> list[dict]:
        return presets

    def _clean_preset(body: dict, base: dict | None) -> tuple[str, dict]:
        name = body.get("name")
        if not isinstance(name, str) or not name.strip() or len(name) > 80:
            raise _error(400, "Nazwa zestawu musi mieć od 1 do 80 znaków.")
        data = {**(base or presets[0]["data"]), **(body.get("data") or {})}
        try:
            if data.get("template") is not None:
                settings_mod.validate_template(data["template"])
            if data.get("target_root") not in (None, *(f["path"] for f in FOLDERS)):
                raise ValueError("Folder docelowy musi być jednym z dozwolonych folderów.")
            data["ydl_extra"] = settings_mod.validate_ydl_extra(data.get("ydl_extra") or {})
        except ValueError as exc:
            raise _error(400, str(exc)) from None
        return name.strip(), data

    @router.post("/presets", status_code=201)
    async def create_preset(body: JsonBody) -> dict:
        name, data = _clean_preset(body, None)
        preset = {"id": f"p-{uuid.uuid4().hex[:8]}", "name": name, "builtin": False}
        preset.update(position=len(presets), data=data)
        presets.append(preset)
        return preset

    @router.put("/presets/{pid}")
    async def update_preset(pid: str, body: JsonBody) -> dict:
        preset = next((p for p in presets if p["id"] == pid), None)
        if preset is None:
            raise _error(404, "Nie ma takiego zestawu ustawień.", "not_found")
        preset["name"], preset["data"] = _clean_preset(body, preset["data"])
        return preset

    @router.delete("/presets/{pid}")
    async def delete_preset(pid: str) -> dict:
        preset = next((p for p in presets if p["id"] == pid), None)
        if preset is None:
            raise _error(404, "Nie ma takiego zestawu ustawień.", "not_found")
        if preset["builtin"]:
            raise _error(400, "Wbudowanego zestawu nie można usunąć.", "builtin")
        presets.remove(preset)
        return {"ok": True}

    @router.post("/settings/cookies")
    async def upload_cookies(file: UploadFile) -> dict:
        raw = await file.read(settings_mod.MAX_COOKIES_BYTES + 1)
        try:
            settings_mod.validate_cookies_text(raw)
        except ValueError as exc:
            raise _error(400, str(exc), "bad_cookies") from None
        state["cookies"] = True
        return {"present": True}

    @router.delete("/settings/cookies")
    async def delete_cookies() -> dict:
        state["cookies"] = False
        return {"present": False}

    @router.get("/system/status")
    async def status() -> dict:
        return {
            "app_version": "0.1.0",
            "mode": "native",
            "port": PORT,
            "folders": FOLDERS,
            "data_dir": {"path": "/home/user/.local/share/dlad", "role": "data"},
            "versions": {"yt_dlp": "2026.12.06", "yt_dlp_ejs": "0.3.2"},
            "tools": {
                "ffmpeg": {"ok": True, "version": "7.1"},
                "deno": {"ok": False, "version": "2.1.4", "min": "2.3.0"},
                "ytmusicapi": {"ok": True, "version": "1.11.0"},
            },
            "cookies": {"present": state["cookies"]},
            "pot": {"enabled": False, "plugin": None, "version": None, "problem": None},
        }

    # Our routes replace the same paths in ui_mock.
    ours = {(r.path, m) for r in router.routes for m in getattr(r, "methods", ())}
    app.router.routes[:] = [
        r
        for r in app.router.routes
        if not any((getattr(r, "path", None), m) in ours for m in getattr(r, "methods", ()))
    ]
    app.include_router(router)
    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
