"""Run the eval suite: each fixture is a real run through the real graph, then checks + judge.

Results are written as they arrive, so the Evals page shows progress and a crash loses nothing
already graded.
"""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from decimal import Decimal

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.db.base import utcnow
from app.db.models import (
    Approval,
    ApprovalStatus,
    Document,
    EvalResult,
    EvalResultStatus,
    EvalRun,
    EvalStatus,
    Run,
    RunStatus,
    Task,
    UsageRecord,
    User,
)
from app.evals.checks import run_checks
from app.evals.judge import judge_output, output_to_grade
from app.evals.report import summarize
from app.evals.schemas import Fixture
from app.evals.suite import Suite, load_suite
from app.llm.embeddings import get_embeddings
from app.llm.router import ModelRouter
from app.observability.costs import price_table
from app.observability.tracing import RunTracer, UsageEvent
from app.services.decisions import decide
from app.services.documents import ingest_document
from app.services.task_runner import TaskRunner

log = logging.getLogger(__name__)

EVAL_USER_EMAIL = "evals@opspilot.local"  # owns fixture documents, so they stay out of the UI
MAX_PAUSES = 3
OnResult = Callable[[EvalResult], Awaitable[None]]


class EvalHarness:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        runner: TaskRunner,
        settings: Settings,
        on_result: OnResult | None = None,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._runner = runner
        self._settings = settings
        self._prices = price_table(settings)
        self._on_result = on_result

    async def create(
        self,
        user_id: uuid.UUID,
        fixtures: list[Fixture],
        *,
        source: str,
        label: str | None = None,
        model_overrides: dict[str, str] | None = None,
        concurrency: int | None = None,
    ) -> uuid.UUID:
        """Record a new eval run with one pending result per fixture. Raises LLMConfigError if a
        model is missing, before anything is stored."""
        suite: Suite = load_suite(self._settings)
        models = ModelRouter(self._settings, overrides=model_overrides).routing_table()
        # The judge ignores overrides: comparing two models only works with the same grader.
        judge = ModelRouter(self._settings).resolve_agent("judge")
        agents = {a: f"{m['provider']}:{m['model']}" for a, m in models.items() if a != "judge"}
        run = EvalRun(
            user_id=user_id,
            label=label or f"{utcnow():%Y-%m-%d %H:%M} · writer {agents.get('writer', '?')}",
            source=source,
            model_overrides=model_overrides or None,
            total=len(fixtures),
            passed=0,
            errors=0,
            config={
                "models": agents,
                "judge": judge.spec,
                "suite_version": suite.version,
                "suite_size": len(suite.fixtures),
                "pass_score": suite.rubric.pass_score,
                "concurrency": concurrency or self._settings.eval_concurrency,
            },
            results=[
                EvalResult(
                    position=i, fixture_id=f.id, category=f.category, title=f.title, checks=[]
                )
                for i, f in enumerate(fixtures)
            ],
        )
        async with self._sessionmaker() as db:
            db.add(run)
            await db.commit()
            return run.id

    async def execute(self, eval_run_id: uuid.UUID) -> None:
        async with self._sessionmaker() as db:
            run = await db.get(EvalRun, eval_run_id)
            assert run is not None
            overrides, user_id = dict(run.model_overrides or {}), run.user_id
            limit = asyncio.Semaphore(run.config["concurrency"])
            await self._documents_owner(db)  # create it once, before fixtures run in parallel
            result_ids = list(
                await db.scalars(
                    select(EvalResult.id)
                    .where(EvalResult.eval_run_id == eval_run_id)
                    .order_by(EvalResult.position)
                )
            )

        async def one(result_id: uuid.UUID) -> None:
            async with limit:
                await self._run_fixture(result_id, user_id, overrides)

        try:
            async with asyncio.TaskGroup() as group:
                for result_id in result_ids:
                    group.create_task(one(result_id))
            await self._finish(eval_run_id, EvalStatus.completed)
        except asyncio.CancelledError:
            await self._finish(eval_run_id, EvalStatus.failed, "Interrupted before it finished")
            raise
        except Exception as exc:
            log.exception("Eval run %s failed", eval_run_id)
            await self._finish(eval_run_id, EvalStatus.failed, f"{type(exc).__name__}: {exc}")

    async def _finish(
        self, eval_run_id: uuid.UUID, status: EvalStatus, error: str | None = None
    ) -> None:
        async with self._sessionmaker() as db:
            run = await db.get(EvalRun, eval_run_id)
            assert run is not None
            results = list(
                await db.scalars(select(EvalResult).where(EvalResult.eval_run_id == eval_run_id))
            )
            run.status, run.error, run.finished_at = status, error, utcnow()
            if status == EvalStatus.completed:  # partial suites get no headline numbers
                for name, value in summarize(results).items():
                    setattr(run, name, value)
            await db.commit()

    async def _run_fixture(
        self, result_id: uuid.UUID, user_id: uuid.UUID, overrides: dict[str, str]
    ) -> None:
        async with self._sessionmaker() as db:
            result = await db.get(EvalResult, result_id)
            assert result is not None
            fixture = load_suite(self._settings).get(result.fixture_id)
            result.status = EvalResultStatus.running
            await db.commit()
            try:
                run_id = await self._start(db, fixture, user_id, overrides)
                result.run_id = run_id
                await db.commit()
                await self._drive(db, fixture, run_id)
                await self._grade(db, fixture, result, run_id, user_id)
                result.status = EvalResultStatus.done
            except Exception as exc:  # one broken fixture must not stop the suite
                log.exception("Eval fixture %s could not be graded", result.fixture_id)
                await db.rollback()
                result = await db.get(EvalResult, result_id, populate_existing=True)
                assert result is not None
                result.status = EvalResultStatus.error
                result.passed = False
                result.error = f"{type(exc).__name__}: {exc}"
            await db.commit()
            if self._on_result is not None:
                await self._on_result(result)

    async def _start(
        self, db: AsyncSession, fixture: Fixture, user_id: uuid.UUID, overrides: dict[str, str]
    ) -> uuid.UUID:
        documents: list[Document] = []
        if fixture.documents:
            owner = await self._documents_owner(db)
            embeddings = get_embeddings(self._settings)
            for d in fixture.documents:
                documents.append(
                    await ingest_document(
                        db,
                        user_id=owner,
                        filename=d.filename,
                        content_type="text/markdown",
                        data=d.text.encode(),
                        embeddings=embeddings,
                        settings=self._settings,
                    )
                )
        budget = fixture.budget_usd or self._settings.eval_budget_usd
        task = Task(
            user_id=user_id,
            prompt=fixture.prompt,
            documents=documents,
            budget_usd=budget,
            model_overrides=overrides or None,
            eval_fixture=fixture.id,
        )
        run = Run(
            task=task, agent="supervisor", budget_usd=budget, model_overrides=overrides or None
        )
        db.add_all([task, run])
        await db.commit()
        return run.id

    @staticmethod
    async def _documents_owner(db: AsyncSession) -> uuid.UUID:
        found = await db.scalar(select(User.id).where(User.email == EVAL_USER_EMAIL))
        if found is None:
            user = User(email=EVAL_USER_EMAIL, name="Eval harness")
            db.add(user)
            await db.commit()
            found = user.id
        return found

    async def _drive(self, db: AsyncSession, fixture: Fixture, run_id: uuid.UUID) -> None:
        """Run to the end, playing the reviewer's part when the run pauses for approval."""
        await self._runner.submit(run_id)
        for _ in range(MAX_PAUSES):
            run = await db.get(Run, run_id, populate_existing=True)
            assert run is not None
            if run.status != RunStatus.awaiting_approval:
                return
            approval = await db.scalar(
                select(Approval).where(
                    Approval.run_id == run_id, Approval.status == ApprovalStatus.pending
                )
            )
            if approval is None:
                raise RuntimeError("The run is paused but has no pending approval")
            action, edited = fixture.review, fixture.review_edit or None
            if action == "approve" and not approval.proposed_args.get("to"):
                action, edited = "reject", None  # nothing valid to approve; the checks report it
            resumed = await decide(
                db, self._runner, approval, action, "Decided by the eval fixture", edited
            )
            await resumed
        raise RuntimeError(f"The run paused more than {MAX_PAUSES} times")

    async def _grade(
        self,
        db: AsyncSession,
        fixture: Fixture,
        result: EvalResult,
        run_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> None:
        run = await db.get(Run, run_id, populate_existing=True)
        assert run is not None
        approvals = list(await db.scalars(select(Approval).where(Approval.run_id == run_id)))
        checks = run_checks(fixture, run, approvals)
        result.checks = [c.model_dump() for c in checks]
        result.cost_usd = run.cost_usd
        if run.started_at and run.finished_at:
            result.latency_ms = int((run.finished_at - run.started_at).total_seconds() * 1000)
        result.passed = all(c.passed for c in checks)
        await db.commit()  # keep the checks even if the judge fails

        # Nothing to judge when the run was meant to stop early, or didn't finish.
        if fixture.expect.status != "succeeded" or run.status != RunStatus.succeeded:
            return
        router = ModelRouter(self._settings)
        judge = router.resolve_agent("judge")

        async def record(e: UsageEvent) -> None:  # judge spend shows up on the Usage page
            async with self._sessionmaker() as usage_db:
                usage_db.add(
                    UsageRecord(
                        run_id=run_id,
                        user_id=user_id,
                        span_id=e.span_id,
                        agent="judge",
                        model=e.model,
                        prompt_tokens=e.prompt_tokens,
                        completion_tokens=e.completion_tokens,
                        cost_usd=e.cost_usd,
                        priced=e.priced,
                        latency_ms=e.latency_ms,
                    )
                )
                await usage_db.commit()

        tracer = RunTracer(str(run_id), prices=self._prices, on_usage=record)
        try:
            judgement = await judge_output(
                router.build(judge),
                load_suite(self._settings).rubric,
                fixture,
                output_to_grade(run.result_markdown, (run.result_data or {}).get("email")),
                tracer,
            )
        finally:
            result.judge_cost_usd = tracer.cost_usd or Decimal(0)
            await db.commit()
        result.score = judgement.score
        result.judge = judgement.to_dict(judge.spec)
        result.passed = bool(result.passed) and judgement.passed


async def fail_orphaned_evals(sessionmaker: async_sessionmaker[AsyncSession]) -> int:
    """API-launched eval runs still ``running`` at startup died with the previous process."""
    async with sessionmaker() as db:
        result = await db.execute(
            update(EvalRun)
            .where(EvalRun.status == EvalStatus.running, EvalRun.source == "api")
            .values(
                status=EvalStatus.failed,
                error="Interrupted by server restart",
                finished_at=utcnow(),
            )
        )
        await db.commit()
        return result.rowcount or 0  # type: ignore[attr-defined]
