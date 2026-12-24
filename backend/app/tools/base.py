"""Shared tool helpers. Every tool declares whether it needs human approval (Phase 4 gate)."""

from langchain_core.tools import BaseTool


def tag_tool(t: BaseTool, *, requires_approval: bool, **extra: object) -> BaseTool:
    t.metadata = {**(t.metadata or {}), "requires_approval": requires_approval, **extra}
    return t


def requires_approval(t: BaseTool) -> bool:
    return bool((t.metadata or {}).get("requires_approval", False))
