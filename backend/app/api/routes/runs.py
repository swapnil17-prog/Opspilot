import uuid
from collections.abc import AsyncIterable
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel
from sqlalchemy import select

from app.api.deps import DbSession, Runner, ensure_demo_user
from app.db.models import Run, RunStatus, Task
from app.db.session import get_sessionmaker

router = APIRouter(prefix="/runs", tags=["runs"])


async def owned_run(run_id: uuid.UUID) -> uuid.UUID:
    # Own short-lived session: a request-scoped one would hold a pooled connection for the
    # whole lifetime of the stream.
    async with get_sessionmaker()() as db:
        user = await ensure_demo_user(db)
        found = await db.scalar(
            select(Run.id).join(Task).where(Run.id == run_id, Task.user_id == user.id)
        )
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Run not found")
    return run_id


@router.get("/{run_id}/events", response_class=EventSourceResponse)
async def run_events(
    run_id: Annotated[uuid.UUID, Depends(owned_run)],
    runner: Runner,
    last_event_id: Annotated[str | None, Header()] = None,
    after: Annotated[int | None, Query(ge=0, description="Replay events after this seq")] = None,
) -> AsyncIterable[ServerSentEvent]:
    """Server-Sent Events for a run: replays history (after ``Last-Event-ID``), then follows live.

    Event types: run_status, plan, route, node, activity, research, doc_findings, draft,
    critique, result, error, end.
    """
    start = (
        after
        if after is not None
        else (int(last_event_id) if (last_event_id or "").isdigit() else 0)
    )
    async for event in runner.bus.stream(run_id, start):
        yield ServerSentEvent(event=event.type, id=str(event.seq), data=event.data)


class SpanOut(BaseModel):
    span_id: str
    parent_id: str | None
    kind: str
    name: str
    agent: str
    status: str
    error: str | None = None
    start_time: datetime
    end_time: datetime | None = None
    start_offset_ms: float
    latency_ms: float | None = None
    input: Any = None
    output: Any = None
    model: str | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    priced: bool | None = None
    # Models that handled this span: its own for an LLM call, else every model in its subtree
    # (in order of first use), so each step in the waterfall shows which model did the work.
    models: list[str] = []
    metadata: dict[str, Any] = {}


class TraceOut(BaseModel):
    run_id: uuid.UUID
    task_id: uuid.UUID
    error: str | None
    status: RunStatus
    budget_usd: float
    cost_usd: float  # authoritative run total (Postgres)
    span_cost_usd: float  # sum over LLM spans (Mongo); equals cost_usd once the run is done
    prompt_tokens: int
    completion_tokens: int
    started_at: datetime | None
    finished_at: datetime | None
    # Router decisions: agent → {role, provider, model, fallback, overridden, skipped}
    models: dict[str, Any] = {}
    spans: list[SpanOut]


def _subtree_models(spans: list[SpanOut]) -> None:
    """Fill ``models`` on every span from the LLM spans below it (spans are start-ordered)."""
    by_id = {s.span_id: s for s in spans}
    for span in spans:
        if span.kind != "llm" or not span.model:
            continue
        node: SpanOut | None = span
        while node is not None:
            if span.model not in node.models:
                node.models.append(span.model)
            node = by_id.get(node.parent_id) if node.parent_id else None


@router.get("/{run_id}/trace", response_model=TraceOut)
async def run_trace(
    run_id: Annotated[uuid.UUID, Depends(owned_run)], db: DbSession, runner: Runner
) -> TraceOut:
    """All spans of a run (flat, ordered by start; ``parent_id`` builds the tree) plus totals."""
    run = await db.get(Run, run_id)
    assert run is not None
    spans = [SpanOut.model_validate(s) for s in await runner.spans.list(str(run_id))]
    _subtree_models(spans)
    return TraceOut(
        run_id=run.id,
        task_id=run.task_id,
        error=run.error,
        status=run.status,
        budget_usd=float(run.budget_usd),
        cost_usd=float(run.cost_usd),
        span_cost_usd=round(sum(s.cost_usd for s in spans if s.kind == "llm"), 8),
        prompt_tokens=run.prompt_tokens,
        completion_tokens=run.completion_tokens,
        started_at=run.started_at,
        finished_at=run.finished_at,
        models=(run.result_data or {}).get("models") or {},
        spans=spans,
    )
