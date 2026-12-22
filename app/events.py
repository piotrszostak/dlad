"""Event bus and SSE (T08, contract 4.4).

Topics: "preview:<id>", "job:<id>", "queue", "system".
Event types: preview.updated (full Preview), job.progress (ProgressEvent),
job.state, queue.changed, system.update_available, system.brake.
Per topic at most 4 events per second leave the bus (latest state wins per
(topic, type)); types ending in ".done"/".error" and job.state are never dropped.

Throttling: each topic keeps the send times of the last second. When the
window is full, the event waits in a per-type slot (a newer event of the same
type replaces it) and a timer releases it once the window allows. A lossless
event first flushes the waiting ones of its topic (order is kept) and is then
sent at once, even above the limit.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger("dlad.events")

MAX_EVENTS_PER_SECOND = 4
WINDOW_S = 1.0
QUEUE_SIZE = 1000
LOSSLESS_TYPES = frozenset({"job.state"})


def is_lossless(type: str) -> bool:
    return type in LOSSLESS_TYPES or type.endswith(".done") or type.endswith(".error")


def topic_matches(pattern: str, topic: str) -> bool:
    """Exact topic, or a prefix pattern ending in "*" (e.g. "job:*")."""
    if pattern.endswith("*"):
        return topic.startswith(pattern[:-1])
    return pattern == topic


@dataclass
class _TopicState:
    sent: deque[float] = field(default_factory=deque)
    pending: dict[str, Any] = field(default_factory=dict)
    timer: bool = False


class Subscription:
    """Async iterator of {"topic", "type", "data"}; registered at creation."""

    def __init__(self, bus: EventBus, patterns: list[str]) -> None:
        self._bus = bus
        self.patterns = list(patterns)
        self.queue: asyncio.Queue[dict] = asyncio.Queue(maxsize=QUEUE_SIZE)
        self.closed = False
        self._closed_event = asyncio.Event()

    def matches(self, topic: str) -> bool:
        return any(topic_matches(p, topic) for p in self.patterns)

    def put(self, event: dict) -> None:
        if self.queue.full():
            # Slow client: drop its oldest event rather than block the bus.
            self.queue.get_nowait()
            log.warning("SSE subscriber too slow, dropped an event")
        self.queue.put_nowait(event)

    def __aiter__(self) -> Subscription:
        return self

    async def __anext__(self) -> dict:
        if self.closed:
            raise StopAsyncIteration
        if not self.queue.empty():
            return self.queue.get_nowait()
        # close() must wake a reader blocked here, otherwise an open SSE response
        # never finishes and uvicorn waits for it forever on shutdown.
        getter = asyncio.ensure_future(self.queue.get())
        closer = asyncio.ensure_future(self._closed_event.wait())
        try:
            await asyncio.wait({getter, closer}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            closer.cancel()
            if not getter.done():
                getter.cancel()
        if getter.done() and not getter.cancelled():
            return getter.result()
        raise StopAsyncIteration

    async def aclose(self) -> None:
        self.close()

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self._closed_event.set()
            self._bus._unsubscribe(self)


Scheduler = Callable[[float, Callable[[], None]], object]


class EventBus:
    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        schedule: Scheduler | None = None,
    ) -> None:
        """`clock` and `schedule(delay_s, callback)` are injectable for tests."""
        self._clock = clock
        self._schedule = schedule
        self._lock = threading.RLock()
        self._topics: dict[str, _TopicState] = {}
        self._subs: list[Subscription] = []
        self._loop: asyncio.AbstractEventLoop | None = None
        self._closed_all = False

    # ------------------------------------------------------------------ publish

    def publish(self, topic: str, type: str, data: Any) -> None:
        """Non-blocking; safe to call from the event loop thread."""
        self._remember_loop()
        with self._lock:
            now = self._clock()
            st = self._topics.setdefault(topic, _TopicState())
            if is_lossless(type):
                for pending_type, pending_data in list(st.pending.items()):
                    self._emit(st, topic, pending_type, pending_data, now)
                st.pending.clear()
                self._emit(st, topic, type, data, now)
                return
            self._flush(st, topic, now)
            if not st.pending and self._allowed(st, now):
                self._emit(st, topic, type, data, now)
            else:
                st.pending[type] = data  # latest state wins
                self._arm_timer(topic, st, now)
            if len(self._topics) > 1000:
                self._purge_idle(now)

    def publish_threadsafe(self, topic: str, type: str, data: Any) -> None:
        """Same as publish, callable from other threads."""
        loop = self._loop
        if loop is not None and loop.is_running() and not loop.is_closed():
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is not loop:
                loop.call_soon_threadsafe(self.publish, topic, type, data)
                return
        self.publish(topic, type, data)

    # ---------------------------------------------------------------- subscribe

    def subscribe(self, topics: list[str]) -> Subscription:
        """Yields {"topic", "type", "data"} for the given topics (prefix "job:*" allowed)."""
        self._remember_loop()
        sub = Subscription(self, topics)
        with self._lock:
            if self._closed_all:
                sub.close()
            else:
                self._subs.append(sub)
        return sub

    def close_all(self) -> None:
        """Server shutdown: ends every open stream and every later one."""
        with self._lock:
            self._closed_all = True
            subs = list(self._subs)
        for sub in subs:
            sub.close()

    def _unsubscribe(self, sub: Subscription) -> None:
        with self._lock:
            if sub in self._subs:
                self._subs.remove(sub)

    @property
    def subscriber_count(self) -> int:
        return len(self._subs)

    # ---------------------------------------------------------------- internals

    def _remember_loop(self) -> None:
        try:
            self._loop = asyncio.get_running_loop()
        except RuntimeError:
            pass

    def _allowed(self, st: _TopicState, now: float) -> bool:
        while st.sent and st.sent[0] <= now - WINDOW_S:
            st.sent.popleft()
        return len(st.sent) < MAX_EVENTS_PER_SECOND

    def _emit(self, st: _TopicState, topic: str, type: str, data: Any, now: float) -> None:
        st.sent.append(now)
        event = {"topic": topic, "type": type, "data": data}
        for sub in list(self._subs):
            if sub.matches(topic):
                sub.put(event)

    def _flush(self, st: _TopicState, topic: str, now: float) -> None:
        while st.pending and self._allowed(st, now):
            pending_type = next(iter(st.pending))
            self._emit(st, topic, pending_type, st.pending.pop(pending_type), now)

    def _arm_timer(self, topic: str, st: _TopicState, now: float) -> None:
        if st.timer:
            return
        delay = max(0.01, (st.sent[0] + WINDOW_S - now) if st.sent else 0.01)
        schedule = self._schedule or self._loop_schedule
        if schedule(delay, lambda: self._on_timer(topic)) is False:
            return
        st.timer = True

    def _loop_schedule(self, delay: float, callback: Callable[[], None]) -> bool:
        loop = self._loop
        if loop is None or loop.is_closed():
            return False  # flushed by the next publish on this topic
        loop.call_soon_threadsafe(loop.call_later, delay, callback)
        return True

    def _on_timer(self, topic: str) -> None:
        with self._lock:
            st = self._topics.get(topic)
            if st is None:
                return
            st.timer = False
            now = self._clock()
            self._flush(st, topic, now)
            if st.pending:
                self._arm_timer(topic, st, now)

    def flush_due(self) -> None:
        """Release every waiting event the rate limit allows now (timers call this per topic)."""
        with self._lock:
            now = self._clock()
            for topic, st in list(self._topics.items()):
                self._flush(st, topic, now)

    def _purge_idle(self, now: float) -> None:
        for topic, st in list(self._topics.items()):
            if not st.pending and not st.timer and (not st.sent or st.sent[-1] <= now - WINDOW_S):
                del self._topics[topic]


_bus: EventBus | None = None


def get_bus() -> EventBus:
    global _bus
    if _bus is None:
        _bus = EventBus()
    return _bus


def set_bus(bus: EventBus | None) -> None:
    """For tests: replace the process-wide bus."""
    global _bus
    _bus = bus


def publish(topic: str, type: str, data: Any) -> None:
    get_bus().publish(topic, type, data)
