"""Emit live activity from inside graph nodes (LangGraph ``custom`` stream mode)."""

from typing import Any

from langgraph.config import get_stream_writer


def emit(agent: str, message: str, **data: Any) -> None:
    """Send an activity line to whoever is streaming the run. No-op outside a streamed run."""
    try:
        writer = get_stream_writer()
    except RuntimeError:  # not inside a runnable context (e.g. direct unit test of a helper)
        return
    writer({"type": "activity", "agent": agent, "message": message, **data})
