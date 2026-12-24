"""Phase 3 through the API: run cost totals, budget_exceeded runs, trace and usage endpoints."""

import uuid
from typing import Any

import pytest
from sqlalchemy import func, select

from app.db.models import UsageRecord
from app.db.session import get_sessionmaker
from tests.test_events import parse_sse

HERO = "Prepare me for a pitch to Acme Corp"


async def run_task(client: Any, app: Any, prompt: str = HERO, **body: Any) -> dict[str, Any]:
    resp = await client.post("/api/tasks", json={"prompt": prompt, **body})
    assert resp.status_code == 202, resp.text
    await app.state.task_runner.wait_idle()
    return (await client.get(f"/api/tasks/{resp.json()['id']}")).json()


async def test_run_records_cost_tokens_and_trace(make_client: Any) -> None:
    async with make_client() as (client, app):
        task = await run_task(client, app)
        run = task["run"]
        trace = (await client.get(f"/api/runs/{run['id']}/trace")).json()

    assert run["status"] == "succeeded"
    assert run["budget_usd"] == 0.5  # default from settings
    assert run["cost_usd"] > 0 and run["prompt_tokens"] > 0 and run["completion_tokens"] > 0

    # Trace totals agree with the run row, and per-span costs add up to the run total.
    assert trace["cost_usd"] == run["cost_usd"]
    assert trace["span_cost_usd"] == pytest.approx(run["cost_usd"], abs=1e-8)
    spans = {s["span_id"]: s for s in trace["spans"]}
    (root,) = [s for s in trace["spans"] if s["parent_id"] is None]
    assert root["kind"] == "run"
    assert all(s["parent_id"] in spans for s in trace["spans"] if s is not root)
    llm_spans = [s for s in trace["spans"] if s["kind"] == "llm"]
    assert llm_spans and all(s["cost_usd"] > 0 for s in llm_spans)
    # Each agent ran on the model the router chose for its role (config/llm.toml).
    by_agent = {(s["agent"], s["model"]) for s in llm_spans}
    assert ("writer", "fake-writer") in by_agent and ("critic", "fake-fast") in by_agent
    assert ("memory", "fake-fast") in by_agent
    assert any(s["kind"] == "tool" for s in trace["spans"])
    offsets = [s["start_offset_ms"] for s in trace["spans"]]
    assert offsets == sorted(offsets)

    # One usage row per LLM call, matching the spans.
    async with get_sessionmaker()() as db:
        rows = (
            await db.scalars(select(UsageRecord).where(UsageRecord.run_id == uuid.UUID(run["id"])))
        ).all()
    assert sorted(r.span_id for r in rows) == sorted(s["span_id"] for s in llm_spans)
    assert float(sum(r.cost_usd for r in rows)) == pytest.approx(run["cost_usd"], abs=1e-8)


async def test_usage_events_stream_running_cost(make_client: Any) -> None:
    async with make_client() as (client, app):
        task = await run_task(client, app)
        events = parse_sse((await client.get(f"/api/runs/{task['run']['id']}/events")).text)
    usage = [e["data"] for e in events if e["event"] == "usage"]
    totals = [u["total_cost_usd"] for u in usage]
    assert totals == sorted(totals) and totals[-1] == pytest.approx(task["run"]["cost_usd"])
    assert all(u["budget_usd"] == 0.5 for u in usage)
    end = events[-1]["data"]
    assert end["status"] == "succeeded" and end["cost_usd"] == pytest.approx(totals[-1])


async def test_tiny_budget_ends_with_budget_exceeded(make_client: Any) -> None:
    async with make_client() as (client, app):
        task = await run_task(client, app, budget_usd=0.00001)
        run = task["run"]
        events = parse_sse((await client.get(f"/api/runs/{run['id']}/events")).text)
        trace = (await client.get(f"/api/runs/{run['id']}/trace")).json()

    assert run["status"] == "budget_exceeded"
    assert run["budget_usd"] == 0.00001
    assert run["cost_usd"] > run["budget_usd"]
    assert "Budget of $0.0000 exceeded" in run["error"]
    assert run["finished_at"]
    assert [e["data"]["status"] for e in events if e["event"] == "end"] == ["budget_exceeded"]
    assert len([e for e in events if e["event"] == "usage"]) == 1  # stopped after the 1st call
    assert len([s for s in trace["spans"] if s["kind"] == "llm"]) == 1
    # Listed as finished, not active.
    async with make_client() as (client, _):
        listed = (await client.get("/api/tasks", params={"limit": 1})).json()[0]
    assert listed["status"] == "budget_exceeded" and listed["cost_usd"] == run["cost_usd"]


async def test_budget_stop_keeps_partial_output(make_client: Any) -> None:
    """Budget that covers planning + research but not the writer: research report survives."""
    async with make_client() as (client, app):
        probe = await run_task(client, app)
        trace = (await client.get(f"/api/runs/{probe['run']['id']}/trace")).json()
        spans = {s["span_id"]: s for s in trace["spans"]}
        llm = [s for s in trace["spans"] if s["kind"] == "llm"]
        before_writer = sum(
            s["cost_usd"] for s in llm if s["agent"] in {"supervisor", "researcher"}
        )
        writer = next(s for s in llm if s["agent"] == "writer")
        assert spans[writer["parent_id"]]["name"] == "writer"

        task = await run_task(client, app, budget_usd=before_writer + writer["cost_usd"] / 2)
    run = task["run"]
    assert run["status"] == "budget_exceeded"
    assert run["result_markdown"].startswith("# Acme Corp")  # research report kept
    plan = {s["worker"]: s["status"] for s in run["result_data"]["plan"]}
    assert plan["researcher"] == "done" and plan["writer"] == "skipped"


@pytest.mark.parametrize("budget", [0, -1, 101])
async def test_budget_validation(make_client: Any, budget: float) -> None:
    async with make_client() as (client, _):
        resp = await client.post("/api/tasks", json={"prompt": HERO, "budget_usd": budget})
    assert resp.status_code == 422


async def test_trace_of_unknown_run_is_404(make_client: Any) -> None:
    async with make_client() as (client, _):
        assert (await client.get(f"/api/runs/{uuid.uuid4()}/trace")).status_code == 404


async def test_usage_summary(make_client: Any) -> None:
    async with make_client() as (client, app):
        await run_task(client, app)
        summary = (await client.get("/api/usage/summary", params={"days": 7})).json()

    async with get_sessionmaker()() as db:
        db_total, db_calls = (
            await db.execute(select(func.sum(UsageRecord.cost_usd), func.count(UsageRecord.id)))
        ).one()
    assert summary["total_cost_usd"] == pytest.approx(float(db_total), abs=1e-8)
    assert summary["calls"] == db_calls and summary["runs"] >= 1
    for group in ("by_day", "by_agent", "by_model"):
        assert sum(b["cost_usd"] for b in summary[group]) == pytest.approx(
            summary["total_cost_usd"], abs=1e-6
        )
        assert sum(b["calls"] for b in summary[group]) == summary["calls"]
    agents = {b["key"] for b in summary["by_agent"]}
    assert {"supervisor", "researcher", "writer", "critic"} <= agents
    assert {b["key"] for b in summary["by_model"]} >= {"fake-fast", "fake-writer"}
    costs = [r["cost_usd"] for r in summary["top_runs"]]
    assert costs == sorted(costs, reverse=True)
    assert summary["unpriced_calls"] == 0
