import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from app.db.models import RunStatus, StepStatus
from app.llm.router import ROLES, ModelSpec
from app.schemas.documents import DocumentOut


def _valid_overrides(value: dict[str, str]) -> dict[str, str]:
    for role, spec in value.items():
        if role not in ROLES:
            raise ValueError(f"unknown role {role!r} (one of {', '.join(ROLES)})")
        ModelSpec.parse(spec)
    return {role: str(ModelSpec.parse(spec)) for role, spec in value.items()}


# {role: "provider:model"}, checked against the router's roles and providers.
ModelOverrides = Annotated[dict[str, str], AfterValidator(_valid_overrides)]


class TaskCreate(BaseModel):
    prompt: str = Field(
        min_length=3, max_length=4000, examples=["Prepare me for a pitch to Acme Corp"]
    )
    document_ids: list[uuid.UUID] = Field(default_factory=list, max_length=10)
    budget_usd: Decimal | None = Field(
        default=None, gt=0, le=100, description="Max spend for the run; default from settings"
    )
    model_overrides: ModelOverrides = Field(
        default_factory=dict,
        description='Per-run model choice by role, e.g. {"writer": "google:gemini-2.5-pro"}. '
        "Tried first; if its provider has no key the router falls back to the config.",
        examples=[{"writer": "openai:gpt-4.1"}],
    )


class StepOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    position: int
    name: str
    status: StepStatus
    summary: str | None
    output: dict[str, Any] | None
    error: str | None
    started_at: datetime | None
    finished_at: datetime | None


class RunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    status: RunStatus
    agent: str
    result_markdown: str | None
    result_data: dict[str, Any] | None
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    budget_usd: float
    cost_usd: float
    prompt_tokens: int
    completion_tokens: int
    parent_run_id: uuid.UUID | None = None
    replay_from: dict[str, Any] | None = None
    steps: list[StepOut] = []


class RunBrief(BaseModel):
    """One run of a task, for lists and comparisons."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    task_id: uuid.UUID
    status: RunStatus
    created_at: datetime
    cost_usd: float
    parent_run_id: uuid.UUID | None
    replay_from: dict[str, Any] | None  # {checkpoint_id, label, next_worker, created_at}
    model_overrides: dict[str, str] | None


class TaskOut(BaseModel):
    id: uuid.UUID
    prompt: str
    company: str | None
    created_at: datetime
    documents: list[DocumentOut] = []
    run: RunOut | None  # the original run, or the one asked for with ?run_id=
    runs: list[RunBrief] = []  # the original and its replays, oldest first
    eval_fixture: str | None = None


class TaskSummary(BaseModel):
    id: uuid.UUID
    prompt: str
    company: str | None
    created_at: datetime
    status: RunStatus | None
    cost_usd: float | None = None
