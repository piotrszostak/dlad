"""API router (T14). Stub: every endpoint answers 501 until implemented."""

from __future__ import annotations

from fastapi import APIRouter

from app.api import not_implemented

router = APIRouter()


@router.post("/preview")
async def post_preview() -> None:
    not_implemented()


@router.get("/preview/{preview_id}")
async def get_preview_preview_id(preview_id: str) -> None:
    not_implemented()


@router.patch("/preview/{preview_id}")
async def patch_preview_preview_id(preview_id: str) -> None:
    not_implemented()
