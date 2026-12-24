"""Deciding an approval: record the decision atomically, then resume the paused run.

Used by the approvals API (a person decides) and by the eval harness (the fixture says what the
reviewer does; its mailbox is a sandbox that never delivers).
"""

import asyncio
from typing import Any, Literal

from pydantic import ValidationError
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.approvals import ApprovalDecision
from app.db.base import utcnow
from app.db.models import Approval, ApprovalStatus, Run, RunStatus
from app.services.task_runner import TaskRunner
from app.tools.gmail import GATED_TOOL_ARGS

Action = Literal["approve", "edit", "reject"]


class DecisionConflictError(RuntimeError):
    """The approval was already decided, or its run is no longer waiting."""


class InvalidDecisionError(ValueError):
    """The (edited) arguments aren't valid for the tool."""


def validated_args(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    schema = GATED_TOOL_ARGS.get(tool)
    if schema is None:
        return args
    try:
        return schema.model_validate(args).model_dump()
    except ValidationError as exc:
        raise InvalidDecisionError(
            "; ".join(
                f"{'.'.join(str(p) for p in e['loc']) or 'args'}: {e['msg']}" for e in exc.errors()
            )
        ) from exc


async def decide(
    db: AsyncSession,
    runner: TaskRunner,
    approval: Approval,
    action: Action,
    comment: str | None = None,
    edited: dict[str, Any] | None = None,
) -> asyncio.Task[None]:
    """Decide a pending approval exactly once. Returns the background task resuming the run."""
    if approval.status != ApprovalStatus.pending:
        raise DecisionConflictError(f"Already {approval.status.value}")

    final: dict[str, Any] | None
    if action == "reject":
        final, new_status = None, ApprovalStatus.rejected
    elif action == "edit":
        unknown = set(edited or {}) - set(approval.proposed_args)
        if unknown:
            raise InvalidDecisionError(f"Unknown fields: {', '.join(sorted(unknown))}")
        final = validated_args(approval.tool, {**approval.proposed_args, **(edited or {})})
        new_status = ApprovalStatus.edited
    else:
        final = validated_args(approval.tool, approval.proposed_args)
        new_status = ApprovalStatus.approved

    # Both updates are conditional, so concurrent or repeated decisions cannot both win.
    decided = await db.execute(
        update(Approval)
        .where(Approval.id == approval.id, Approval.status == ApprovalStatus.pending)
        .values(status=new_status, final_args=final, comment=comment, decided_at=utcnow())
    )
    resumed = await db.execute(
        update(Run)
        .where(Run.id == approval.run_id, Run.status == RunStatus.awaiting_approval)
        .values(status=RunStatus.running)
    )
    if not decided.rowcount or not resumed.rowcount:  # type: ignore[attr-defined]
        await db.rollback()
        raise DecisionConflictError("This approval can no longer be decided")
    await db.commit()
    await db.refresh(approval)

    await runner.bus.publish(
        approval.run_id,
        "approval_decision",
        {
            "id": str(approval.id),
            "action": action,
            "status": new_status.value,
            "final_args": final,
            "comment": comment,
        },
    )
    return runner.resume(
        approval.run_id,
        ApprovalDecision(
            approval_id=str(approval.id), action=action, args=final, comment=comment
        ).model_dump(),
    )
