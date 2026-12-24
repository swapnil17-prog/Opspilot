"""Usage dashboard data: spend over time, by agent, by model, and the most expensive runs."""

from datetime import timedelta
from decimal import Decimal

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import func, select

from app.api.deps import CurrentUser, DbSession
from app.db.base import utcnow
from app.db.models import Run, Task, UsageRecord

router = APIRouter(prefix="/usage", tags=["usage"])


class Bucket(BaseModel):
    key: str
    cost_usd: float
    prompt_tokens: int
    completion_tokens: int
    calls: int


class RunCost(BaseModel):
    run_id: str
    task_id: str
    company: str | None
    prompt: str
    status: str
    cost_usd: float
    budget_usd: float
    created_at: str


class UsageSummary(BaseModel):
    days: int
    total_cost_usd: float
    prompt_tokens: int
    completion_tokens: int
    calls: int
    runs: int
    unpriced_calls: int
    by_day: list[Bucket]
    by_agent: list[Bucket]
    by_model: list[Bucket]
    top_runs: list[RunCost]


def _f(value: Decimal | float | None) -> float:
    return round(float(value or 0), 8)


@router.get("/summary", response_model=UsageSummary)
async def usage_summary(
    db: DbSession, user: CurrentUser, days: int = Query(30, ge=1, le=365)
) -> UsageSummary:
    since = utcnow() - timedelta(days=days)
    scope = (UsageRecord.user_id == user.id, UsageRecord.created_at >= since)
    measures = (
        func.sum(UsageRecord.cost_usd),
        func.sum(UsageRecord.prompt_tokens),
        func.sum(UsageRecord.completion_tokens),
        func.count(UsageRecord.id),
    )

    async def grouped(column: object) -> list[Bucket]:
        rows = await db.execute(
            select(column, *measures).where(*scope).group_by(column).order_by(column)
        )
        return [
            Bucket(
                key=str(k), cost_usd=_f(c), prompt_tokens=p or 0, completion_tokens=o or 0, calls=n
            )
            for k, c, p, o, n in rows
        ]

    cost, prompt, completion, calls = (await db.execute(select(*measures).where(*scope))).one()
    runs = await db.scalar(select(func.count(func.distinct(UsageRecord.run_id))).where(*scope))
    unpriced = await db.scalar(
        select(func.count(UsageRecord.id)).where(*scope, UsageRecord.priced.is_(False))
    )
    by_agent = sorted(await grouped(UsageRecord.agent), key=lambda b: -b.cost_usd)
    by_model = sorted(await grouped(UsageRecord.model), key=lambda b: -b.cost_usd)

    top = await db.execute(
        select(Run, Task)
        .join(Task)
        .where(Task.user_id == user.id, Run.created_at >= since, Run.cost_usd > 0)
        .order_by(Run.cost_usd.desc())
        .limit(10)
    )
    return UsageSummary(
        days=days,
        total_cost_usd=_f(cost),
        prompt_tokens=prompt or 0,
        completion_tokens=completion or 0,
        calls=calls or 0,
        runs=runs or 0,
        unpriced_calls=unpriced or 0,
        # func.date works on Postgres and SQLite (UTC days).
        by_day=await grouped(func.date(UsageRecord.created_at)),
        by_agent=by_agent,
        by_model=by_model,
        top_runs=[
            RunCost(
                run_id=str(r.id),
                task_id=str(t.id),
                company=t.company,
                prompt=t.prompt,
                status=r.status.value,
                cost_usd=_f(r.cost_usd),
                budget_usd=_f(r.budget_usd),
                created_at=r.created_at.isoformat(),
            )
            for r, t in top
        ],
    )
