"""API router (T19). Stub: every endpoint answers 501 until implemented."""

from __future__ import annotations

from fastapi import APIRouter

from app.api import not_implemented

router = APIRouter()


@router.post("/channels")
async def post_channels() -> None:
    not_implemented()
