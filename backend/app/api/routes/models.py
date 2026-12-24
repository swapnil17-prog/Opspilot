"""The model router's configuration and current choices (read-only)."""

from typing import Any

from fastapi import APIRouter

from app.core.config import get_settings
from app.llm.router import ROLES, ModelRouter

router = APIRouter(prefix="/models", tags=["models"])


@router.get("")
async def routing() -> dict[str, Any]:
    """Per role: candidates in order, whether each is usable now, and the one the router picks."""
    settings = get_settings()
    model_router = ModelRouter(settings)
    roles: dict[str, Any] = {}
    for role in ROLES:
        candidates = []
        for spec in model_router.config.roles[role]:
            reason = model_router._unusable(spec.provider)
            candidates.append({"spec": str(spec), "usable": reason is None, "reason": reason})
        try:
            selected: str | None = model_router.resolve(role).spec
        except Exception:  # no usable candidate: shown in the UI, not an API error
            selected = None
        roles[role] = {"selected": selected, "candidates": candidates}
    return {
        "llm_provider": settings.llm_provider,
        "agents": model_router.config.agents,
        "roles": roles,
    }
