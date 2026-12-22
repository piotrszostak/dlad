"""T08: event bus throttling (fake clock), subscriptions and the SSE endpoint."""

from __future__ import annotations

import asyncio

import pytest

from app.api import events as events_api
from app.events import EventBus, get_bus, set_bus, topic_matches


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class FakeScheduler:
    def __init__(self) -> None:
        self.calls: list[tuple[float, object]] = []

    def __call__(self, delay: float, callback) -> None:
        self.calls.append((delay, callback))

    def fire_all(self) -> None:
        calls, self.calls = self.calls, []
        for _, callback in calls:
            callback()


def _drain(sub) -> list[dict]:
    out = []
    while not sub.queue.empty():
        out.append(sub.queue.get_nowait())
    return out


@pytest.fixture
def bus() -> tuple[EventBus, FakeClock, FakeScheduler]:
    clock, sched = FakeClock(), FakeScheduler()
    return EventBus(clock=clock, schedule=sched), clock, sched


async def test_at_most_four_per_second_latest_wins(bus) -> None:
    b, clock, sched = bus
    sub = b.subscribe(["job:1"])
    for i in range(20):
        b.publish("job:1", "job.progress", {"i": i})
    got = _drain(sub)
    assert [e["data"]["i"] for e in got] == [0, 1, 2, 3]
    assert len(sched.calls) == 1
    assert sched.calls[0][0] == pytest.approx(1.0)

    clock.now += 0.5
    sched.fire_all()  # too early: nothing leaves, timer re-armed
    assert _drain(sub) == []
    assert len(sched.calls) == 1

    clock.now += 0.5
    sched.fire_all()
    got = _drain(sub)
    assert [e["data"]["i"] for e in got] == [19]  # only the latest state
    assert got[0] == {"topic": "job:1", "type": "job.progress", "data": {"i": 19}}


async def test_rate_is_per_topic(bus) -> None:
    b, _, _ = bus
    sub = b.subscribe(["job:*"])
    for i in range(6):
        b.publish("job:1", "job.progress", i)
        b.publish("job:2", "job.progress", i)
    got = _drain(sub)
    assert sum(e["topic"] == "job:1" for e in got) == 4
    assert sum(e["topic"] == "job:2" for e in got) == 4


async def test_latest_wins_per_type(bus) -> None:
    b, clock, sched = bus
    sub = b.subscribe(["preview:p"])
    for i in range(4):
        b.publish("preview:p", "preview.updated", i)
    b.publish("preview:p", "preview.updated", "a")
    b.publish("preview:p", "other.kind", "x")
    b.publish("preview:p", "preview.updated", "b")
    _drain(sub)
    clock.now += 1.0
    sched.fire_all()
    got = _drain(sub)
    assert [(e["type"], e["data"]) for e in got] == [("preview.updated", "b"), ("other.kind", "x")]


async def test_lossless_events_never_dropped_and_ordered(bus) -> None:
    b, _, _ = bus
    sub = b.subscribe(["job:1"])
    for i in range(10):
        b.publish("job:1", "job.progress", i)
    b.publish("job:1", "job.state", "running")
    b.publish("job:1", "job.state", "tagging")
    b.publish("job:1", "track.done", "t1")
    b.publish("job:1", "track.error", "t2")
    b.publish("job:1", "job.state", "done")
    got = _drain(sub)
    assert [e["data"] for e in got] == [
        0,
        1,
        2,
        3,
        9,  # pending progress flushed before the state change
        "running",
        "tagging",
        "t1",
        "t2",
        "done",
    ]


async def test_window_slides(bus) -> None:
    b, clock, _ = bus
    sub = b.subscribe(["queue"])
    for i in range(4):
        b.publish("queue", "queue.changed", i)
        clock.now += 0.3
    # first event left 1.2 s ago -> one slot free
    b.publish("queue", "queue.changed", 4)
    assert [e["data"] for e in _drain(sub)] == [0, 1, 2, 3, 4]


async def test_subscription_filters_and_prefix(bus) -> None:
    b, _, _ = bus
    only_queue = b.subscribe(["queue"])
    jobs = b.subscribe(["job:*", "system"])
    b.publish("queue", "queue.changed", 1)
    b.publish("job:7", "job.state", "queued")
    b.publish("preview:7", "preview.updated", {})
    b.publish("system", "system.brake", {"reason": "x"})
    assert [e["topic"] for e in _drain(only_queue)] == ["queue"]
    assert [e["topic"] for e in _drain(jobs)] == ["job:7", "system"]


async def test_unsubscribe_on_close(bus) -> None:
    b, _, _ = bus
    sub = b.subscribe(["queue"])
    assert b.subscriber_count == 1
    await sub.aclose()
    assert b.subscriber_count == 0
    b.publish("queue", "queue.changed", 1)
    assert _drain(sub) == []


async def test_close_wakes_a_waiting_reader(bus) -> None:
    b, _, _ = bus
    sub = b.subscribe(["queue"])
    reader = asyncio.ensure_future(sub.__anext__())
    await asyncio.sleep(0)
    sub.close()
    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(reader, timeout=1)


async def test_close_all_ends_streams_and_refuses_new_ones(bus) -> None:
    b, _, _ = bus
    sub = b.subscribe(["queue"])
    stream = events_api.sse_stream(sub, _never_disconnected, heartbeat_s=60)
    assert await anext(stream) == "retry: 3000\n\n"
    pending = asyncio.ensure_future(anext(stream))
    await asyncio.sleep(0)
    b.close_all()
    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(pending, timeout=1)
    assert b.subscriber_count == 0
    late = b.subscribe(["queue"])
    with pytest.raises(StopAsyncIteration):
        await asyncio.wait_for(late.__anext__(), timeout=1)
    assert b.subscriber_count == 0


async def _never_disconnected() -> bool:
    return False


def test_topic_matches() -> None:
    assert topic_matches("job:*", "job:abc")
    assert not topic_matches("job:*", "preview:abc")
    assert topic_matches("queue", "queue")
    assert not topic_matches("job:1", "job:12")


async def test_real_loop_timer_releases_pending() -> None:
    b = EventBus()
    sub = b.subscribe(["job:1"])
    for i in range(6):
        b.publish("job:1", "job.progress", i)
    assert [e["data"] for e in _drain(sub)] == [0, 1, 2, 3]
    event = await asyncio.wait_for(sub.__anext__(), timeout=3)
    assert event["data"] == 5


async def test_publish_threadsafe_from_other_thread() -> None:
    b = EventBus()
    sub = b.subscribe(["system"])
    await asyncio.to_thread(b.publish_threadsafe, "system", "system.update_available", "x")
    event = await asyncio.wait_for(sub.__anext__(), timeout=3)
    assert event["data"] == "x"


async def test_sse_stream_format_heartbeat_and_close() -> None:
    b = EventBus()
    sub = b.subscribe(["queue"])
    disconnected = False

    async def is_disconnected() -> bool:
        return disconnected

    stream = events_api.sse_stream(sub, is_disconnected, heartbeat_s=0.05)
    assert await stream.__anext__() == "retry: 3000\n\n"
    assert await stream.__anext__() == ": ping\n\n"
    b.publish("queue", "queue.changed", {"n": 1})
    chunk = await stream.__anext__()
    assert chunk == 'data: {"topic":"queue","type":"queue.changed","data":{"n":1}}\n\n'
    disconnected = True
    with pytest.raises(StopAsyncIteration):
        await stream.__anext__()
    assert b.subscriber_count == 0


def test_events_endpoint_validates_topics(database) -> None:
    from tests.api_client import api_client

    with api_client() as client:
        assert client.get("/api/events").status_code == 422
        r = client.get("/api/events", params={"topics": "evil topic"})
        assert r.status_code == 400
        assert r.json()["detail"]["code"] == "bad_topics"


def test_parse_topics() -> None:
    assert events_api.parse_topics("queue, job:*,preview:abc-1") == [
        "queue",
        "job:*",
        "preview:abc-1",
    ]


async def test_events_endpoint_streams(database, monkeypatch) -> None:
    """The route answers text/event-stream and forwards bus events."""
    from starlette.requests import Request

    b = EventBus()
    set_bus(b)
    try:
        received = asyncio.Event()

        async def receive() -> dict:
            await received.wait()
            return {"type": "http.disconnect"}

        scope = {
            "type": "http",
            "method": "GET",
            "path": "/api/events",
            "headers": [],
            "query_string": b"topics=queue",
        }
        response = await events_api.get_events(Request(scope, receive), topics="queue")
        assert response.media_type == "text/event-stream"
        body = response.body_iterator
        assert await body.__anext__() == "retry: 3000\n\n"
        get_bus().publish("queue", "queue.changed", 1)
        assert '"data":1' in await body.__anext__()
        await body.aclose()
        assert b.subscriber_count == 0
    finally:
        set_bus(None)
