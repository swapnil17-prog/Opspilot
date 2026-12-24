from typing import Any

import pytest
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver

from app.agents.researcher.graph import (
    NODE_ORDER,
    ResearcherDeps,
    build_researcher_graph,
    pick_urls_to_scrape,
)
from app.agents.researcher.report import render_markdown
from app.agents.researcher.schemas import CompanyProfile, ResearchPlan
from app.llm.demo import demo_fake_model, guess_company
from app.llm.fake import FakeChatModel
from app.tools.scrape import fake_fetch_page
from app.tools.search import fake_web_search


async def _run(deps: ResearcherDeps, prompt: str) -> tuple[dict[str, Any], list[str]]:
    graph = build_researcher_graph(deps, InMemorySaver())
    config = {"configurable": {"thread_id": "t1"}}
    nodes: list[str] = []
    async for update in graph.astream({"prompt": prompt}, config, stream_mode="updates"):
        nodes.extend(update.keys())
    return (await graph.aget_state(config)).values, nodes


async def test_researcher_produces_markdown_report() -> None:
    pages: list[dict[str, Any]] = []

    async def on_page(page: dict[str, Any]) -> None:
        pages.append(page)

    deps = ResearcherDeps(
        llm=demo_fake_model(),
        search_tool=fake_web_search,
        fetch_tool=fake_fetch_page,
        on_page=on_page,
    )
    state, nodes = await _run(deps, "Prepare me for a pitch to Acme Corp")

    assert nodes == NODE_ORDER
    assert state["company"] == "Acme Corp"
    assert len(state["queries"]) == 3
    assert state["search_results"], "search results should be deduplicated, not empty"
    assert pages and pages[0]["url"] == "https://www.acmecorp.com"
    report = state["report_markdown"]
    assert report.startswith("# Acme Corp")
    for section in ("## Key people", "## Recent news", "## Talking points", "## Sources"):
        assert section in report
    assert "https://www.acmecorp.com" in report


async def test_sources_are_limited_to_urls_actually_seen() -> None:
    llm = FakeChatModel(
        structured={
            "ResearchPlan": {"company": "Acme", "website": None, "queries": ["Acme"]},
            "CompanyProfile": {
                "name": "Acme",
                "one_liner": "Makes anvils.",
                "sources": ["https://www.acme.com", "https://hallucinated.example.org"],
            },
        }
    )
    deps = ResearcherDeps(llm=llm, search_tool=fake_web_search, fetch_tool=fake_fetch_page)
    state, _ = await _run(deps, "Research Acme")
    assert state["profile"]["sources"] == ["https://www.acme.com"]


async def test_search_failure_fails_the_graph() -> None:
    @tool("web_search")
    async def broken_search(query: str) -> list[dict[str, Any]]:
        """Always fails."""
        raise RuntimeError("search is down")

    deps = ResearcherDeps(
        llm=demo_fake_model(), search_tool=broken_search, fetch_tool=fake_fetch_page
    )
    with pytest.raises(RuntimeError, match="All web searches failed"):
        await _run(deps, "Prepare me for a pitch to Acme Corp")


async def test_scrape_failures_are_skipped() -> None:
    @tool("fetch_page")
    async def broken_fetch(url: str) -> dict[str, Any]:
        """Always fails."""
        raise RuntimeError("blocked")

    deps = ResearcherDeps(
        llm=demo_fake_model(), search_tool=fake_web_search, fetch_tool=broken_fetch
    )
    state, _ = await _run(deps, "Prepare me for a pitch to Acme Corp")
    assert state["pages"] == []
    assert state["report_markdown"].startswith("# Acme Corp")


def test_pick_urls_prefers_official_site() -> None:
    results = [
        {"url": "https://news.example.com/acme"},
        {"url": "https://www.acme-corp.com/about"},
        {"url": "https://blog.example.com/x"},
        {"url": "https://other.example.com/y"},
    ]
    urls = pick_urls_to_scrape("Acme Corp", None, results)
    assert urls[0] == "https://www.acme-corp.com/about"
    assert len(urls) == 3
    assert pick_urls_to_scrape("Acme", "https://acme.io", results)[0] == "https://acme.io"


def test_render_markdown_handles_empty_profile() -> None:
    md = render_markdown(CompanyProfile(name="Acme", one_liner="Makes anvils."))
    assert md.startswith("# Acme\n")
    assert "_None found._" in md


async def test_fake_model_structured_output() -> None:
    llm = FakeChatModel(structured={"ResearchPlan": {"company": "X", "queries": ["x"]}})
    plan = await llm.with_structured_output(ResearchPlan).ainvoke("hi")
    assert plan == ResearchPlan(company="X", queries=["x"])
    assert (await llm.ainvoke("hello")).content == "OK"
    assert len(llm.calls) == 2


@pytest.mark.parametrize(
    ("prompt", "company"),
    [
        ("Prepare me for a pitch to Acme Corp", "Acme Corp"),
        ("I have a meeting with Globex next week.", "Globex"),
        ("Company: Initech\nmore", "Initech"),
        ("Draft a proposal responding to the attached RFP from Acme Corp", "Acme Corp"),
        ("hello", "Example Co"),
    ],
)
def test_guess_company(prompt: str, company: str) -> None:
    assert guess_company(prompt) == company
