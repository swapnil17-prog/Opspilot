"""Single entry point for chat models: a thin wrapper over the config-driven router.

Graph code receives models through its deps; the runner builds them with
``ModelRouter.for_agent(name)``. ``get_chat_model(role)`` stays for callers that only need a role.
"""

from langchain_core.language_models import BaseChatModel

from app.core.config import Settings, get_settings
from app.llm.router import LLMConfigError, ModelRole, ModelRouter

__all__ = ["LLMConfigError", "ModelRole", "get_chat_model"]


def get_chat_model(role: ModelRole = "fast", settings: Settings | None = None) -> BaseChatModel:
    return ModelRouter(settings or get_settings()).model(role)
