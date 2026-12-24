"""RunTracer: span tree, LLM/tool coverage, cost totals, errors, robustness and budget aborts."""

import uuid
from decimal import Decimal
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, LLMResult
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver

from app.agents.researcher.graph import ResearcherDeps
from app.agents.supervisor.graph import SupervisorDeps, build_supervisor_graph
from app.llm.demo import demo_fake_model
from app.observability.costs import ModelPrice, price_table
from app.observability.tracing import BudgetExceededError, RunTracer, UsageEvent
from app.tools.scrape import fake_fetch_page
from tests.helpers import RFP_PAGES, critic_scores, make_deps, memory_retriever, scripted_llm

HERO = "Prepare me for a pitch to Acme Corp"
DOCS = [{"id": "rfp.pdf", "filename": "rfp.pdf"}]


async def traced_run(
    deps: SupervisorDeps, tracer: RunTracer, documents: list[dict[str, str]] | None = None
) -> dict[str, Any]:
    graph = build_supervisor_graph(deps, InMemorySaver())
    return await graph.ainvoke(
        {"prompt": HERO, "documents": documents or []},
        {"configurable": {"thread_id": "t"}, "callbacks": [tracer], "recursion_limit": 60},
    )


def tracer(**kw: Any) -> RunTracer:
    return RunTracer("run-1", prices=price_table(), **kw)


def by_id(t: RunTracer) -> dict[str, dict[str, Any]]:
    return {s["span_id"]: s for s in t.spans}


def ancestry(span: dict[str, Any], spans: dict[str, dict[str, Any]]) -> list[str]:
    """Names from the span up to the root, e.g. ['web_search', 'web_search', 'researcher', ...]."""
    names = []
    while span:
        names.append(f"{span['kind']}:{span['name']}")
        span = spans.get(span["parent_id"]) if span["parent_id"] else None
    return names


@pytest.fixture
async def full_trace() -> tuple[RunTracer, Any]:
    llm = scripted_llm(Critique=critic_scores(2, 5))  # one revision → writer and critic twice
    t = tracer()
    deps = make_deps(llm, retrieve=memory_retriever({"rfp.pdf": RFP_PAGES}))
    await traced_run(deps, t, DOCS)
    return t, llm


# --- tree shape -------------------------------------------------------------------------------


async def test_single_root_and_every_span_has_a_recorded_parent(full_trace: Any) -> None:
    t, _ = full_trace
    spans = by_id(t)
    roots = [s for s in t.spans if s["parent_id"] is None]
    assert len(roots) == 1 and roots[0]["kind"] == "run" and roots[0]["name"] == "supervisor"
    for s in t.spans:
        if s is not roots[0]:
            assert s["parent_id"] in spans, f"orphan span {s['kind']}:{s['name']}"
            parent = spans[s["parent_id"]]
            assert s["start_offset_ms"] >= parent["start_offset_ms"]
            assert s["start_offset_ms"] + s["latency_ms"] <= (
                parent["start_offset_ms"] + parent["latency_ms"] + 1
            )  # children finish inside their parent (1 ms tolerance)
    assert all(s["status"] == "ok" and s["run_id"] == "run-1" for s in t.spans)


async def test_nesting_through_subgraphs(full_trace: Any) -> None:
    t, _ = full_trace
    spans = by_id(t)
    web = next(s for s in t.spans if s["kind"] == "tool" and s["name"] == "web_search")
    assert ancestry(web, spans) == [
        "tool:web_search",
        "step:web_search",
        "step:researcher",  # the subgraph's own root chain is folded into its node
        "run:supervisor",
    ]
    search_docs = next(s for s in t.spans if s["name"] == "search_documents")
    assert ancestry(search_docs, spans)[1:] == [
        "step:retrieve",
        "step:doc_analyst",
        "run:supervisor",
    ]
    writer_llm = next(
        s for s in t.spans if s["kind"] == "llm" and spans[s["parent_id"]]["name"] == "writer"
    )
    assert ancestry(writer_llm, spans) == ["llm:FakeChatModel", "step:writer", "run:supervisor"]


async def test_plumbing_chains_are_not_spans(full_trace: Any) -> None:
    t, _ = full_trace
    names = {s["name"] for s in t.spans}
    assert not names & {"RunnableSequence", "PydanticToolsParser", "ChannelWrite", "RunnableLambda"}
    assert {s["kind"] for s in t.spans} == {"run", "step", "llm", "tool"}


async def test_agent_attribution(full_trace: Any) -> None:
    t, _ = full_trace
    spans = by_id(t)
    for s in t.spans:
        if s["kind"] == "llm":
            top = s
            while spans[top["parent_id"]]["kind"] != "run":
                top = spans[top["parent_id"]]
            expected = "supervisor" if top["name"] in {"planner", "finalize"} else top["name"]
            assert s["agent"] == expected
    llm_agents = [s["agent"] for s in t.spans if s["kind"] == "llm"]
    assert sorted(set(llm_agents)) == [
        "critic",
        "doc_analyst",
        "researcher",
        "supervisor",
        "writer",
    ]


# --- coverage: every LLM and tool call is a span ---------------------------------------------


async def test_every_llm_call_has_a_priced_span(full_trace: Any) -> None:
    t, llm = full_trace
    llm_spans = [s for s in t.spans if s["kind"] == "llm"]
    # planner, plan_queries, write_profile, draft_questions, answer, writer x2, critic x2
    assert len(llm_spans) == len(llm.calls) == t.llm_calls == 9
    for s in llm_spans:
        assert s["model"] == "fake-demo" and s["priced"] is True
        assert s["prompt_tokens"] > 0 and s["completion_tokens"] > 0
        expected = (s["prompt_tokens"] * 1 + s["completion_tokens"] * 2) / 1_000_000  # $1/$2 per M
        assert s["cost_usd"] == pytest.approx(expected, abs=1e-8)
        assert s["input"] and s["output"]


async def test_every_tool_call_has_a_span(full_trace: Any) -> None:
    t, _ = full_trace
    tools = [s["name"] for s in t.spans if s["kind"] == "tool"]
    assert tools.count("web_search") == 3  # one per planned query
    assert tools.count("fetch_page") == 2
    assert tools.count("search_documents") == 3  # one per doc-analyst question


async def test_totals_equal_sum_of_spans(full_trace: Any) -> None:
    t, _ = full_trace
    llm_spans = [s for s in t.spans if s["kind"] == "llm"]
    assert t.cost_usd == sum((Decimal(str(s["cost_usd"])) for s in llm_spans), Decimal(0))
    assert t.prompt_tokens == sum(s["prompt_tokens"] for s in llm_spans)
    assert t.completion_tokens == sum(s["completion_tokens"] for s in llm_spans)
    assert t.cost_usd > 0


# --- errors and robustness -------------------------------------------------------------------


async def test_failing_tool_produces_error_span() -> None:
    @tool("web_search")
    async def broken(query: str) -> list[dict[str, Any]]:
        """Always fails."""
        raise RuntimeError("search is down")

    t = tracer()
    deps = make_deps(scripted_llm(Critique=critic_scores(5)))
    deps.research = ResearcherDeps(llm=deps.llm, search_tool=broken, fetch_tool=fake_fetch_page)
    await traced_run(deps, t)

    errors = [s for s in t.spans if s["status"] == "error"]
    tool_errors = [s for s in errors if s["kind"] == "tool"]
    assert len(tool_errors) == 3 and "search is down" in tool_errors[0]["error"]
    # The node that raised is an error span; the run itself recovered (worker guard).
    assert any(s["kind"] == "step" and s["name"] == "web_search" for s in errors)
    assert next(s for s in t.spans if s["kind"] == "run")["status"] == "ok"


async def test_span_sink_failure_never_breaks_the_run() -> None:
    async def broken_sink(span: dict[str, Any]) -> None:
        raise ConnectionError("mongo is down")

    t = tracer(span_sink=broken_sink)
    result = await traced_run(make_deps(scripted_llm(Critique=critic_scores(5))), t)
    assert result["final_output"]
    assert len(t.spans) > 10  # still collected in memory


async def test_sink_and_usage_hook_receive_everything() -> None:
    stored: list[dict[str, Any]] = []
    usage: list[UsageEvent] = []

    async def sink(span: dict[str, Any]) -> None:
        stored.append(span)

    async def on_usage(e: UsageEvent) -> None:
        usage.append(e)

    t = tracer(span_sink=sink, on_usage=on_usage)
    await traced_run(make_deps(scripted_llm(Critique=critic_scores(5))), t)
    assert [s["span_id"] for s in stored] == [s["span_id"] for s in t.spans]
    assert len(usage) == t.llm_calls
    running = Decimal(0)
    for e in usage:  # running totals are cumulative
        running += e.cost_usd
        assert e.total_cost_usd == running
    assert usage[-1].total_cost_usd == t.cost_usd


async def test_unpriced_model_is_recorded_at_zero() -> None:
    llm = demo_fake_model()
    llm.model_name = "some-new-model"
    t = tracer()
    await traced_run(make_deps(llm), t)
    llm_spans = [s for s in t.spans if s["kind"] == "llm"]
    assert all(s["priced"] is False and s["cost_usd"] == 0 for s in llm_spans)
    assert t.cost_usd == 0 and t.prompt_tokens > 0


async def test_callback_handles_manual_events_and_legacy_token_usage() -> None:
    """Drive the handler directly: hidden chains are re-parented; llm_output token_usage works."""
    t = RunTracer("r", prices={"old-model": ModelPrice(input=Decimal(1), output=Decimal(1))})
    root, hidden, node, call = (uuid.uuid4() for _ in range(4))
    await t.on_chain_start({}, {}, run_id=root, name="graph")
    await t.on_chain_start({}, {}, run_id=hidden, parent_run_id=root, name="RunnableSequence")
    await t.on_chain_start(
        {}, {}, run_id=node, parent_run_id=hidden, name="n", metadata={"langgraph_node": "n"}
    )
    await t.on_llm_start({}, ["hi"], run_id=call, parent_run_id=node, invocation_params={})
    result = LLMResult(
        generations=[[ChatGeneration(message=AIMessage(content="yo"))]],
        llm_output={
            "token_usage": {"prompt_tokens": 500_000, "completion_tokens": 500_000},
            "model_name": "old-model",
        },
    )
    await t.on_llm_end(result, run_id=call)
    for rid in (node, hidden, root):
        await t.on_chain_end({}, run_id=rid)

    spans = by_id(t)
    llm_span = spans[str(call)]
    assert spans[str(node)]["parent_id"] == str(root)  # RunnableSequence skipped
    assert llm_span["parent_id"] == str(node)
    assert (llm_span["prompt_tokens"], llm_span["completion_tokens"]) == (500_000, 500_000)
    assert llm_span["model"] == "old-model" and t.cost_usd == Decimal("1.00000000")
    assert str(hidden) not in spans


# --- budget -----------------------------------------------------------------------------------


async def test_budget_exceeded_stops_the_run_and_blocks_further_calls() -> None:
    llm = scripted_llm(Critique=critic_scores(5))
    t = tracer(budget_usd=Decimal("0.00000001"))  # the very first call exceeds it
    with pytest.raises(BudgetExceededError) as info:
        await traced_run(make_deps(llm), t)
    assert len(llm.calls) == 1 == t.llm_calls  # nothing was called after the overrun
    assert t.exceeded and info.value.spent == t.cost_usd > info.value.budget
    run_span = next(s for s in t.spans if s["kind"] == "run")
    assert run_span["status"] == "error" and "Budget" in run_span["error"]


async def test_budget_stops_mid_run_after_crossing_threshold() -> None:
    # Price the first three calls with an unlimited run, then allow ~2.5 of them.
    probe = tracer()
    await traced_run(make_deps(scripted_llm(Critique=critic_scores(5))), probe)
    costs = [Decimal(str(s["cost_usd"])) for s in probe.spans if s["kind"] == "llm"]
    budget = costs[0] + costs[1] + costs[2] / 2

    llm = scripted_llm(Critique=critic_scores(5))
    t = tracer(budget_usd=budget)
    with pytest.raises(BudgetExceededError):
        await traced_run(make_deps(llm), t)
    assert len(llm.calls) == 3  # the 3rd call crossed the line; no 4th call was made
    assert t.cost_usd == costs[0] + costs[1] + costs[2]


async def test_budget_error_is_not_swallowed_by_worker_guard() -> None:
    """Workers turn ordinary exceptions into failed steps; a budget stop must end the run."""
    llm = scripted_llm(Critique=critic_scores(5))
    t = tracer(budget_usd=Decimal("0.0004"))  # planner fits, the researcher's LLM call doesn't
    with pytest.raises(BudgetExceededError):
        await traced_run(make_deps(llm), t)
    assert t.llm_calls == 2
