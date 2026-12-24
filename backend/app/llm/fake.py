"""Deterministic chat model for tests and key-less demos.

Supports plain text replies and ``with_structured_output`` / ``bind_tools``: when tools are bound,
it answers with a tool call whose arguments come from ``structured[<tool name>]``.
"""

import json
import uuid
from collections.abc import Callable, Sequence
from typing import Any

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel, LanguageModelInput
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.messages.ai import UsageMetadata
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import Field

ArgsFactory = dict[str, Any] | Callable[[list[BaseMessage]], dict[str, Any]]


def _usage(prompt: int, output: int) -> UsageMetadata:
    return {"input_tokens": prompt, "output_tokens": output, "total_tokens": prompt + output}


class FakeChatModel(BaseChatModel):
    structured: dict[str, ArgsFactory] = Field(default_factory=dict)
    responses: list[str] = Field(default_factory=lambda: ["OK"])
    # Optional: compute the text reply from the messages (overrides ``responses``).
    respond: Callable[[list[BaseMessage]], str] | None = None
    calls: list[list[BaseMessage]] = Field(default_factory=list)
    model_name: str = "fake-model"

    @property
    def _llm_type(self) -> str:
        return "fake-chat"

    def bind_tools(
        self,
        tools: Sequence[dict[str, Any] | type | Callable[..., Any] | BaseTool],
        *,
        tool_choice: str | None = None,
        **kwargs: Any,
    ) -> Runnable[LanguageModelInput, AIMessage]:
        names = [convert_to_openai_tool(t)["function"]["name"] for t in tools]
        return self.bind(tool_names=names, **kwargs)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        tool_names: list[str] | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.calls.append(list(messages))
        # Rough token estimate (~4 chars/token) so cost tracking has realistic numbers.
        prompt_tokens = max(1, sum(len(str(m.content)) for m in messages) // 4)
        if tool_names:
            name = tool_names[0]
            if name not in self.structured:
                raise KeyError(f"FakeChatModel has no structured response for tool {name!r}")
            spec = self.structured[name]
            args = spec(messages) if callable(spec) else spec
            out = max(1, len(json.dumps(args, default=str)) // 4)
            message = AIMessage(
                content="",
                tool_calls=[{"name": name, "args": args, "id": f"call_{uuid.uuid4().hex[:8]}"}],
                usage_metadata=_usage(prompt_tokens, out),
            )
        else:
            text = (
                self.respond(messages)
                if self.respond
                else self.responses[(len(self.calls) - 1) % len(self.responses)]
            )
            message = AIMessage(
                content=text, usage_metadata=_usage(prompt_tokens, max(1, len(text) // 4))
            )
        message.response_metadata = {"model_name": self.model_name}
        return ChatResult(generations=[ChatGeneration(message=message)])
