"""Approval records: creating them when a run pauses, deciding them, and the guard that gated
tools call before acting.

The guard is the enforcement point for "no side effect without a human decision": a gated tool
must ``claim`` a decided approval for the same tool and the exact same arguments. Claiming is an
atomic single-use update, so one approval can never authorise two sends.
"""

import json
import uuid
from typing import Any, Protocol

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.base import utcnow
from app.db.models import Approval, ApprovalStatus

APPROVED = (ApprovalStatus.approved, ApprovalStatus.edited)


class ApprovalRequiredError(PermissionError):
    """A gated tool was called without a valid, unused approval for these exact arguments."""


def canonical(args: dict[str, Any]) -> str:
    """Stable JSON form, so ``{"a":1,"b":2}`` and ``{"b":2,"a":1}`` compare equal."""
    return json.dumps(args, sort_keys=True, separators=(",", ":"), default=str)


class ApprovalGuard(Protocol):
    async def claim(self, approval_id: str | None, tool: str, args: dict[str, Any]) -> None: ...
    async def record_result(self, approval_id: str, result: dict[str, Any]) -> None: ...


class DbApprovalGuard:
    """Checks and consumes approvals in the database (the only implementation the app uses)."""

    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self._sessionmaker = sessionmaker

    async def claim(self, approval_id: str | None, tool: str, args: dict[str, Any]) -> None:
        if not approval_id:
            raise ApprovalRequiredError(f"{tool} requires an approval record; none was given")
        try:
            aid = uuid.UUID(str(approval_id))
        except ValueError as exc:
            raise ApprovalRequiredError(f"{tool}: invalid approval id") from exc
        async with self._sessionmaker() as db:
            approval = await db.get(Approval, aid)
            if approval is None:
                raise ApprovalRequiredError(f"{tool}: approval {aid} does not exist")
            if approval.tool != tool:
                raise ApprovalRequiredError(f"{tool}: approval {aid} is for {approval.tool}")
            if approval.status not in APPROVED:
                raise ApprovalRequiredError(f"{tool}: approval {aid} is {approval.status.value}")
            if canonical(approval.final_args or {}) != canonical(args):
                raise ApprovalRequiredError(f"{tool}: arguments differ from what was approved")
            # Atomic single use: only one caller can flip executed_at from NULL.
            result = await db.execute(
                update(Approval)
                .where(Approval.id == aid, Approval.executed_at.is_(None))
                .values(executed_at=utcnow())
            )
            await db.commit()
            if not result.rowcount:  # type: ignore[attr-defined]
                raise ApprovalRequiredError(f"{tool}: approval {aid} was already used")

    async def record_result(self, approval_id: str, result: dict[str, Any]) -> None:
        async with self._sessionmaker() as db:
            await db.execute(
                update(Approval).where(Approval.id == uuid.UUID(approval_id)).values(result=result)
            )
            await db.commit()
