"""Relational data model: users, tasks, runs, steps, run events, documents and chunks."""

import enum
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    JSON,
    BigInteger,
    Column,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.config import EMBEDDING_DIM
from app.db.base import Base, TimestampMixin, utcnow


class RunStatus(enum.StrEnum):
    queued = "queued"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"
    budget_exceeded = "budget_exceeded"
    awaiting_approval = "awaiting_approval"  # paused at interrupt(); resumes after a decision


TERMINAL_RUN_STATUSES = frozenset(
    {RunStatus.succeeded, RunStatus.failed, RunStatus.budget_exceeded}
)

USD = Numeric(14, 8)


class DocumentStatus(enum.StrEnum):
    ready = "ready"
    failed = "failed"


class StepStatus(enum.StrEnum):
    running = "running"
    waiting = "waiting"  # node paused for human approval
    succeeded = "succeeded"
    failed = "failed"


def _enum(e: type[enum.Enum], name: str) -> Enum:
    # Store as VARCHAR + CHECK so new values only need a migration, not ALTER TYPE.
    return Enum(e, name=name, native_enum=False, length=32, validate_strings=True)


class User(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    name: Mapped[str | None] = mapped_column(String(200))

    tasks: Mapped[list["Task"]] = relationship(back_populates="user")


task_documents = Table(
    "task_documents",
    Base.metadata,
    Column("task_id", ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True),
    Column("document_id", ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True),
)


class Task(TimestampMixin, Base):
    """What the user asked for. One task can have several runs (retries, replays)."""

    __tablename__ = "tasks"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    company: Mapped[str | None] = mapped_column(String(200))
    budget_usd: Mapped[Decimal | None] = mapped_column(USD)  # None = default from settings
    # Per-run model choice: {role: "provider:model"}, tried before the config's candidates.
    model_overrides: Mapped[dict[str, str] | None] = mapped_column(JSON)
    # Set for tasks created by the eval harness: the fixture that supplies every tool's data.
    # Such tasks never reach the web or a mailbox, and are hidden from the normal lists.
    eval_fixture: Mapped[str | None] = mapped_column(String(100))

    user: Mapped[User] = relationship(back_populates="tasks")
    runs: Mapped[list["Run"]] = relationship(
        back_populates="task", order_by="Run.created_at", cascade="all, delete-orphan"
    )
    documents: Mapped[list["Document"]] = relationship(secondary=task_documents)


class Run(TimestampMixin, Base):
    """One execution of a task's agent graph. ``id`` doubles as the LangGraph thread_id."""

    __tablename__ = "runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), index=True, nullable=False
    )
    status: Mapped[RunStatus] = mapped_column(
        _enum(RunStatus, "run_status"), default=RunStatus.queued, nullable=False
    )
    agent: Mapped[str] = mapped_column(String(64), nullable=False, default="supervisor")
    result_markdown: Mapped[str | None] = mapped_column(Text)
    result_data: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Budget in force for this run, and running totals kept by the tracing callback.
    budget_usd: Mapped[Decimal] = mapped_column(USD, nullable=False, default=Decimal("0.5"))
    cost_usd: Mapped[Decimal] = mapped_column(USD, nullable=False, default=Decimal(0))
    prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Replays: the run this one was branched from, and the checkpoint it started at
    # ({checkpoint_id, label, next_worker, created_at}; checkpoint_id None = from the start).
    parent_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("runs.id", ondelete="SET NULL"), index=True
    )
    replay_from: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    # Model choice for this run; None = the task's ``model_overrides``.
    model_overrides: Mapped[dict[str, str] | None] = mapped_column(JSON)

    task: Mapped[Task] = relationship(back_populates="runs")
    steps: Mapped[list["Step"]] = relationship(
        back_populates="run", order_by="Step.position", cascade="all, delete-orphan"
    )


class Step(TimestampMixin, Base):
    """One node execution inside a run."""

    __tablename__ = "steps"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("runs.id", ondelete="CASCADE"), index=True, nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[StepStatus] = mapped_column(
        _enum(StepStatus, "step_status"), default=StepStatus.running, nullable=False
    )
    summary: Mapped[str | None] = mapped_column(Text)
    output: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    run: Mapped[Run] = relationship(back_populates="steps")


class RunEvent(Base):
    """Append-only event log of a run; the SSE stream replays it (``seq`` is the SSE event id)."""

    __tablename__ = "run_events"
    __table_args__ = (UniqueConstraint("run_id", "seq", name="uq_run_events_run_id_seq"),)

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("runs.id", ondelete="CASCADE"), index=True, nullable=False
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class Document(TimestampMixin, Base):
    """An uploaded file. Raw page text lives in Mongo (``documents``); chunks live here."""

    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[DocumentStatus] = mapped_column(
        _enum(DocumentStatus, "document_status"), default=DocumentStatus.ready, nullable=False
    )
    error: Mapped[str | None] = mapped_column(Text)

    chunks: Mapped[list["DocumentChunk"]] = relationship(
        back_populates="document", cascade="all, delete-orphan", order_by="DocumentChunk.position"
    )


class DocumentChunk(Base):
    __tablename__ = "document_chunks"
    __table_args__ = (
        Index(
            "ix_document_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True, nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    page: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM), nullable=False)

    document: Mapped[Document] = relationship(back_populates="chunks")


class UsageRecord(Base):
    """One priced LLM call. Written by the tracing callback; the usage dashboard aggregates it."""

    __tablename__ = "usage_records"
    __table_args__ = (Index("ix_usage_records_user_id_created_at", "user_id", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("runs.id", ondelete="CASCADE"), index=True, nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    span_id: Mapped[str] = mapped_column(String(64), nullable=False)
    agent: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False)
    completion_tokens: Mapped[int] = mapped_column(Integer, nullable=False)
    cost_usd: Mapped[Decimal] = mapped_column(USD, nullable=False)
    priced: Mapped[bool] = mapped_column(nullable=False, default=True)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class ApprovalStatus(enum.StrEnum):
    pending = "pending"
    approved = "approved"
    edited = "edited"  # approved with the human's changes
    rejected = "rejected"


class Approval(TimestampMixin, Base):
    """A human decision on one ``requires_approval`` tool call, created when the run pauses.

    Gated tools check this row before acting: it must be decided (approved/edited), for the same
    tool and exactly the same arguments, and not used yet (``executed_at`` is set atomically).
    """

    __tablename__ = "approvals"
    __table_args__ = (Index("ix_approvals_user_id_status", "user_id", "status"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("runs.id", ondelete="CASCADE"), index=True, nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    interrupt_id: Mapped[str | None] = mapped_column(String(64))
    tool: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    agent: Mapped[str | None] = mapped_column(String(64))
    proposed_args: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    final_args: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # what was approved
    context: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # extra info for the reviewer
    status: Mapped[ApprovalStatus] = mapped_column(
        _enum(ApprovalStatus, "approval_status"), default=ApprovalStatus.pending, nullable=False
    )
    comment: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # e.g. sent message id or error

    run: Mapped[Run] = relationship()


class OAuthCredential(TimestampMixin, Base):
    """One OAuth grant. Gmail read and send are separate grants (``purpose``) so the reader's
    token only ever carries ``gmail.readonly``. Tokens are Fernet-encrypted at rest."""

    __tablename__ = "oauth_credentials"
    __table_args__ = (UniqueConstraint("user_id", "purpose"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False, default="google")
    purpose: Mapped[str] = mapped_column(String(32), nullable=False)  # gmail_read | gmail_send
    account_email: Mapped[str | None] = mapped_column(String(320))
    scopes: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    access_token_enc: Mapped[str | None] = mapped_column(Text)
    refresh_token_enc: Mapped[str | None] = mapped_column(Text)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Memory(Base):
    """A durable fact about a company, learned in a run and recalled in later runs (pgvector)."""

    __tablename__ = "memories"
    __table_args__ = (
        Index("ix_memories_user_id_company_key", "user_id", "company_key"),
        Index(
            "ix_memories_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    company: Mapped[str] = mapped_column(String(200), nullable=False)  # as first written
    company_key: Mapped[str] = mapped_column(String(200), nullable=False)  # normalised for lookup
    fact: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False, default="other")
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIM), nullable=False)
    # Keep the fact if its run is deleted; just lose the link.
    source_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("runs.id", ondelete="SET NULL"), index=True
    )
    recall_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_recalled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class EvalStatus(enum.StrEnum):
    running = "running"
    completed = "completed"
    failed = "failed"  # the harness itself stopped (restart, crash), not a failing eval


class EvalResultStatus(enum.StrEnum):
    pending = "pending"
    running = "running"
    done = "done"
    error = "error"  # couldn't be graded (e.g. the judge failed); never counts as a pass


class EvalRun(TimestampMixin, Base):
    """One execution of the eval suite, with its headline numbers."""

    __tablename__ = "eval_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    label: Mapped[str] = mapped_column(String(200), nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False)  # cli | api
    status: Mapped[EvalStatus] = mapped_column(
        _enum(EvalStatus, "eval_status"), default=EvalStatus.running, nullable=False
    )
    model_overrides: Mapped[dict[str, str] | None] = mapped_column(JSON)
    # What was run, so results stay interpretable: models per agent, judge, suite hash, ...
    config: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    total: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    passed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    errors: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    success_rate: Mapped[float | None] = mapped_column(Float)
    avg_score: Mapped[float | None] = mapped_column(Float)
    avg_cost_usd: Mapped[Decimal | None] = mapped_column(USD)
    total_cost_usd: Mapped[Decimal | None] = mapped_column(USD)
    judge_cost_usd: Mapped[Decimal | None] = mapped_column(USD)
    p50_latency_ms: Mapped[int | None] = mapped_column(Integer)
    p95_latency_ms: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    results: Mapped[list["EvalResult"]] = relationship(
        back_populates="eval_run", order_by="EvalResult.position", cascade="all, delete-orphan"
    )


class EvalResult(Base):
    """How one fixture did in one eval run."""

    __tablename__ = "eval_results"
    __table_args__ = (UniqueConstraint("eval_run_id", "fixture_id"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    eval_run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("eval_runs.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    fixture_id: Mapped[str] = mapped_column(String(100), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("runs.id", ondelete="SET NULL"), index=True
    )
    status: Mapped[EvalResultStatus] = mapped_column(
        _enum(EvalResultStatus, "eval_result_status"),
        default=EvalResultStatus.pending,
        nullable=False,
    )
    passed: Mapped[bool | None] = mapped_column()
    checks: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    score: Mapped[float | None] = mapped_column(Float)  # weighted judge score, 1-5
    judge: Mapped[dict[str, Any] | None] = mapped_column(JSON)  # scores, reasons, model
    cost_usd: Mapped[Decimal | None] = mapped_column(USD)
    judge_cost_usd: Mapped[Decimal | None] = mapped_column(USD)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)

    eval_run: Mapped[EvalRun] = relationship(back_populates="results")
