"""API router (T11). Stub: every endpoint answers 501 until implemented."""

from __future__ import annotations

from fastapi import APIRouter

from app.api import not_implemented

router = APIRouter()


@router.get("/covers/{cover_id}/thumb")
async def get_covers_cover_id_thumb(cover_id: str) -> None:
    not_implemented()


@router.get("/covers/{cover_id}/full")
async def get_covers_cover_id_full(cover_id: str) -> None:
    not_implemented()
