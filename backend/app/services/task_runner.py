"""Runs the supervisor graph in the background, records steps, and publishes run events."""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Command
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.agents.approvals import ApprovalRequest
from app.agents.emailer.graph import EmailerDeps
from app.agents.inbox_analyst.graph import InboxDeps
from app.agents.memory.nodes import MemoryDeps
from app.agents.researcher.graph import ResearcherDeps
from app.agents.researcher.summaries import summarize_node
from app.agents.supervisor.graph import SupervisorDeps, build_supervisor_graph, result_payload
from app.core.config import Settings
from app.core.crypto import TokenCipher
from app.db.base import utcnow
from app.db.models import Approval, Run, RunStatus, Step, StepStatus, Task, UsageRecord
from app.evals.sandbox import (
    FixtureMailbox,
    fixture_fetch_tool,
    fixture_mailbox,
    fixture_memories,
    fixture_search_tool,
)
from app.evals.suite import get_fixture
from app.integrations.gmail import (
    AccessToken,
    FakeGmail,
    GmailReader,
    GmailSender,
    GoogleGmailReader,
    GoogleGmailSender,
)
from app.integrations.google_oauth import GoogleCredentialStore
from app.llm.embeddings import get_embeddings
from app.llm.router import ModelRouter
from app.mongo import save_best_effort, save_scraped_page
from app.observability.costs import price_table
from app.observability.spans import SpanStore
from app.observability.tracing import BudgetExceededError, RunTracer, UsageEvent
from app.services.approvals import DbApprovalGuard
from app.services.documents import RetrievedChunk, search_chunks
from app.services.events import EventBus
from app.services.memory import FactIn, MemoryStore
from app.tools.gmail import make_search_gmail_tool, make_send_email_tool
from app.tools.scrape import make_fetch_tool
from app.tools.search import make_search_tool

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RunContext:
    run_id: uuid.UUID
    user_id: uuid.UUID
    # Per-run model choice {role: "provider:model"} (TaskCreate.model_overrides)
    model_overrides: dict[str, str] = field(default_factory=dict)
    # Eval tasks: the fixture that stands in for the web, the mailbox and long-term memory.
    eval_fixture: str | None = None
    # Replays: the run this one branches from. Replays are experiments, so they never write memory.
    parent_run_id: uuid.UUID | None = None


DepsFactory = Callable[[RunContext], SupervisorDeps]


def _money(run: Run) -> dict[str, Any]:
    return {
        "cost_usd": float(run.cost_usd or 0),
        "budget_usd": float(run.budget_usd),
        "prompt_tokens": run.prompt_tokens or 0,
        "completion_tokens": run.completion_tokens or 0,
    }


def run_context(run: Run, task: Task) -> RunContext:
    overrides = run.model_overrides if run.model_overrides is not None else task.model_overrides
    return RunContext(
        run_id=run.id,
        user_id=task.user_id,
        model_overrides=dict(overrides or {}),
        eval_fixture=task.eval_fixture,
        parent_run_id=run.parent_run_id,
    )


@dataclass(frozen=True)
class Checkpoint:
    """A place in a finished (or paused) run that a replay can start from."""

    checkpoint_id: str
    label: str
    next_worker: str
    title: str
    created_at: str  # ISO 8601, UTC


RECURSION_LIMIT = 60
HIDDEN_NODES = {"supervisor"}  # routing is shown through the plan, not as a step row


@dataclass
class GmailAccess:
    reader: GmailReader
    sender: GmailSender
    read_connected: Callable[[], Awaitable[bool]]


def _sandbox_gmail(mailbox: FixtureMailbox | None) -> GmailAccess | None:
    if mailbox is None:
        return None
    return GmailAccess(reader=mailbox, sender=mailbox, read_connected=mailbox.is_ready)


def gmail_access(
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    user_id: uuid.UUID,
    fake: FakeGmail | None,
) -> GmailAccess | None:
    """Read and send use *separate* grants: the reader's token only has gmail.readonly."""
    if settings.gmail_provider == "disabled":
        return None
    if settings.gmail_provider == "fake":
        assert fake is not None

        async def always() -> bool:
            return True

        return GmailAccess(reader=fake, sender=fake, read_connected=always)

    cipher = TokenCipher.from_settings(settings) if settings.token_encryption_key else None
    store = GoogleCredentialStore(settings, sessionmaker, cipher)

    async def read_token() -> AccessToken:
        return await store.access_token(user_id, "gmail_read")

    async def send_token() -> AccessToken:
        return await store.access_token(user_id, "gmail_send")

    async def read_connected() -> bool:
        return cipher is not None and await store.is_connected(user_id, "gmail_read")

    async def send_connected() -> bool:
        return cipher is not None and await store.is_connected(user_id, "gmail_send")

    return GmailAccess(
        reader=GoogleGmailReader(read_token),
        sender=GoogleGmailSender(send_token, ready=send_connected),
        read_connected=read_connected,
    )


def default_deps_factory(
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    fake_gmail: FakeGmail | None = None,
) -> DepsFactory:
    # One fake mailbox per app, so its outbox outlives individual runs (demo / tests).
    fake = fake_gmail or (FakeGmail() if settings.gmail_provider == "fake" else None)

    memory_store = MemoryStore(
        sessionmaker,
        lambda: get_embeddings(settings),
        dedupe_similarity=settings.memory_dedupe_similarity,
    )

    def factory(ctx: RunContext) -> SupervisorDeps:
        run_id = ctx.run_id
        router = ModelRouter(settings, overrides=ctx.model_overrides)
        models = router.routing_table()  # raises LLMConfigError early if a role has no model
        llm = router.for_agent("planner")
        embeddings = None  # created lazily: runs without documents need no embedding key

        async def on_page(page: dict[str, Any]) -> None:
            await save_scraped_page({**page, "run_id": str(run_id), "scraped_at": utcnow()})

        async def retrieve(document_ids: list[str], query: str, k: int) -> list[RetrievedChunk]:
            nonlocal embeddings
            embeddings = embeddings or get_embeddings(settings)
            vector = await embeddings.aembed_query(query)
            async with sessionmaker() as db:
                return await search_chunks(db, [uuid.UUID(d) for d in document_ids], vector, k)

        async def on_threads(threads: list[dict[str, Any]]) -> None:
            for thread in threads:  # parsed emails, for later inspection (best effort)
                await save_best_effort(
                    "emails", {**thread, "run_id": str(run_id), "fetched_at": utcnow()}
                )

        fixture = get_fixture(settings, ctx.eval_fixture) if ctx.eval_fixture else None
        if fixture is not None:
            gmail = _sandbox_gmail(fixture_mailbox(fixture))
        else:
            gmail = gmail_access(settings, sessionmaker, ctx.user_id, fake)
        inbox = emailer = None
        if gmail is not None:
            inbox = InboxDeps(
                llm=router.for_agent("inbox_analyst"),
                search_tool=make_search_gmail_tool(gmail.reader, settings.inbox_max_threads),
                available=gmail.read_connected,
                lookback_days=settings.inbox_lookback_days,
                on_threads=on_threads if fixture is None else None,
            )
            emailer = EmailerDeps(
                llm=router.for_agent("emailer"),
                send_tool=make_send_email_tool(gmail.sender, DbApprovalGuard(sessionmaker)),
                sender_ready=gmail.sender.is_ready,
            )

        memory = None
        if settings.memory_enabled:

            async def recall(company: str, query: str) -> list[dict[str, Any]]:
                if fixture is not None:
                    return fixture_memories(fixture, company)
                found = await memory_store.recall(
                    ctx.user_id, company, query, settings.memory_top_k
                )
                # A replay must not "remember" what the run it is compared with just learned.
                parent = str(ctx.parent_run_id) if ctx.parent_run_id else None
                return [m for m in found if parent is None or m.get("source_run_id") != parent]

            async def save(company: str, facts: list[dict[str, str]]) -> dict[str, Any]:
                if fixture is not None or ctx.parent_run_id is not None:
                    reason = "eval run" if fixture is not None else "replay"
                    return {"saved": [], "duplicates": 0, "skipped": reason}
                result = await memory_store.save(
                    ctx.user_id, company, [FactIn(**f) for f in facts], run_id
                )
                return {"saved": result.saved, "duplicates": result.duplicates}

            memory = MemoryDeps(
                llm=router.for_agent("memory"),
                recall=recall,
                save=save,
                max_facts=settings.memory_max_facts_per_run,
            )

        return SupervisorDeps(
            llm=llm,
            writer_llm=router.for_agent("writer"),
            doc_llm=router.for_agent("doc_analyst"),
            critic_llm=router.for_agent("critic"),
            memory=memory,
            memory_top_k=settings.memory_top_k,
            models=models,
            inbox=inbox,
            emailer=emailer,
            research=ResearcherDeps(
                llm=router.for_agent("researcher"),
                search_tool=(
                    make_search_tool(settings) if fixture is None else fixture_search_tool(fixture)
                ),
                fetch_tool=(
                    make_fetch_tool(settings) if fixture is None else fixture_fetch_tool(fixture)
                ),
                on_page=on_page if fixture is None else None,
            ),
            retrieve=retrieve,
            rag_top_k=settings.rag_top_k,
            critic_pass_score=settings.critic_pass_score,
            max_revisions=settings.max_revisions,
        )

    return factory


class TaskRunner:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        checkpointer: BaseCheckpointSaver[Any],
        deps_factory: DepsFactory,
        bus: EventBus,
        spans: SpanStore,
        settings: Settings,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._checkpointer = checkpointer
        self._deps_factory = deps_factory
        self.bus = bus
        self.spans = spans
        self._settings = settings
        self._prices = price_table(settings)
        self._tasks: set[asyncio.Task[None]] = set()

    def submit(self, run_id: uuid.UUID) -> asyncio.Task[None]:
        return self.spawn(self.execute(run_id), f"run-{run_id}")

    def resume(self, run_id: uuid.UUID, decision: dict[str, Any]) -> asyncio.Task[None]:
        """Continue a run paused at ``interrupt()``, from its checkpoint, with the decision."""
        return self.spawn(self.execute(run_id, resume=decision), f"resume-{run_id}")

    def spawn(self, coro: Any, name: str) -> asyncio.Task[None]:
        """Run background work that ``wait_idle`` waits for and ``shutdown`` cancels."""
        task: asyncio.Task[None] = asyncio.create_task(coro, name=name)
        self._tasks.add(task)  # keep a strong reference until done
        task.add_done_callback(self._tasks.discard)
        return task

    async def wait_idle(self) -> None:
        """Wait for all submitted runs to finish (used by tests and the eval harness)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def shutdown(self) -> None:
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    async def execute(self, run_id: uuid.UUID, resume: dict[str, Any] | None = None) -> None:
        async with self._sessionmaker() as db:
            run = await db.get(Run, run_id)
            if run is None:
                log.error("Run %s not found", run_id)
                return
            task = (
                await db.execute(
                    select(Task).where(Task.id == run.task_id).options(selectinload(Task.documents))
                )
            ).scalar_one()
            run.status = RunStatus.running
            if resume is None or run.started_at is None:
                run.started_at = utcnow()
            await db.commit()
            await self.bus.publish(run_id, "run_status", {"status": "running"})

            steps: dict[str, Step] = {}  # langgraph task id -> Step row
            # Steps paused at an approval are picked up again when their node re-runs.
            waiting = {
                s.name: s
                for s in (
                    await db.scalars(
                        select(Step).where(Step.run_id == run_id, Step.status == StepStatus.waiting)
                    )
                ).all()
            }
            started = run.started_at
            if started.tzinfo is None:  # SQLite returns naive datetimes
                started = started.replace(tzinfo=utcnow().tzinfo)
            tracer = RunTracer(
                str(run_id),
                prices=self._prices,
                budget_usd=run.budget_usd,
                span_sink=self.spans.write,
                on_usage=self._usage_hook(run_id, task.user_id, run.budget_usd),
                payload_chars=self._settings.trace_payload_chars,
                # A resumed run keeps one budget, one cost total and one timeline.
                initial_cost_usd=run.cost_usd or Decimal(0),
                initial_prompt_tokens=run.prompt_tokens or 0,
                initial_completion_tokens=run.completion_tokens or 0,
                offset_ms=max(0.0, (utcnow() - started).total_seconds() * 1000),
            )
            config: dict[str, Any] = {
                "configurable": {"thread_id": str(run_id)},
                "recursion_limit": RECURSION_LIMIT,
                "callbacks": [tracer],
            }
            graph = None
            try:
                deps = self._deps_factory(run_context(run, task))
                graph = build_supervisor_graph(deps, self._checkpointer)
                inputs: Any
                if resume is not None:  # continue from the Postgres checkpoint
                    inputs = Command(resume=resume)
                elif (run.replay_from or {}).get("checkpoint_id"):  # branch off another run
                    await self._seed_replay(db, graph, run, task, deps)
                    inputs = None  # continue from the state just written
                else:
                    inputs = {
                        "prompt": task.prompt,
                        "documents": [
                            {"id": str(d.id), "filename": d.filename} for d in task.documents
                        ],
                    }
                async for ns, mode, data in graph.astream(
                    inputs, config, stream_mode=["tasks", "updates", "custom"], subgraphs=True
                ):
                    await self._handle(db, run, task, steps, ns, mode, data, waiting)

                snapshot = await graph.aget_state(config)
                if snapshot.interrupts:  # paused at interrupt(): wait for a human
                    await self._pause(db, run, task, snapshot, tracer)
                    return
                final = snapshot.values
                run.result_markdown = final.get("final_output")
                run.result_data = result_payload(final)
                self._apply_totals(run, tracer)
                await self.bus.publish(run_id, "result", {"markdown": run.result_markdown})
                # ``end`` is published before the status flips (see EventBus.stream).
                await self.bus.publish(run_id, "end", {"status": "succeeded", **_money(run)})
                run.status = RunStatus.succeeded
            except asyncio.CancelledError:
                self._apply_totals(run, tracer)
                await self._fail(
                    db, run, steps, "Run cancelled (server shutting down)", graph, config
                )
                raise
            except BudgetExceededError as exc:
                log.info("Run %s stopped: %s", run_id, exc)
                self._apply_totals(run, tracer)
                await self._fail(
                    db, run, steps, str(exc), graph, config, status=RunStatus.budget_exceeded
                )
                return
            except Exception as exc:
                log.exception("Run %s failed", run_id)
                self._apply_totals(run, tracer)
                await self._fail(db, run, steps, f"{type(exc).__name__}: {exc}", graph, config)
                return
            run.finished_at = utcnow()
            await db.commit()

    # --- replay -------------------------------------------------------------------------------

    async def checkpoints(self, run: Run, task: Task) -> list[Checkpoint]:
        """Points a run can be replayed from: each moment the supervisor was about to route to a
        worker. (Points after the last worker are left out: nothing would be redone.)"""
        graph = build_supervisor_graph(
            self._deps_factory(run_context(run, task)), self._checkpointer
        )
        out: list[Checkpoint] = []
        async for snap in graph.aget_state_history({"configurable": {"thread_id": str(run.id)}}):
            if snap.next != ("supervisor",):
                continue
            step = next((s for s in snap.values["plan"] if s["status"] == "pending"), None)
            if step is None:
                continue
            revision = snap.values.get("revision_count", 0) if step["worker"] != "emailer" else 0
            label = f"Before {step['worker'].replace('_', ' ')}"
            out.append(
                Checkpoint(
                    checkpoint_id=snap.config["configurable"]["checkpoint_id"],
                    label=label + (f" (revision {revision})" if revision else ""),
                    next_worker=step["worker"],
                    title=step["title"],
                    created_at=str(snap.created_at),
                )
            )
        return out[::-1]  # history is newest first

    async def _seed_replay(
        self, db: AsyncSession, graph: Any, run: Run, task: Task, deps: SupervisorDeps
    ) -> None:
        """Copy the parent's state at the checkpoint into this run's own thread, positioned just
        before the supervisor. The parent's thread is only read, never written."""
        assert run.replay_from is not None
        source = {
            "configurable": {
                "thread_id": str(run.parent_run_id),
                "checkpoint_id": run.replay_from["checkpoint_id"],
            }
        }
        values = dict((await graph.aget_state(source)).values)
        if not values.get("plan"):
            raise RuntimeError("The checkpoint to replay from no longer exists")
        values["models"] = deps.models  # this run's routing, not the parent's
        before_supervisor = "recall" if deps.memory is not None else "planner"
        await graph.aupdate_state(
            {"configurable": {"thread_id": str(run.id)}}, values, as_node=before_supervisor
        )
        # Work carried over from the parent shows up in this run's live view too.
        await self._publish_state_update(db, run, task, values)
        await self.bus.publish(
            run.id,
            "activity",
            {
                "agent": "supervisor",
                "message": f"Replaying an earlier run: {run.replay_from['label'].lower()}",
            },
        )

    @staticmethod
    def _apply_totals(run: Run, tracer: RunTracer) -> None:
        run.cost_usd = tracer.cost_usd
        run.prompt_tokens = tracer.prompt_tokens
        run.completion_tokens = tracer.completion_tokens

    def _usage_hook(
        self, run_id: uuid.UUID, user_id: uuid.UUID, budget: Decimal
    ) -> Callable[[UsageEvent], Awaitable[None]]:
        """Persist each priced LLM call and stream the running total to the browser."""

        async def on_usage(e: UsageEvent) -> None:
            async with self._sessionmaker() as db:
                db.add(
                    UsageRecord(
                        run_id=run_id,
                        user_id=user_id,
                        span_id=e.span_id,
                        agent=e.agent,
                        model=e.model,
                        prompt_tokens=e.prompt_tokens,
                        completion_tokens=e.completion_tokens,
                        cost_usd=e.cost_usd,
                        priced=e.priced,
                        latency_ms=e.latency_ms,
                    )
                )
                await db.commit()
            await self.bus.publish(
                run_id,
                "usage",
                {
                    "span_id": e.span_id,
                    "agent": e.agent,
                    "model": e.model,
                    "cost_usd": float(e.cost_usd),
                    "total_cost_usd": float(e.total_cost_usd),
                    "prompt_tokens": e.total_prompt_tokens,
                    "completion_tokens": e.total_completion_tokens,
                    "budget_usd": float(budget),
                },
            )

        return on_usage

    async def _handle(
        self,
        db: AsyncSession,
        run: Run,
        task: Task,
        steps: dict[str, Step],
        ns: tuple[str, ...],
        mode: str,
        data: Any,
        waiting: dict[str, Step] | None = None,
    ) -> None:
        if mode == "custom" and isinstance(data, dict):
            await self.bus.publish(run.id, data.get("type", "activity"), data)
        elif mode == "tasks":
            if not ns:
                await self._record_node(db, run, steps, data, waiting or {})
            elif (
                ns[0].startswith("researcher:")
                and len(ns) == 1
                and "result" in data
                and not data.get("error")
            ):
                # Surface the Researcher subgraph's internal steps as activity.
                summary, _ = summarize_node(data["name"], dict(data.get("result") or {}))
                await self.bus.publish(
                    run.id, "activity", {"agent": "researcher", "message": summary}
                )
        elif mode == "updates" and not ns:
            for update_ in data.values():
                if isinstance(update_, dict):
                    await self._publish_state_update(db, run, task, update_)

    async def _publish_state_update(
        self, db: AsyncSession, run: Run, task: Task, upd: dict[str, Any]
    ) -> None:
        if upd.get("company") and not task.company:
            task.company = upd["company"]
            await db.commit()
        if "plan" in upd:
            await self.bus.publish(
                run.id,
                "plan",
                {
                    "plan": upd["plan"],
                    "next_worker": upd.get("next_worker"),
                    "company": task.company,
                },
            )
        for decision in upd.get("route_log", []):
            await self.bus.publish(run.id, "route", dict(decision))
        for critique in upd.get("critiques", []):
            await self.bus.publish(run.id, "critique", critique)
        if "draft" in upd:
            await self.bus.publish(
                run.id, "draft", {"version": upd.get("draft_version"), "markdown": upd["draft"]}
            )
        if "research" in upd:
            await self.bus.publish(
                run.id,
                "research",
                {
                    "company": upd["research"].get("company"),
                    "markdown": upd["research"].get("report_markdown"),
                },
            )
        if "doc_findings" in upd:
            await self.bus.publish(run.id, "doc_findings", upd["doc_findings"])
        if "inbox" in upd:
            await self.bus.publish(run.id, "inbox", upd["inbox"])
        if "email" in upd:
            await self.bus.publish(run.id, "email", upd["email"])
        if "memories" in upd:
            await self.bus.publish(run.id, "memories", {"memories": upd["memories"]})
        if "memory_saved" in upd:
            await self.bus.publish(run.id, "memory_saved", upd["memory_saved"])
        if "models" in upd:
            await self.bus.publish(run.id, "models", upd["models"])

    async def _pause(
        self, db: AsyncSession, run: Run, task: Task, snapshot: Any, tracer: RunTracer
    ) -> None:
        """Turn the graph's pending interrupt into an approval record and park the run.

        The approval row and the ``awaiting_approval`` status are committed together, so a
        decision can only arrive once both exist. Nothing is held in memory: the checkpoint is
        in Postgres, so the API may restart while the run waits.
        """
        created = []
        for intr in snapshot.interrupts:
            request = ApprovalRequest.model_validate(intr.value)
            approval = Approval(
                run_id=run.id,
                user_id=task.user_id,
                interrupt_id=getattr(intr, "id", None),
                tool=request.tool,
                agent=request.agent,
                title=request.title[:300],
                summary=request.summary,
                proposed_args=request.args,
                context=request.context,
            )
            db.add(approval)
            created.append(approval)
        run.result_data = result_payload(snapshot.values)
        self._apply_totals(run, tracer)
        run.status = RunStatus.awaiting_approval
        await db.commit()
        for approval in created:
            await self.bus.publish(run.id, "approval", approval_event(approval))
        await self.bus.publish(run.id, "run_status", {"status": "awaiting_approval"})
        log.info("Run %s paused for approval (%d pending)", run.id, len(created))

    async def _record_node(
        self,
        db: AsyncSession,
        run: Run,
        steps: dict[str, Step],
        event: dict[str, Any],
        waiting: dict[str, Step],
    ) -> None:
        name = event["name"]
        if name in HIDDEN_NODES:
            return
        tid = event["id"]
        if "result" not in event and "error" not in event:  # node started
            if name in waiting:  # a node that paused for approval is running again
                step = waiting.pop(name)
                step.status = StepStatus.running
                steps[tid] = step
                await db.commit()
                await self.bus.publish(run.id, "node", {"name": name, "status": "running"})
                return
            step = Step(
                run_id=run.id,
                position=len(steps),
                name=name,
                status=StepStatus.running,
                started_at=utcnow(),
            )
            steps[tid] = step
            db.add(step)
            await db.commit()
            await self.bus.publish(run.id, "node", {"name": name, "status": "running"})
            return

        step = steps.get(tid)
        if step is None:
            return
        if event.get("interrupts"):  # paused inside this node, waiting for a human decision
            step.status = StepStatus.waiting
            step.summary = "Waiting for your approval"
            await db.commit()
            await self.bus.publish(run.id, "node", {"name": name, "status": "waiting"})
            return
        step.finished_at = utcnow()
        if event.get("error"):
            step.status = StepStatus.failed
            step.error = str(event["error"])
        else:
            result = dict(event.get("result") or {})
            step.status = StepStatus.succeeded
            plan_step = next((s for s in result.get("plan", []) if s["worker"] == name), None)
            if plan_step:
                step.summary = plan_step["summary"]
                if plan_step["status"] == "failed":
                    step.status = StepStatus.failed
                    step.error = plan_step["summary"]
            elif name == "planner":
                step.summary = f"Planned {len(result.get('plan', []))} steps"
                step.output = {"plan": result.get("plan")}
            elif name == "finalize":
                step.summary = "Result ready"
        await db.commit()
        await self.bus.publish(
            run.id, "node", {"name": name, "status": step.status.value, "error": step.error}
        )

    async def _fail(
        self,
        db: AsyncSession,
        run: Run,
        steps: dict[str, Step],
        message: str,
        graph: Any,
        config: dict[str, Any],
        status: RunStatus = RunStatus.failed,
    ) -> None:
        for step in steps.values():
            if step.status == StepStatus.running:
                step.status = StepStatus.failed
                step.error = step.error or message
                step.finished_at = utcnow()
        if graph is not None:  # keep whatever the agents produced before the failure
            try:
                partial = (await graph.aget_state(config)).values
                run.result_data = result_payload(partial)
                # Steps that never finished are shown as skipped, not as still running.
                for item in run.result_data.get("plan") or []:
                    if item.get("status") in ("pending", "running"):
                        item["status"] = "skipped"
                        item["summary"] = item.get("summary") or "Not finished: run stopped"
                # Keep the best output produced before stopping (useful after a budget stop).
                run.result_markdown = partial.get("draft") or (partial.get("research") or {}).get(
                    "report_markdown"
                )
            except Exception:
                log.warning("Could not read partial state for run %s", run.id, exc_info=True)
        try:
            await self.bus.publish(run.id, "error", {"message": message, "status": status.value})
            await self.bus.publish(
                run.id, "end", {"status": status.value, "error": message, **_money(run)}
            )
        except Exception:
            log.warning("Could not publish failure events for run %s", run.id, exc_info=True)
        run.status = status
        run.error = message
        run.finished_at = utcnow()
        await db.commit()


def approval_event(approval: Approval) -> dict[str, Any]:
    return {
        "id": str(approval.id),
        "tool": approval.tool,
        "agent": approval.agent,
        "title": approval.title,
        "summary": approval.summary,
        "args": approval.proposed_args,
        "context": approval.context or {},
        "status": approval.status.value,
    }


async def fail_orphaned_runs(sessionmaker: async_sessionmaker[AsyncSession]) -> int:
    """Runs still queued/running at startup were interrupted by a restart. Runs that are
    ``awaiting_approval`` are left alone: their state is in the checkpoint and they resume
    when someone decides."""
    async with sessionmaker() as db:
        result = await db.execute(
            update(Run)
            .where(Run.status.in_([RunStatus.queued, RunStatus.running]))
            .values(
                status=RunStatus.failed,
                error="Interrupted by server restart",
                finished_at=utcnow(),
            )
        )
        await db.commit()
        return result.rowcount or 0  # type: ignore[attr-defined]
