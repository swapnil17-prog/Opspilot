"""Approvals inbox: list pending tool calls and decide them (approve / edit / reject).

A decision is recorded atomically (only a ``pending`` approval of an ``awaiting_approval`` run can
be decided, exactly once), then the run resumes from its checkpoint with the decision.
"""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession, Runner
from app.db.models import Approval, ApprovalStatus, Run, Task
from app.services.decisions import Action, DecisionConflictError, InvalidDecisionError, decide

router = APIRouter(prefix="/approvals", tags=["approvals"])


class ApprovalOut(BaseModel):
    id: uuid.UUID
    run_id: uuid.UUID
    task_id: uuid.UUID
    company: str | None
    prompt: str
    tool: str
    agent: str | None
    title: str
    summary: str | None
    proposed_args: dict[str, Any]
    final_args: dict[str, Any] | None
    context: dict[str, Any] | None
    status: ApprovalStatus
    comment: str | None
    created_at: datetime
    decided_at: datetime | None
    executed_at: datetime | None
    result: dict[str, Any] | None


class DecisionIn(BaseModel):
    comment: str | None = Field(default=None, max_length=2000)


class EditIn(DecisionIn):
    args: dict[str, Any] = Field(description="Replacement arguments, e.g. {to, subject, body}")


def _out(a: Approval, task: Task) -> ApprovalOut:
    return ApprovalOut(
        id=a.id,
        run_id=a.run_id,
        task_id=task.id,
        company=task.company,
        prompt=task.prompt,
        tool=a.tool,
        agent=a.agent,
        title=a.title,
        summary=a.summary,
        proposed_args=a.proposed_args,
        final_args=a.final_args,
        context=a.context,
        status=a.status,
        comment=a.comment,
        created_at=a.created_at,
        decided_at=a.decided_at,
        executed_at=a.executed_at,
        result=a.result,
    )


@router.get("", response_model=list[ApprovalOut])
async def list_approvals(
    db: DbSession,
    user: CurrentUser,
    state: Annotated[Literal["pending", "decided", "all"], Query(alias="status")] = "all",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[ApprovalOut]:
    query = (
        select(Approval, Task)
        .join(Run, Run.id == Approval.run_id)
        .join(Task, Task.id == Run.task_id)
        .where(Approval.user_id == user.id, Task.eval_fixture.is_(None))
        .order_by(Approval.created_at.desc())
        .limit(limit)
    )
    if state == "pending":
        query = query.where(Approval.status == ApprovalStatus.pending)
    elif state == "decided":
        query = query.where(Approval.status != ApprovalStatus.pending)
    return [_out(a, t) for a, t in (await db.execute(query)).all()]


async def _owned(db: DbSession, user: CurrentUser, approval_id: uuid.UUID) -> tuple[Approval, Task]:
    row = (
        await db.execute(
            select(Approval, Task)
            .join(Run, Run.id == Approval.run_id)
            .join(Task, Task.id == Run.task_id)
            .where(Approval.id == approval_id, Approval.user_id == user.id)
        )
    ).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Approval not found")
    return row[0], row[1]


@router.get("/{approval_id}", response_model=ApprovalOut)
async def get_approval(approval_id: uuid.UUID, db: DbSession, user: CurrentUser) -> ApprovalOut:
    approval, task = await _owned(db, user, approval_id)
    return _out(approval, task)


async def _decide(
    db: DbSession,
    user: CurrentUser,
    runner: Runner,
    approval_id: uuid.UUID,
    action: Action,
    comment: str | None,
    edited: dict[str, Any] | None = None,
) -> ApprovalOut:
    approval, task = await _owned(db, user, approval_id)
    try:
        await decide(db, runner, approval, action, comment, edited)
    except DecisionConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except InvalidDecisionError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    return _out(approval, task)


@router.post("/{approval_id}/approve", response_model=ApprovalOut, status_code=202)
async def approve(
    approval_id: uuid.UUID, body: DecisionIn, db: DbSession, user: CurrentUser, runner: Runner
) -> ApprovalOut:
    """Run the tool with the proposed arguments."""
    return await _decide(db, user, runner, approval_id, "approve", body.comment)


@router.post("/{approval_id}/edit", response_model=ApprovalOut, status_code=202)
async def edit(
    approval_id: uuid.UUID, body: EditIn, db: DbSession, user: CurrentUser, runner: Runner
) -> ApprovalOut:
    """Run the tool with the reviewer's changes (validated against the tool's arguments)."""
    return await _decide(db, user, runner, approval_id, "edit", body.comment, body.args)


@router.post("/{approval_id}/reject", response_model=ApprovalOut, status_code=202)
async def reject(
    approval_id: uuid.UUID, body: DecisionIn, db: DbSession, user: CurrentUser, runner: Runner
) -> ApprovalOut:
    """Skip the tool call; the run continues and records that it was rejected."""
    return await _decide(db, user, runner, approval_id, "reject", body.comment)
