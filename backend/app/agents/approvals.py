"""The generic approval gate: any tool with ``requires_approval=True`` pauses the graph.

``run_gated_tool`` calls LangGraph's ``interrupt()`` with an ``ApprovalRequest``. The runner sees
the interrupt, stores an ``approvals`` row and marks the run ``awaiting_approval``; the checkpoint
lives in Postgres, so the pause survives restarts. A decision resumes the graph with
``Command(resume=ApprovalDecision)``, and this function continues from the ``interrupt()`` call:
reject → nothing runs; approve → the proposed args; edit → the human's args. The tool still
checks the approval record itself (defence in depth: see ``services/approvals.py``).

On resume LangGraph re-runs the calling node from the top, so everything before
``run_gated_tool`` must be free of side effects (draft first in an earlier node, then gate).
"""

from typing import Any, Literal

from langchain_core.tools import BaseTool
from langgraph.types import interrupt
from pydantic import BaseModel, Field

from app.tools.base import requires_approval


class ApprovalRequest(BaseModel):
    """Interrupt payload: everything a reviewer needs to decide."""

    kind: Literal["tool_call"] = "tool_call"
    tool: str
    agent: str
    title: str
    summary: str | None = None
    args: dict[str, Any]
    context: dict[str, Any] = Field(default_factory=dict)


class ApprovalDecision(BaseModel):
    """Resume value. ``args`` are the final, approved arguments (the edited ones for "edit")."""

    approval_id: str
    action: Literal["approve", "edit", "reject"]
    args: dict[str, Any] | None = None
    comment: str | None = None


class GatedResult(BaseModel):
    status: Literal["executed", "rejected", "failed"]
    args: dict[str, Any]
    decision: ApprovalDecision | None = None
    output: Any = None
    error: str | None = None


async def run_gated_tool(
    tool: BaseTool,
    args: dict[str, Any],
    *,
    agent: str,
    title: str,
    summary: str | None = None,
    context: dict[str, Any] | None = None,
) -> GatedResult:
    if not requires_approval(tool):
        return GatedResult(status="executed", args=args, output=await tool.ainvoke(args))

    raw = interrupt(
        ApprovalRequest(
            tool=tool.name,
            agent=agent,
            title=title,
            summary=summary,
            args=args,
            context=context or {},
        ).model_dump()
    )
    decision = ApprovalDecision.model_validate(raw)
    if decision.action == "reject":
        return GatedResult(status="rejected", args=args, decision=decision)

    final = decision.args if decision.args is not None else args
    try:
        output = await tool.ainvoke({**final, "approval_id": decision.approval_id})
    except Exception as exc:  # recorded on the approval and in state; the run carries on
        return GatedResult(
            status="failed", args=final, decision=decision, error=f"{type(exc).__name__}: {exc}"
        )
    return GatedResult(status="executed", args=final, decision=decision, output=output)
