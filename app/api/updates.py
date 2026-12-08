"""API router (T22). Stub: every endpoint answers 501 until implemented."""

from __future__ import annotations

from fastapi import APIRouter

from app.api import not_implemented

router = APIRouter()


@router.get("/system/update")
async def get_system_update() -> None:
    not_implemented()


@router.post("/system/update")
async def post_system_update() -> None:
    not_implemented()
