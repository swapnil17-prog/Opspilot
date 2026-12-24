"""Supervisor routing, plan normalisation, Critic revision loop, worker failures, doc analyst."""

from typing import Any

import pytest
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver

from app.agents.researcher.graph import ResearcherDeps
from app.agents.supervisor.graph import NoOutputError, SupervisorDeps, build_supervisor_graph
from app.agents.supervisor.plan import normalize_plan
from app.agents.supervisor.schemas import TaskPlan
from app.llm.demo import demo_fake_model
from app.llm.fake import FakeChatModel
from app.tools.scrape import fake_fetch_page
from tests.helpers import RFP_PAGES, critic_scores, make_deps, memory_retriever, scripted_llm

HERO = "Prepare me for a pitch to Acme Corp"
RFP_DOCS = [{"id": "rfp.pdf", "filename": "rfp.pdf"}]


async def run_graph(
    deps: SupervisorDeps, prompt: str = HERO, documents: list[dict[str, str]] | None = None
) -> tuple[dict[str, Any], list[str], list[dict[str, Any]]]:
    """Run to completion; return final state, top-level node order and custom (activity) events."""
    graph = build_supervisor_graph(deps, InMemorySaver())
    config = {"configurable": {"thread_id": "t"}, "recursion_limit": 60}
    nodes: list[str] = []
    activity: list[dict[str, Any]] = []
    async for mode, data in graph.astream(
        {"prompt": prompt, "documents": documents or []},
        config,
        stream_mode=["updates", "custom"],
    ):
        if mode == "updates":
            nodes.extend(data.keys())
        else:
            activity.append(data)
    return (await graph.aget_state(config)).values, nodes, activity


def workers(state: dict[str, Any]) -> list[str]:
    return [s["worker"] for s in state["plan"]]


# --- plan normalisation -------------------------------------------------------------------------


def _plan(*workers_: str) -> TaskPlan:
    return TaskPlan.model_validate({"steps": [{"title": w, "worker": w} for w in workers_]})


@pytest.mark.parametrize(
    ("raw", "has_docs", "expected"),
    [
        (("writer", "researcher"), False, ["researcher", "writer", "critic"]),  # order + critic
        (("researcher", "doc_analyst"), False, ["researcher"]),  # no docs → no doc analyst
        (("researcher",), True, ["researcher", "doc_analyst"]),  # docs → doc analyst added
        (("critic",), False, ["researcher"]),  # critic without writer is dropped; never empty
        (("researcher", "researcher", "writer"), False, ["researcher", "writer", "critic"]),
    ],
)
def test_normalize_plan(raw: tuple[str, ...], has_docs: bool, expected: list[str]) -> None:
    plan = normalize_plan(_plan(*raw), has_documents=has_docs)
    assert [s["worker"] for s in plan] == expected
    assert [s["id"] for s in plan] == [f"s{i}" for i in range(1, len(expected) + 1)]
    assert all(s["status"] == "pending" and s["attempts"] == 0 for s in plan)


# --- routing ------------------------------------------------------------------------------------


async def test_routing_is_recorded_in_state() -> None:
    llm = scripted_llm(Critique=critic_scores(5))
    retrieve = memory_retriever({"rfp.pdf": RFP_PAGES})
    state, nodes, activity = await run_graph(make_deps(llm, retrieve=retrieve), documents=RFP_DOCS)

    assert workers(state) == ["researcher", "doc_analyst", "writer", "critic"]
    assert all(s["status"] == "done" and s["summary"] for s in state["plan"])
    # The supervisor is the only router and its decisions are in state.
    assert [d["to"] for d in state["route_log"]] == [*workers(state), "finalize"]
    assert [d["step_id"] for d in state["route_log"][:4]] == ["s1", "s2", "s3", "s4"]
    assert nodes == [
        "planner",
        "supervisor", "researcher",
        "supervisor", "doc_analyst",
        "supervisor", "writer",
        "supervisor", "critic",
        "supervisor", "finalize",
    ]  # fmt: skip
    assert state["next_worker"] is None
    assert state["company"] == "Acme Corp"
    assert state["final_output"] == state["draft"]
    assert any(a["agent"] == "supervisor" and "Routing to" in a["message"] for a in activity)


async def test_pure_research_task_skips_writer() -> None:
    state, _, _ = await run_graph(make_deps(), prompt="Research Globex leadership")
    assert workers(state) == ["researcher"]
    assert state["final_output"].startswith("# Globex")
    assert "draft" not in state


# --- critic revision loop -----------------------------------------------------------------------


async def test_critic_accepts_first_draft() -> None:
    writer = demo_fake_model()
    state, nodes, _ = await run_graph(make_deps(scripted_llm(Critique=critic_scores(5)), writer))
    assert len(writer.calls) == 1
    assert nodes.count("writer") == 1
    assert state["revision_count"] == 0
    assert [c["decision"] for c in state["critiques"]] == ["accept"]
    assert state["critiques"][0]["overall"] == 5.0


async def test_critic_requests_one_revision_then_accepts() -> None:
    writer = demo_fake_model()
    state, nodes, _ = await run_graph(make_deps(scripted_llm(Critique=critic_scores(2, 5)), writer))

    assert nodes.count("writer") == 2 and nodes.count("critic") == 2
    assert state["draft_version"] == 2
    assert state["revision_count"] == 1
    assert [c["decision"] for c in state["critiques"]] == ["revise", "accept"]
    # The revision prompt carries the previous draft and the critic's feedback.
    revision_prompt = writer.calls[1][-1].content
    assert "Reviewer feedback" in revision_prompt and "Fix issue #1" in revision_prompt
    # The supervisor's routing explains why the writer runs again.
    writer_routes = [d for d in state["route_log"] if d["to"] == "writer"]
    assert "revision 1 of 2" in writer_routes[1]["reason"]


async def test_critic_loop_stops_after_max_revisions() -> None:
    writer = demo_fake_model()
    state, nodes, _ = await run_graph(make_deps(scripted_llm(Critique=critic_scores(1)), writer))

    assert len(writer.calls) == 3  # first draft + 2 revisions, never more
    assert nodes.count("critic") == 3
    assert state["revision_count"] == 2
    assert [c["decision"] for c in state["critiques"]] == [
        "revise",
        "revise",
        "accept_max_revisions",
    ]
    assert all(s["status"] == "done" for s in state["plan"])
    assert "revision limit reached" in state["plan"][-1]["summary"]
    assert state["final_output"] == state["draft"]


async def test_max_revisions_is_configurable() -> None:
    writer = demo_fake_model()
    state, _, _ = await run_graph(
        make_deps(scripted_llm(Critique=critic_scores(1)), writer, max_revisions=0)
    )
    assert len(writer.calls) == 1
    assert [c["decision"] for c in state["critiques"]] == ["accept_max_revisions"]


async def test_critic_pass_decision_is_computed_not_trusted() -> None:
    # Mixed scores averaging 3.8 fail the 4.0 threshold even though some criteria are 5.
    scores = {"relevance": 5, "evidence": 5, "specificity": 3, "structure": 3, "tone": 3}
    llm = scripted_llm(Critique={"scores": scores, "revisions": ["Be more specific"]})
    state, _, _ = await run_graph(make_deps(llm, max_revisions=1))
    assert state["critiques"][0]["overall"] == 3.8
    assert state["critiques"][0]["decision"] == "revise"


async def test_demo_fake_shows_a_revision() -> None:
    """The key-less demo (LLM_PROVIDER=fake) exercises one revision and then passes."""
    state, _, _ = await run_graph(make_deps())
    assert [c["decision"] for c in state["critiques"]] == ["revise", "accept"]
    assert "## Next steps" in state["final_output"]


# --- failures -----------------------------------------------------------------------------------


async def test_failed_worker_is_marked_and_run_continues() -> None:
    @tool("web_search")
    async def broken_search(query: str) -> list[dict[str, Any]]:
        """Always fails."""
        raise RuntimeError("search is down")

    deps = make_deps(scripted_llm(Critique=critic_scores(5)))
    deps.research = ResearcherDeps(
        llm=deps.llm, search_tool=broken_search, fetch_tool=fake_fetch_page
    )
    state, _, activity = await run_graph(deps)

    research_step = state["plan"][0]
    assert research_step["status"] == "failed"
    assert "search is down" in research_step["summary"]
    assert [s["status"] for s in state["plan"][1:]] == ["done", "done"]
    assert state["final_output"]  # the writer still produced a proposal
    assert any(a.get("level") == "error" for a in activity)


async def test_all_workers_failing_raises() -> None:
    @tool("web_search")
    async def broken_search(query: str) -> list[dict[str, Any]]:
        """Always fails."""
        raise RuntimeError("search is down")

    deps = make_deps()
    deps.research = ResearcherDeps(
        llm=deps.llm, search_tool=broken_search, fetch_tool=fake_fetch_page
    )
    with pytest.raises(NoOutputError, match="search is down"):
        await run_graph(deps, prompt="Research Globex")


# --- doc analyst --------------------------------------------------------------------------------


async def test_doc_analyst_answers_with_citations_from_retrieved_chunks() -> None:
    retrieve = memory_retriever({"rfp.pdf": RFP_PAGES, "other.pdf": ["Unrelated cafeteria menu."]})
    state, _, _ = await run_graph(
        make_deps(scripted_llm(Critique=critic_scores(5)), retrieve=retrieve), documents=RFP_DOCS
    )
    answers = {a["question"]: a for a in state["doc_findings"]["answers"]}
    budget = answers["What budget, pricing or commercial terms are mentioned?"]
    assert "250,000" in budget["answer"]
    assert budget["citations"][0]["filename"] == "rfp.pdf"
    assert budget["citations"][0]["page"] == 2
    # Retrieval is restricted to the task's documents.
    cited_files = {c["filename"] for a in answers.values() for c in a["citations"]}
    assert cited_files == {"rfp.pdf"}
    assert "rfp.pdf p.2" in state["doc_findings"]["markdown"]


async def test_doc_analyst_drops_hallucinated_citations() -> None:
    llm = scripted_llm(
        Critique=critic_scores(5),
        DocAnswers={
            "answers": [
                {"question": "Budget?", "answer": "EUR 250,000", "citations": ["C1", "C99"]},
            ]
        },
    )
    retrieve = memory_retriever({"rfp.pdf": RFP_PAGES})
    state, _, _ = await run_graph(make_deps(llm, retrieve=retrieve), documents=RFP_DOCS)
    (answer,) = state["doc_findings"]["answers"]
    assert len(answer["citations"]) == 1  # C99 was never shown to the model


async def test_fake_llm_text_callable() -> None:
    llm = FakeChatModel(respond=lambda msgs: f"echo {len(msgs)}")
    assert (await llm.ainvoke("hi")).content == "echo 1"
