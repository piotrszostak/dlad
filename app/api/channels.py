"""Channels and the SponsorBlock switch of a preview (T19).

- POST /channels {"url"} -> 200 {"name": str|None, "items": [{"id", "kind", "title", "year",
  "url", "cover"}]}; 400 bad_link (not a channel), 404 not_found (no such channel),
  404 empty, 502 failure ({"code", "message_pl"}).
- PUT /sponsorblock/{preview_id} {"enabled": bool} -> 200 to_dict(Preview). The PATCH
  /preview contract has no SponsorBlock key, so the switch in "Szczegóły" uses this path
  (owner T19); POST /jobs then follows the preview's choice.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Body, HTTPException

from app import links
from app import preview as preview_mod
from app.i18n import tr
from app.metadata import channels
from app.models import to_dict

router = APIRouter()

_CODES = {400: "bad_link", 404: "empty"}


@router.post("/channels")
async def post_channels(body: Annotated[dict[str, Any], Body()]) -> dict:
    url = body.get("url")
    if not isinstance(url, str):
        raise HTTPException(
            status_code=400, detail={"code": "bad_link", "message_pl": tr(links.ERR_EMPTY)}
        )
    try:
        return await channels.channel_overview(url)
    except channels.ChannelError as exc:
        raise HTTPException(
            status_code=exc.status,
            detail={
                "code": exc.code or _CODES.get(exc.status, "channel_failed"),
                "message_pl": exc.message_pl,
            },
        ) from None


@router.put("/sponsorblock/{preview_id}")
async def put_sponsorblock(preview_id: str, body: Annotated[dict[str, Any], Body()]) -> dict:
    enabled = body.get("enabled")
    if not isinstance(enabled, bool):
        raise HTTPException(
            status_code=400,
            detail={
                "code": "invalid",
                "message_pl": tr("Pole „enabled” musi być prawdą albo fałszem."),
            },
        )
    try:
        updated = await preview_mod.set_sponsorblock(preview_id, enabled)
    except preview_mod.PreviewNotFound:
        raise HTTPException(
            status_code=404,
            detail={"code": "not_found", "message_pl": tr("Nie ma takiego podglądu.")},
        ) from None
    except preview_mod.PreviewError as exc:
        raise HTTPException(
            status_code=400, detail={"code": "invalid", "message_pl": exc.message_pl}
        ) from None
    return to_dict(updated)
