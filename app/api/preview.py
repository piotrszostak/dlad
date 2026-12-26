"""Preview endpoints (T14): POST /preview, GET /preview/{id}, PATCH /preview/{id}."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Body, HTTPException

from app import links
from app import preview as preview_mod
from app.i18n import tr
from app.models import to_dict

router = APIRouter()


def _not_found() -> dict:
    return {"code": "not_found", "message_pl": tr("Nie ma takiego podglądu.")}


@router.post("/preview", status_code=202)
async def post_preview(body: Annotated[dict[str, Any], Body()]) -> dict:
    url = body.get("url")
    if not isinstance(url, str):
        raise HTTPException(
            status_code=400, detail={"code": "bad_link", "message_pl": tr(links.ERR_EMPTY)}
        )
    try:
        preview_id = await preview_mod.create_preview(url)
    except links.LinkError as exc:
        raise HTTPException(
            status_code=400, detail={"code": "bad_link", "message_pl": exc.message_pl}
        ) from None
    except preview_mod.ChannelLink:
        message = tr("To link do kanału. Kanały obsługuje osobny widok.")
        raise HTTPException(
            status_code=409, detail={"code": "is_channel", "message_pl": message}
        ) from None
    return {"id": preview_id}


@router.get("/preview/{preview_id}")
async def get_preview_preview_id(preview_id: str) -> dict:
    found = preview_mod.get_preview(preview_id)
    if found is None:
        raise HTTPException(status_code=404, detail=_not_found())
    return to_dict(found)


@router.patch("/preview/{preview_id}")
async def patch_preview_preview_id(
    preview_id: str, patch: Annotated[dict[str, Any], Body()]
) -> dict:
    try:
        updated = await preview_mod.patch_preview(preview_id, patch)
    except preview_mod.PreviewNotFound:
        raise HTTPException(status_code=404, detail=_not_found()) from None
    except preview_mod.PreviewError as exc:
        raise HTTPException(
            status_code=400, detail={"code": "invalid", "message_pl": exc.message_pl}
        ) from None
    return to_dict(updated)
