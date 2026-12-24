"""Event bus and the SSE endpoint: replay, Last-Event-ID resume, live follow, 404."""

import asyncio
import json
import uuid
from typing import Any

from app.db.models import Run, RunStatus, Task
from app.db.session import get_sessionmaker
from app.services.events import EventBus


def parse_sse(body: str) -> list[dict[str, Any]]:
    events = []
    for block in body.strip().split("\n\n"):
        fields: dict[str, str] = {}
        for line in block.splitlines():
            if line.startswith(":"):
                continue  # keepalive comment
            key, _, value = line.partition(":")
            fields[key] = value.removeprefix(" ")
        if "event" in fields:
            events.append(
                {
                    "id": int(fields["id"]),
                    "event": fields["event"],
                    "data": json.loads(fields["data"]),
                }
            )
    return events


async def finished_run(client: Any, app: Any) -> str:
    resp = await client.post("/api/tasks", json={"prompt": "Prepare me for a pitch to Acme Corp"})
    await app.state.task_runner.wait_idle()
    return resp.json()["run"]["id"]


async def test_sse_replays_full_history(make_client: Any) -> None:
    async with make_client() as (client, app):
        run_id = await finished_run(client, app)
        resp = await client.get(f"/api/runs/{run_id}/events")

    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(resp.text)
    types = [e["event"] for e in events]
    assert [e["id"] for e in events] == list(range(1, len(events) + 1))
    assert types[0] == "run_status" and types[-1] == "end"
    assert events[-1]["data"]["status"] == "succeeded"
    assert {"plan", "route", "node", "activity", "research", "draft", "critique", "result"} <= set(
        types
    )
    # Plan events show the checklist progressing; the last one has every step done.
    plans = [e["data"]["plan"] for e in events if e["event"] == "plan"]
    assert [s["status"] for s in plans[0]] == ["pending"] * 3
    assert all(s["status"] == "done" for s in plans[-1])
    # The researcher subgraph's internal steps are surfaced as activity.
    assert any(
        e["data"]["agent"] == "researcher" and "unique results" in e["data"]["message"]
        for e in events
        if e["event"] == "activity"
    )
    # Two drafts and two critiques (demo critic asks for one revision).
    assert [e["data"]["version"] for e in events if e["event"] == "draft"] == [1, 2]
    assert [e["data"]["decision"] for e in events if e["event"] == "critique"] == [
        "revise",
        "accept",
    ]


async def test_sse_resumes_after_last_event_id(make_client: Any) -> None:
    async with make_client() as (client, app):
        run_id = await finished_run(client, app)
        full = parse_sse((await client.get(f"/api/runs/{run_id}/events")).text)
        resumed = parse_sse(
            (await client.get(f"/api/runs/{run_id}/events", headers={"Last-Event-ID": "5"})).text
        )
        by_query = parse_sse((await client.get(f"/api/runs/{run_id}/events?after=5")).text)
    assert resumed == full[5:] == by_query


async def test_sse_unknown_run_is_404(make_client: Any) -> None:
    async with make_client() as (client, _):
        resp = await client.get(f"/api/runs/{uuid.uuid4()}/events")
    assert resp.status_code == 404


async def _make_run(status: RunStatus) -> uuid.UUID:
    async with get_sessionmaker()() as db:
        from app.api.deps import ensure_demo_user

        user = await ensure_demo_user(db)
        task = Task(user_id=user.id, prompt="x")
        run = Run(task=task, status=status)
        db.add_all([task, run])
        await db.commit()
        return run.id


async def test_bus_follows_live_events() -> None:
    bus = EventBus(get_sessionmaker())
    run_id = await _make_run(RunStatus.running)
    received: list[str] = []

    async def listen() -> None:
        async for event in bus.stream(run_id):
            received.append(event.type)

    listener = asyncio.create_task(listen())
    await asyncio.sleep(0.05)  # listener is now waiting for the first event
    for t in ("run_status", "plan", "end"):
        await bus.publish(run_id, t, {})
    await asyncio.wait_for(listener, timeout=1)  # woken by notifications, not the 2s poll
    assert received == ["run_status", "plan", "end"]


async def test_bus_ends_stream_for_finished_run_without_events() -> None:
    """Runs from before Phase 2, or killed by a restart, have no `end` event."""
    bus = EventBus(get_sessionmaker())
    run_id = await _make_run(RunStatus.failed)
    events = [e async for e in bus.stream(run_id)]
    assert [e.type for e in events] == ["end"]
    assert events[0].data["replayed"] is True
