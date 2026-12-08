"""API router (T08). Stub: every endpoint answers 501 until implemented."""

from __future__ import annotations

from fastapi import APIRouter

from app.api import not_implemented

router = APIRouter()


@router.get("/system/status")
async def get_system_status() -> None:
    not_implemented()
