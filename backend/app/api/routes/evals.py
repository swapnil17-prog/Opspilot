"""Evals: the suite, stored eval runs, and launching a new one."""

import uuid

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import func, select

from app.api.deps import CurrentUser, DbSession, Runner
from app.core.config import get_settings
from app.db.models import EvalResult, EvalResultStatus, EvalRun, EvalStatus, Run
from app.db.session import get_sessionmaker
from app.evals.harness import EvalHarness
from app.evals.suite import SuiteError, load_suite
from app.llm.router import LLMConfigError, ModelRouter
from app.schemas.evals import (
    EvalResultOut,
    EvalRunCreate,
    EvalRunDetail,
    EvalRunSummary,
    FixtureOut,
    SuiteOut,
)

router = APIRouter(prefix="/evals", tags=["evals"])


@router.get("/suite", response_model=SuiteOut)
async def suite() -> SuiteOut:
    settings = get_settings()
    loaded = load_suite(settings)
    try:
        judge: str | None = ModelRouter(settings).resolve_agent("judge").spec
    except LLMConfigError:
        judge = None
    return SuiteOut(
        version=loaded.version,
        fixtures=[FixtureOut.model_validate(f, from_attributes=True) for f in loaded.fixtures],
        rubric=loaded.rubric.model_dump(),
        judge=judge,
        max_cost_usd=float(sum(f.budget_usd or settings.eval_budget_usd for f in loaded.fixtures)),
    )


async def _detail(db: DbSession, user: CurrentUser, eval_run_id: uuid.UUID) -> EvalRunDetail:
    run = await db.scalar(
        select(EvalRun).where(EvalRun.id == eval_run_id, EvalRun.user_id == user.id)
    )
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Eval run not found")
    rows = (
        await db.execute(
            select(EvalResult, Run.task_id)
            .outerjoin(Run, Run.id == EvalResult.run_id)
            .where(EvalResult.eval_run_id == run.id)
            .order_by(EvalResult.position)
        )
    ).all()
    results = [
        EvalResultOut.model_validate(r).model_copy(update={"task_id": task_id})
        for r, task_id in rows
    ]
    summary = EvalRunSummary.model_validate(run).model_dump()
    summary["completed"] = sum(r.status in _GRADED for r in results)
    return EvalRunDetail(**summary, results=results)


_GRADED = (EvalResultStatus.done, EvalResultStatus.error)


@router.get("/runs", response_model=list[EvalRunSummary])
async def list_runs(
    db: DbSession, user: CurrentUser, limit: int = Query(50, ge=1, le=200)
) -> list[EvalRunSummary]:
    graded = (
        select(func.count(EvalResult.id))
        .where(EvalResult.eval_run_id == EvalRun.id, EvalResult.status.in_(_GRADED))
        .scalar_subquery()
    )
    rows = await db.execute(
        select(EvalRun, graded)
        .where(EvalRun.user_id == user.id)
        .order_by(EvalRun.created_at.desc())
        .limit(limit)
    )
    return [
        EvalRunSummary.model_validate(run).model_copy(update={"completed": n}) for run, n in rows
    ]


@router.post("/runs", response_model=EvalRunDetail, status_code=status.HTTP_202_ACCEPTED)
async def start_run(
    body: EvalRunCreate, db: DbSession, user: CurrentUser, runner: Runner
) -> EvalRunDetail:
    """Run the suite (or part of it) in the background. One at a time: it can cost real money."""
    settings = get_settings()
    busy = await db.scalar(
        select(EvalRun.id).where(
            EvalRun.user_id == user.id,
            EvalRun.status == EvalStatus.running,
            EvalRun.source == "api",
        )
    )
    if busy is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "An eval run is already in progress")
    harness = EvalHarness(get_sessionmaker(), runner, settings)
    try:
        fixtures = load_suite(settings).select(body.fixture_ids, body.categories)
        if not fixtures:
            raise SuiteError("No fixtures match that selection")
        eval_run_id = await harness.create(
            user.id,
            fixtures,
            source="api",
            label=body.label,
            model_overrides=body.model_overrides,
        )
    except SuiteError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    except LLMConfigError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    runner.spawn(harness.execute(eval_run_id), f"eval-{eval_run_id}")
    return await _detail(db, user, eval_run_id)


@router.get("/runs/{eval_run_id}", response_model=EvalRunDetail)
async def get_run(eval_run_id: uuid.UUID, db: DbSession, user: CurrentUser) -> EvalRunDetail:
    return await _detail(db, user, eval_run_id)
