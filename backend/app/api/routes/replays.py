"""Replay a run from one of its checkpoints with other models, and compare two runs."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.api.deps import DbSession, Runner
from app.api.routes.runs import owned_run
from app.db.models import TERMINAL_RUN_STATUSES, Run, RunStatus, Task, UsageRecord
from app.llm.router import LLMConfigError
from app.schemas.tasks import ModelOverrides, RunBrief

router = APIRouter(prefix="/runs", tags=["replay"])

REPLAYABLE = TERMINAL_RUN_STATUSES | {RunStatus.awaiting_approval}


class CheckpointOut(BaseModel):
    checkpoint_id: str | None  # None: from the very beginning (plans again)
    label: str
    next_worker: str
    title: str
    created_at: str | None


class ReplayCreate(BaseModel):
    checkpoint_id: str | None = Field(
        default=None, description="From GET /runs/{id}/checkpoints; null replays from the start"
    )
    model_overrides: ModelOverrides | None = Field(
        default=None,
        description="Models by role, e.g. {writer: provider:model}. Null: the same choices as the "
        "original run. Otherwise this replaces them; {} means the config's models",
    )
    budget_usd: Decimal | None = Field(default=None, gt=0, le=100)


class AgentUsage(BaseModel):
    agent: str
    models: list[str]
    calls: int
    tokens: int
    cost_usd: float
    llm_ms: int


class RunSide(BaseModel):
    run: RunBrief
    models: dict[str, Any]  # router decisions: agent → {provider, model, ...}
    # LLM work in the compared part of the run only (see ComparisonOut.since).
    calls: int
    tokens: int
    cost_usd: float
    llm_ms: int
    by_agent: list[AgentUsage]
    total_cost_usd: float  # the whole run
    critiques: list[dict[str, Any]]
    draft_version: int | None
    email: dict[str, Any] | None
    result_markdown: str | None


class ComparisonOut(BaseModel):
    prompt: str
    company: str | None
    # When one run is a replay of the other from a checkpoint, both sides only count work after
    # that point, so cost and time are like for like. None: whole runs are compared.
    since: str | None
    comparable: bool  # False: the runs started from different points; totals aren't like for like
    a: RunSide
    b: RunSide


OwnedRun = Annotated[uuid.UUID, Depends(owned_run)]


async def _run_and_task(db: DbSession, run_id: uuid.UUID) -> tuple[Run, Task]:
    row = (
        await db.execute(
            select(Run, Task).join(Task, Task.id == Run.task_id).where(Run.id == run_id)
        )
    ).one()
    return row[0], row[1]


@router.get("/{run_id}/checkpoints", response_model=list[CheckpointOut])
async def list_checkpoints(run_id: OwnedRun, db: DbSession, runner: Runner) -> list[CheckpointOut]:
    """Where a replay of this run can start, in order."""
    run, task = await _run_and_task(db, run_id)
    try:
        found = await runner.checkpoints(run, task)
    except LLMConfigError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    start = CheckpointOut(
        checkpoint_id=None,
        label="From the start",
        next_worker="planner",
        title="Plan the task again",
        created_at=None,
    )
    return [start, *(CheckpointOut.model_validate(c, from_attributes=True) for c in found)]


@router.post("/{run_id}/replay", response_model=RunBrief, status_code=status.HTTP_202_ACCEPTED)
async def replay(run_id: OwnedRun, body: ReplayCreate, db: DbSession, runner: Runner) -> Run:
    """Start a new run of the same task from a checkpoint of this one. The original is untouched;
    a replayed email step asks for its own approval."""
    parent, task = await _run_and_task(db, run_id)
    if parent.status not in REPLAYABLE:
        raise HTTPException(status.HTTP_409_CONFLICT, "Wait for the run to finish first")
    if body.checkpoint_id is None:
        replay_from: dict[str, Any] = {
            "checkpoint_id": None,
            "label": "From the start",
            "next_worker": "planner",
            "created_at": None,
        }
    else:
        try:
            points = {c.checkpoint_id: c for c in await runner.checkpoints(parent, task)}
        except LLMConfigError as exc:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
        point = points.get(body.checkpoint_id)
        if point is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "That checkpoint can't be replayed"
            )
        replay_from = {
            "checkpoint_id": point.checkpoint_id,
            "label": point.label,
            "next_worker": point.next_worker,
            "created_at": point.created_at,
        }
    inherited = (
        parent.model_overrides if parent.model_overrides is not None else task.model_overrides
    )
    run = Run(
        task_id=task.id,
        agent="supervisor",
        budget_usd=body.budget_usd or parent.budget_usd,
        parent_run_id=parent.id,
        replay_from=replay_from,
        model_overrides=body.model_overrides if body.model_overrides is not None else inherited,
    )
    db.add(run)
    await db.commit()
    runner.submit(run.id)
    return run


async def _side(db: DbSession, run: Run, since: datetime | None) -> RunSide:
    # The judge's calls are recorded against eval runs but aren't part of the run itself.
    query = (
        select(
            UsageRecord.agent,
            UsageRecord.model,
            func.count(UsageRecord.id),
            func.sum(UsageRecord.prompt_tokens + UsageRecord.completion_tokens),
            func.sum(UsageRecord.cost_usd),
            func.sum(UsageRecord.latency_ms),
        )
        .where(UsageRecord.run_id == run.id, UsageRecord.agent != "judge")
        .group_by(UsageRecord.agent, UsageRecord.model)
        .order_by(UsageRecord.agent, UsageRecord.model)
    )
    if since is not None:
        query = query.where(UsageRecord.created_at >= since)
    agents: dict[str, AgentUsage] = {}
    for agent, model, calls, tokens, cost, ms in await db.execute(query):
        usage = agents.setdefault(
            agent, AgentUsage(agent=agent, models=[], calls=0, tokens=0, cost_usd=0, llm_ms=0)
        )
        usage.models.append(model)
        usage.calls += calls
        usage.tokens += tokens
        usage.cost_usd = round(usage.cost_usd + float(cost), 8)
        usage.llm_ms += ms
    data = run.result_data or {}
    rows = list(agents.values())
    return RunSide(
        run=RunBrief.model_validate(run),
        models=data.get("models") or {},
        calls=sum(r.calls for r in rows),
        tokens=sum(r.tokens for r in rows),
        cost_usd=round(sum(r.cost_usd for r in rows), 8),
        llm_ms=sum(r.llm_ms for r in rows),
        by_agent=rows,
        total_cost_usd=float(run.cost_usd),
        critiques=data.get("critiques") or [],
        draft_version=data.get("draft_version"),
        email=data.get("email"),
        result_markdown=run.result_markdown,
    )


def _origin(run: Run) -> tuple[uuid.UUID | None, str | None]:
    """Where a run began: (parent, checkpoint). Runs from the start have no checkpoint."""
    checkpoint = (run.replay_from or {}).get("checkpoint_id")
    return (run.parent_run_id, checkpoint) if checkpoint else (None, None)


@router.get("/{run_id}/compare", response_model=ComparisonOut)
async def compare(
    run_id: OwnedRun,
    db: DbSession,
    other: Annotated[uuid.UUID, Query(alias="with", description="The run to compare with")],
) -> ComparisonOut:
    """Two runs of the same task, side by side."""
    await owned_run(other)
    a, task = await _run_and_task(db, run_id)
    b, other_task = await _run_and_task(db, other)
    if task.id != other_task.id:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Only runs of the same task can be compared"
        )
    since: str | None = None
    a_since: datetime | None = None
    b_since: datetime | None = None
    comparable = _origin(a) == _origin(b)
    for child, parent in ((b, a), (a, b)):
        point = child.replay_from or {}
        if child.parent_run_id == parent.id and point.get("checkpoint_id"):
            cut = datetime.fromisoformat(point["created_at"])
            a_since, b_since = (cut, None) if parent is a else (None, cut)
            since, comparable = point["label"], True
    return ComparisonOut(
        prompt=task.prompt,
        company=task.company,
        since=since,
        comparable=comparable,
        a=await _side(db, a, a_since),
        b=await _side(db, b, b_since),
    )
