"""Supervisor graph state. `plan`, `next_worker` and `route_log` make routing visible."""

import operator
from typing import Annotated, Any, Literal, TypedDict

from app.agents.supervisor.schemas import Worker

StepState = Literal["pending", "running", "done", "failed", "skipped"]


class PlanStep(TypedDict):
    id: str
    title: str
    worker: Worker
    status: StepState
    summary: str | None
    attempts: int


class RouteDecision(TypedDict):
    to: str  # worker name or "finalize"
    step_id: str | None
    reason: str


class SupervisorState(TypedDict, total=False):
    # input
    prompt: str
    documents: list[dict[str, str]]  # [{id, filename}]
    gmail_connected: bool
    document_ids: list[str]
    # planning & routing (visible to the UI)
    company: str | None
    plan: list[PlanStep]
    next_worker: str | None
    route_log: Annotated[list[RouteDecision], operator.add]
    # worker outputs
    research: dict[str, Any]  # {company, profile, report_markdown}
    doc_findings: dict[str, Any]  # {questions, answers, markdown}
    inbox: dict[str, Any]  # {query, thread_count, findings, markdown}
    email: dict[str, Any]  # outcome of the gated send: {status, to, subject, body, action, ...}
    # Human decisions on gated tool calls, in order (resumed from interrupt()).
    approvals: Annotated[list[dict[str, Any]], operator.add]
    draft: str
    draft_version: int
    critiques: Annotated[list[dict[str, Any]], operator.add]
    revision_count: int
    # long-term memory: facts recalled at the start, and what was saved at the end
    memories: list[dict[str, Any]]
    memory_saved: dict[str, Any]
    # which model each agent uses (router decision, incl. fallbacks), for the UI and traces
    models: dict[str, Any]
    # result
    final_output: str
