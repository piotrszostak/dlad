"""Jobs and queue API (T13). Shapes: see the docstring of app/jobs.py."""

from __future__ import annotations

from typing import Any, NoReturn

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from app import jobs, settings
from app.i18n import tr
from app.jobs import JobError, get_manager, set_manager
from app.models import Format, JobSpec

router = APIRouter()

_STATUS = {
    "not_found": 404,
    "preview_not_found": 404,
    "busy": 409,
    "not_active": 409,
    "nothing_to_retry": 409,
}


class JobCreate(BaseModel):
    preview_id: str = Field(min_length=1, max_length=128)
    preset_id: str | None = None
    format: Format | None = None
    target_root: str | None = None
    overrides: dict[str, Any] = Field(default_factory=dict)


class AutostartBody(BaseModel):
    enabled: bool


def _raise(exc: JobError) -> NoReturn:
    raise HTTPException(
        status_code=_STATUS.get(exc.code, 400),
        detail={"code": exc.code, "message_pl": exc.message_pl},
    ) from exc


def _bad_request(message_pl: str, code: str = "bad_request") -> NoReturn:
    raise HTTPException(status_code=400, detail={"code": code, "message_pl": message_pl})


def _job_or_404(job_id: str) -> dict:
    job = get_manager().get_job(job_id)
    if job is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "not_found", "message_pl": tr("Nie ma takiego zadania.")},
        )
    return job


async def startup() -> None:
    await get_manager().start()


async def shutdown() -> None:
    await get_manager().stop()
    set_manager(None)


@router.post("/jobs", status_code=201)
async def post_jobs(body: JobCreate) -> JSONResponse:
    found = jobs.current_preview(body.preview_id)
    if found is None:
        _raise(JobError("preview_not_found", tr("Nie znaleziono podglądu. Wklej link ponownie.")))
    overrides = dict(body.overrides)
    # The choice made in the preview's collision issue wins over the preset's policy.
    chosen = next((i.resolved for i in found.issues if i.kind == "collision" and i.resolved), None)
    if chosen is not None and "collision_policy" not in overrides:
        overrides["collision_policy"] = chosen
    if body.format is not None:
        overrides["format"] = body.format.value
    if body.target_root is not None:
        overrides["target_root"] = body.target_root
    try:
        options = settings.resolve_job_options(body.preset_id, overrides)
    except ValueError as exc:
        _bad_request(str(exc), "bad_options")
    spec = JobSpec(
        preview_id=found.id,
        preset_id=options["preset_id"],
        format=Format(options["format"]),
        target_root=options["target_root"],
        template=options["template"],
        collision_policy=options["collision_policy"],
        sponsorblock=options["sponsorblock"],
        replaygain=bool(options["replaygain"]),
        ydl_extra=options["ydl_extra"],
        selected_keys=[t.key for t in found.tracks if t.selected and t.video_id],
    )
    try:
        job_id = await get_manager().submit(spec)
    except JobError as exc:
        _raise(exc)
    return JSONResponse({"id": job_id}, status_code=201)


@router.get("/jobs")
async def get_jobs(
    state: str | None = None, q: str | None = None, cursor: str | None = None, limit: int = 50
) -> dict:
    try:
        return get_manager().list_jobs(state=state, q=q, cursor=cursor, limit=limit)
    except JobError as exc:
        _raise(exc)


@router.delete("/jobs")
async def delete_jobs(state: str) -> dict:
    try:
        return {"deleted": get_manager().clear(state)}
    except JobError as exc:
        _raise(exc)


@router.post("/jobs/retry-failed")
async def post_jobs_retry_failed() -> dict:
    return {"count": await get_manager().retry_failed()}


@router.get("/jobs/{job_id}")
async def get_jobs_job_id(job_id: str) -> dict:
    return _job_or_404(job_id)


@router.post("/jobs/{job_id}/cancel")
async def post_jobs_job_id_cancel(job_id: str) -> dict:
    try:
        await get_manager().cancel(job_id)
    except JobError as exc:
        _raise(exc)
    return _job_or_404(job_id)


@router.post("/jobs/{job_id}/retry")
async def post_jobs_job_id_retry(job_id: str) -> dict:
    try:
        await get_manager().retry(job_id)
    except JobError as exc:
        _raise(exc)
    return _job_or_404(job_id)


@router.get("/jobs/{job_id}/log", response_class=PlainTextResponse)
async def get_jobs_job_id_log(job_id: str) -> PlainTextResponse:
    try:
        text = get_manager().job_log(job_id)
    except JobError as exc:
        _raise(exc)
    return PlainTextResponse(text, media_type="text/plain; charset=utf-8")


@router.post("/queue/start")
async def post_queue_start() -> dict:
    await get_manager().start_queue()
    return get_manager().status()


@router.put("/queue/autostart")
async def put_queue_autostart(body: AutostartBody) -> dict:
    get_manager().set_autostart(body.enabled)
    return get_manager().status()


@router.post("/queue/resume")
async def post_queue_resume() -> dict:
    await get_manager().resume()
    return get_manager().status()


@router.get("/queue")
async def get_queue() -> dict:
    return get_manager().status()
