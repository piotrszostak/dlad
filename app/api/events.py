"""Server-Sent Events: GET /api/events?topics=a,b (T08, contract 4.4).

Stream format: every event is one unnamed SSE message (EventSource `onmessage`)
whose `data` is JSON {"topic", "type", "data"}; comment lines (": ping") are
heartbeats. Topics: "queue", "system", "job:<id>", "preview:<id>", or the
prefix forms "job:*" / "preview:*".
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator, Awaitable, Callable

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

from app.events import Subscription, get_bus
from app.i18n import tr
from app.models import to_dict

router = APIRouter()

HEARTBEAT_S = 15.0
MAX_TOPICS = 50
_TOPIC_RE = re.compile(r"^(queue|system|(job|preview):(\*|[A-Za-z0-9_.-]{1,64}))$")


def parse_topics(raw: str) -> list[str]:
    topics = [t.strip() for t in raw.split(",") if t.strip()]
    if not topics or len(topics) > MAX_TOPICS or not all(_TOPIC_RE.match(t) for t in topics):
        raise HTTPException(
            status_code=400,
            detail={"code": "bad_topics", "message_pl": tr("Nieprawidłowa lista tematów zdarzeń.")},
        )
    return topics


def format_event(event: dict) -> str:
    payload = json.dumps(to_dict(event), ensure_ascii=False, separators=(",", ":"))
    return f"data: {payload}\n\n"


async def sse_stream(
    sub: Subscription,
    is_disconnected: Callable[[], Awaitable[bool]],
    *,
    heartbeat_s: float | None = None,
) -> AsyncIterator[str]:
    """SSE text chunks until the client goes away; always closes the subscription."""
    interval = HEARTBEAT_S if heartbeat_s is None else heartbeat_s
    try:
        yield "retry: 3000\n\n"
        while not await is_disconnected():
            try:
                event = await asyncio.wait_for(sub.__anext__(), timeout=interval)
            except TimeoutError:
                yield ": ping\n\n"
                continue
            except StopAsyncIteration:
                break
            yield format_event(event)
    finally:
        sub.close()


@router.get("/events")
async def get_events(request: Request, topics: str = Query(..., max_length=4000)):
    sub = get_bus().subscribe(parse_topics(topics))
    return StreamingResponse(
        sse_stream(sub, request.is_disconnected),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        background=BackgroundTask(sub.close),
    )
