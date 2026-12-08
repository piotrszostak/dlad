"""Event bus and SSE (T08, contract 4.4).

Topics: "preview:<id>", "job:<id>", "queue", "system".
Event types: preview.updated (full Preview), job.progress (ProgressEvent),
job.state, queue.changed, system.update_available, system.brake.
Per topic at most 4 events per second leave the bus (latest state wins per
(topic, type)); types ending in ".done"/".error" and job.state are never dropped.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

MAX_EVENTS_PER_SECOND = 4


class EventBus:
    def publish(self, topic: str, type: str, data: Any) -> None:
        """Non-blocking; safe to call from the event loop thread."""
        raise NotImplementedError

    def publish_threadsafe(self, topic: str, type: str, data: Any) -> None:
        """Same as publish, callable from other threads."""
        raise NotImplementedError

    def subscribe(self, topics: list[str]) -> AsyncIterator[dict]:
        """Yields {"topic", "type", "data"} for the given topics (prefix "job:*" allowed)."""
        raise NotImplementedError


_bus: EventBus | None = None


def get_bus() -> EventBus:
    global _bus
    if _bus is None:
        _bus = EventBus()
    return _bus


def publish(topic: str, type: str, data: Any) -> None:
    get_bus().publish(topic, type, data)
