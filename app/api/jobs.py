"""API router (T13). Stub: every endpoint answers 501 until implemented."""

from __future__ import annotations

from fastapi import APIRouter

from app.api import not_implemented

router = APIRouter()


@router.post("/jobs")
async def post_jobs() -> None:
    not_implemented()


@router.get("/jobs")
async def get_jobs() -> None:
    not_implemented()


@router.delete("/jobs")
async def delete_jobs() -> None:
    not_implemented()


@router.get("/jobs/{job_id}")
async def get_jobs_job_id(job_id: str) -> None:
    not_implemented()


@router.post("/jobs/{job_id}/cancel")
async def post_jobs_job_id_cancel(job_id: str) -> None:
    not_implemented()


@router.post("/jobs/{job_id}/retry")
async def post_jobs_job_id_retry(job_id: str) -> None:
    not_implemented()


@router.post("/jobs/retry-failed")
async def post_jobs_retry_failed() -> None:
    not_implemented()


@router.get("/jobs/{job_id}/log")
async def get_jobs_job_id_log(job_id: str) -> None:
    not_implemented()


@router.post("/queue/start")
async def post_queue_start() -> None:
    not_implemented()


@router.put("/queue/autostart")
async def put_queue_autostart() -> None:
    not_implemented()


@router.post("/queue/resume")
async def post_queue_resume() -> None:
    not_implemented()


@router.get("/queue")
async def get_queue() -> None:
    not_implemented()
