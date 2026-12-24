"""API payloads for eval runs."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.db.models import EvalResultStatus, EvalStatus
from app.schemas.tasks import ModelOverrides


class EvalRunCreate(BaseModel):
    label: str | None = Field(default=None, max_length=200)
    fixture_ids: list[str] = Field(default_factory=list, description="Empty = the whole suite")
    categories: list[str] = Field(default_factory=list)
    model_overrides: ModelOverrides = Field(default_factory=dict)


class EvalRunSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    label: str
    source: str
    status: EvalStatus
    model_overrides: dict[str, str] | None
    config: dict[str, Any]
    total: int
    passed: int
    errors: int
    success_rate: float | None
    avg_score: float | None
    avg_cost_usd: float | None
    total_cost_usd: float | None
    judge_cost_usd: float | None
    p50_latency_ms: int | None
    p95_latency_ms: int | None
    error: str | None
    created_at: datetime
    finished_at: datetime | None
    completed: int = 0  # results graded so far (progress while running)


class EvalResultOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    fixture_id: str
    category: str
    title: str
    status: EvalResultStatus
    passed: bool | None
    checks: list[dict[str, Any]]
    score: float | None
    judge: dict[str, Any] | None
    cost_usd: float | None
    judge_cost_usd: float | None
    latency_ms: int | None
    error: str | None
    run_id: uuid.UUID | None
    task_id: uuid.UUID | None = None


class EvalRunDetail(EvalRunSummary):
    results: list[EvalResultOut]


class FixtureOut(BaseModel):
    id: str
    category: str
    title: str
    prompt: str


class SuiteOut(BaseModel):
    version: str
    fixtures: list[FixtureOut]
    rubric: dict[str, Any]
    judge: str | None  # "provider:model", or None when no model is usable
    max_cost_usd: float  # worst case for the whole suite: the sum of the per-task budgets
