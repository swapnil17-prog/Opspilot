"""RunTracer: one LangChain callback handler per run that

* turns every graph, node, LLM and tool call into a span with a parent id (run → step → span),
* prices every LLM call (tokens times the per-model price) and reports it through ``on_usage``,
* enforces the run's budget by raising ``BudgetExceededError`` (``raise_error = True``).

Only that error is ever raised on purpose; any bug inside the handler is logged and swallowed so
tracing can never break a run.

Span tree. LangChain reports a parent for every callback, including plumbing we don't want to
show (RunnableSequence, output parsers, LangGraph channel writes, a subgraph's own root chain).
Those are *aliased*: they get no span, and their children are re-parented to the nearest
recorded ancestor. What remains is: one ``run`` span (the supervisor graph), ``step`` spans for
graph nodes (nested for subgraphs), and ``llm`` / ``tool`` spans under the step that made them.
"""

import json
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal

from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.messages import BaseMessage
from langchain_core.outputs import LLMResult
from langgraph.errors import GraphBubbleUp

from app.db.base import utcnow
from app.observability.costs import ModelPrice, compute_cost

log = logging.getLogger(__name__)

SpanKind = Literal["run", "step", "llm", "tool"]
SpanSink = Callable[[dict[str, Any]], Awaitable[None]]
HIDDEN_TAG = "langsmith:hidden"
# Graph nodes that belong to the supervisor itself rather than a worker agent.
SUPERVISOR_NODES = {"planner", "supervisor", "finalize"}
# Graph nodes that report as another agent name (the memory nodes are one "memory" agent).
NODE_AGENTS = {"recall": "memory", "memorize": "memory"}


class BudgetExceededError(RuntimeError):
    def __init__(self, spent: Decimal, budget: Decimal) -> None:
        self.spent, self.budget = spent, budget
        super().__init__(f"Budget of ${budget:.4f} exceeded: spent ${spent:.6f}")


@dataclass(frozen=True)
class UsageEvent:
    span_id: str
    agent: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    cost_usd: Decimal
    priced: bool
    latency_ms: int
    total_cost_usd: Decimal
    total_prompt_tokens: int
    total_completion_tokens: int


UsageHook = Callable[[UsageEvent], Awaitable[None]]


def _preview(value: Any, limit: int) -> Any:
    """JSON-safe, size-limited copy of a callback payload for storage."""
    if isinstance(value, BaseMessage):
        value = {
            "role": value.type,
            "content": value.content,
            **({"tool_calls": value.tool_calls} if getattr(value, "tool_calls", None) else {}),
        }
    try:
        text = value if isinstance(value, str) else json.dumps(value, default=str)
    except (TypeError, ValueError):
        text = str(value)
    return text if len(text) <= limit else text[:limit] + f"… [{len(text) - limit} more chars]"


def _usage_from(response: LLMResult) -> tuple[int, int, str | None, Any]:
    """(prompt_tokens, completion_tokens, model_name, output) from an LLM result."""
    gen = response.generations[0][0] if response.generations and response.generations[0] else None
    message = getattr(gen, "message", None)
    usage = getattr(message, "usage_metadata", None) or {}
    prompt, completion = usage.get("input_tokens"), usage.get("output_tokens")
    llm_output = response.llm_output or {}
    if prompt is None:  # older providers report through llm_output
        token_usage = llm_output.get("token_usage") or llm_output.get("usage") or {}
        prompt = token_usage.get("prompt_tokens", token_usage.get("input_tokens", 0))
        completion = token_usage.get("completion_tokens", token_usage.get("output_tokens", 0))
    meta = getattr(message, "response_metadata", None) or {}
    model = meta.get("model_name") or meta.get("model") or llm_output.get("model_name")
    if message is not None:
        output: Any = message
    else:
        output = gen.text if gen else None
    return int(prompt or 0), int(completion or 0), model, output


class RunTracer(AsyncCallbackHandler):
    raise_error = True  # needed so BudgetExceededError reaches the graph

    def __init__(
        self,
        run_id: str,
        *,
        prices: dict[str, ModelPrice],
        budget_usd: Decimal | None = None,
        span_sink: SpanSink | None = None,
        on_usage: UsageHook | None = None,
        payload_chars: int = 4000,
        initial_cost_usd: Decimal = Decimal(0),
        initial_prompt_tokens: int = 0,
        initial_completion_tokens: int = 0,
        offset_ms: float = 0.0,
    ) -> None:
        """``initial_*`` and ``offset_ms`` let a run resumed after an approval keep one budget,
        one cost total and one timeline (offsets are ms since the run first started)."""
        self.run_id = run_id
        self.prices = prices
        self.budget_usd = budget_usd
        self._sink = span_sink
        self._on_usage = on_usage
        self._limit = payload_chars
        self._t0 = time.perf_counter()
        self._offset0 = offset_ms
        self._open: dict[str, dict[str, Any]] = {}
        self._meta: dict[str, tuple[SpanKind, str, str]] = {}  # span id -> (kind, name, agent)
        self._alias: dict[str, str | None] = {}  # hidden run id -> nearest recorded ancestor
        self.spans: list[dict[str, Any]] = []  # finished spans, in completion order
        self.cost_usd = initial_cost_usd
        self.prompt_tokens = initial_prompt_tokens
        self.completion_tokens = initial_completion_tokens
        self.llm_calls = 0
        self.exceeded = False

    # --- span bookkeeping ---------------------------------------------------------------------

    def _resolve(self, parent_run_id: uuid.UUID | None) -> str | None:
        if parent_run_id is None:
            return None
        pid = str(parent_run_id)
        return pid if pid in self._meta else self._alias.get(pid)

    def _start(
        self,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None,
        kind: SpanKind,
        name: str,
        payload: Any,
        metadata: dict[str, Any] | None,
        **extra: Any,
    ) -> None:
        sid, parent = str(run_id), self._resolve(parent_run_id)
        if kind == "run":
            agent = "supervisor"
        elif parent is None:
            agent = "unknown"
        else:
            p_kind, _, p_agent = self._meta[parent]
            if kind == "step" and p_kind == "run":  # top-level node: it *is* the agent
                agent = "supervisor" if name in SUPERVISOR_NODES else NODE_AGENTS.get(name, name)
            else:
                agent = p_agent
        self._meta[sid] = (kind, name, agent)
        md = metadata or {}
        self._open[sid] = {
            "span_id": sid,
            "parent_id": parent,
            "run_id": self.run_id,
            "kind": kind,
            "name": name,
            "agent": agent,
            "status": "running",
            "error": None,
            "start_time": utcnow(),
            "start_offset_ms": round(self._offset0 + (time.perf_counter() - self._t0) * 1000, 3),
            "_t": time.perf_counter(),
            "input": _preview(payload, self._limit),
            "output": None,
            "model": None,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "cost_usd": 0.0,
            "priced": None,
            "metadata": {
                k: md[k] for k in ("langgraph_node", "langgraph_step", "ls_provider") if k in md
            },
            **extra,
        }

    async def _end(
        self,
        run_id: uuid.UUID,
        *,
        output: Any = None,
        error: BaseException | None = None,
        **fields: Any,
    ) -> dict[str, Any] | None:
        span = self._open.pop(str(run_id), None)
        if span is None:
            return None
        span["latency_ms"] = round((time.perf_counter() - span.pop("_t")) * 1000, 3)
        span["end_time"] = utcnow()
        if error is not None:
            span["status"] = "interrupted" if isinstance(error, GraphBubbleUp) else "error"
            span["error"] = f"{type(error).__name__}: {error}"
        else:
            span["status"] = "ok"
            span["output"] = _preview(output, self._limit) if output is not None else None
        span.update(fields)
        self.spans.append(span)
        if self._sink is not None:
            try:
                await self._sink(dict(span))
            except Exception:  # a storage hiccup must never break the run
                log.warning("Could not store span %s", span["span_id"], exc_info=True)
        return span

    # --- chains (graphs and graph nodes) ------------------------------------------------------

    async def on_chain_start(
        self,
        serialized: dict[str, Any] | None,
        inputs: dict[str, Any] | Any,
        *,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        try:
            name = kwargs.get("name") or (serialized or {}).get("name") or "chain"
            md = metadata or {}
            if parent_run_id is None:
                self._start(run_id, None, "run", name, inputs, md)
                return
            parent = self._resolve(parent_run_id)
            is_node = md.get("langgraph_node") == name and HIDDEN_TAG not in (tags or [])
            # A subgraph's root chain shares its name with the node that invokes it: skip it.
            # (Only under a step: the supervisor *node* may share the root graph's name.)
            wraps_parent = parent is not None and self._meta[parent][:2] == ("step", name)
            if is_node and not wraps_parent:
                self._start(run_id, parent_run_id, "step", name, inputs, md)
            else:
                self._alias[str(run_id)] = parent
        except Exception:
            log.warning("Tracer failed on chain start", exc_info=True)

    async def on_chain_end(self, outputs: Any, *, run_id: uuid.UUID, **kwargs: Any) -> None:
        try:
            await self._end(run_id, output=outputs)
        except Exception:
            log.warning("Tracer failed on chain end", exc_info=True)

    async def on_chain_error(
        self, error: BaseException, *, run_id: uuid.UUID, **kwargs: Any
    ) -> None:
        try:
            await self._end(run_id, error=error)
        except Exception:
            log.warning("Tracer failed on chain error", exc_info=True)

    # --- LLM calls ----------------------------------------------------------------------------

    def _guard_budget(self) -> None:
        if self.exceeded:  # never start another paid call once over budget
            raise BudgetExceededError(self.cost_usd, self.budget_usd or Decimal(0))

    async def on_chat_model_start(
        self,
        serialized: dict[str, Any] | None,
        messages: list[list[BaseMessage]],
        *,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        self._guard_budget()
        try:
            params = kwargs.get("invocation_params") or {}
            md = metadata or {}
            model = params.get("model") or params.get("model_name") or md.get("ls_model_name")
            payload = [_preview(m, self._limit) for m in (messages[0] if messages else [])]
            name = kwargs.get("name") or (serialized or {}).get("name") or "chat_model"
            self._start(run_id, parent_run_id, "llm", name, payload, md, model=model)
        except Exception:
            log.warning("Tracer failed on chat model start", exc_info=True)

    async def on_llm_start(
        self,
        serialized: dict[str, Any] | None,
        prompts: list[str],
        *,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        self._guard_budget()
        try:
            params = kwargs.get("invocation_params") or {}
            model = params.get("model") or params.get("model_name")
            name = kwargs.get("name") or (serialized or {}).get("name") or "llm"
            self._start(run_id, parent_run_id, "llm", name, prompts, metadata, model=model)
        except Exception:
            log.warning("Tracer failed on llm start", exc_info=True)

    async def on_llm_end(self, response: LLMResult, *, run_id: uuid.UUID, **kwargs: Any) -> None:
        event: UsageEvent | None = None
        try:
            span = self._open.get(str(run_id))
            if span is None:
                return
            prompt, completion, reported_model, output = _usage_from(response)
            model = reported_model or span.get("model") or "unknown"
            cost = compute_cost(model, prompt, completion, self.prices)
            if not cost.priced:
                log.warning(
                    "No price for model %r; recording $0 (set MODEL_PRICE_OVERRIDES)", model
                )
            self.cost_usd += cost.usd
            self.prompt_tokens += prompt
            self.completion_tokens += completion
            self.llm_calls += 1
            done = await self._end(
                run_id,
                output=output,
                model=model,
                prompt_tokens=prompt,
                completion_tokens=completion,
                total_tokens=prompt + completion,
                cost_usd=float(cost.usd),
                priced=cost.priced,
            )
            assert done is not None
            event = UsageEvent(
                span_id=done["span_id"],
                agent=done["agent"],
                model=model,
                prompt_tokens=prompt,
                completion_tokens=completion,
                cost_usd=cost.usd,
                priced=cost.priced,
                latency_ms=round(done["latency_ms"]),
                total_cost_usd=self.cost_usd,
                total_prompt_tokens=self.prompt_tokens,
                total_completion_tokens=self.completion_tokens,
            )
            if self._on_usage is not None:
                await self._on_usage(event)
        except Exception:
            log.warning("Tracer failed on llm end", exc_info=True)

        if self.budget_usd is not None and self.cost_usd > self.budget_usd:
            self.exceeded = True
            raise BudgetExceededError(self.cost_usd, self.budget_usd)

    async def on_llm_error(self, error: BaseException, *, run_id: uuid.UUID, **kwargs: Any) -> None:
        try:
            await self._end(run_id, error=error)
        except Exception:
            log.warning("Tracer failed on llm error", exc_info=True)

    # --- tools --------------------------------------------------------------------------------

    async def on_tool_start(
        self,
        serialized: dict[str, Any] | None,
        input_str: str,
        *,
        run_id: uuid.UUID,
        parent_run_id: uuid.UUID | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        inputs: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        try:
            name = kwargs.get("name") or (serialized or {}).get("name") or "tool"
            self._start(run_id, parent_run_id, "tool", name, inputs or input_str, metadata)
        except Exception:
            log.warning("Tracer failed on tool start", exc_info=True)

    async def on_tool_end(self, output: Any, *, run_id: uuid.UUID, **kwargs: Any) -> None:
        try:
            await self._end(run_id, output=output)
        except Exception:
            log.warning("Tracer failed on tool end", exc_info=True)

    async def on_tool_error(
        self, error: BaseException, *, run_id: uuid.UUID, **kwargs: Any
    ) -> None:
        try:
            await self._end(run_id, error=error)
        except Exception:
            log.warning("Tracer failed on tool error", exc_info=True)

    # --- summary ------------------------------------------------------------------------------

    def totals(self) -> dict[str, Any]:
        return {
            "cost_usd": self.cost_usd,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "llm_calls": self.llm_calls,
        }
