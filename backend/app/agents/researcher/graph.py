"""Researcher agent: plan queries → web search → scrape → structured profile → markdown report."""

import asyncio
import itertools
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date
from typing import Any
from urllib.parse import urlparse

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.agents.researcher import prompts
from app.agents.researcher.report import render_markdown
from app.agents.researcher.schemas import CompanyProfile, ResearchPlan
from app.agents.researcher.state import ResearcherState

log = logging.getLogger(__name__)

NODE_ORDER = ["plan_queries", "web_search", "scrape_site", "write_profile", "render_report"]
MAX_SEARCH_RESULTS = 12
MAX_PAGES = 3
CONTEXT_CHARS_PER_PAGE = 4000


@dataclass
class ResearcherDeps:
    llm: BaseChatModel
    search_tool: BaseTool
    fetch_tool: BaseTool
    # Called with each successfully scraped page, e.g. to archive it in Mongo.
    on_page: Callable[[dict[str, Any]], Awaitable[None]] | None = None


def _domain(url: str) -> str:
    return (urlparse(url).hostname or "").removeprefix("www.")


def pick_urls_to_scrape(
    company: str, website: str | None, results: list[dict[str, Any]]
) -> list[str]:
    """Official site first (given, or a result whose domain contains the company name)."""
    key = "".join(ch for ch in company.lower() if ch.isalnum())
    urls: list[str] = []
    if website:
        urls.append(website)
    official = [r["url"] for r in results if key and key[:12] in _domain(r["url"]).replace("-", "")]
    others = [r["url"] for r in results if r["url"] not in official]
    for url in [*official, *others]:
        if len(urls) >= MAX_PAGES:
            break
        if url not in urls:
            urls.append(url)
    return urls


def build_researcher_graph(
    deps: ResearcherDeps, checkpointer: BaseCheckpointSaver[Any] | None = None
) -> CompiledStateGraph[Any, Any, Any, Any]:
    async def plan_queries(state: ResearcherState) -> dict[str, Any]:
        planner = deps.llm.with_structured_output(ResearchPlan)
        plan = await planner.ainvoke(
            [SystemMessage(prompts.PLAN_SYSTEM), HumanMessage(state["prompt"])]
        )
        assert isinstance(plan, ResearchPlan)
        return {"company": plan.company, "website": plan.website, "queries": plan.queries}

    async def web_search(state: ResearcherState) -> dict[str, Any]:
        batches = await asyncio.gather(
            *(deps.search_tool.ainvoke({"query": q}) for q in state["queries"]),
            return_exceptions=True,
        )
        seen: set[str] = set()
        results: list[dict[str, Any]] = []
        errors: list[BaseException] = []
        for batch in batches:
            if isinstance(batch, BaseException):
                errors.append(batch)
                continue
            for r in batch:
                if r["url"] not in seen:
                    seen.add(r["url"])
                    results.append(r)
        if errors and not results:
            raise RuntimeError(f"All web searches failed: {errors[0]}") from errors[0]
        return {"search_results": results[:MAX_SEARCH_RESULTS]}

    async def scrape_site(state: ResearcherState) -> dict[str, Any]:
        urls = pick_urls_to_scrape(
            state["company"], state.get("website"), state.get("search_results", [])
        )
        fetched = await asyncio.gather(
            *(deps.fetch_tool.ainvoke({"url": u}) for u in urls), return_exceptions=True
        )
        pages: list[dict[str, Any]] = []
        for url, page in zip(urls, fetched, strict=True):
            if isinstance(page, BaseException):
                log.info("Skipping %s: %s", url, page)
                continue
            pages.append(page)
            if deps.on_page:
                await deps.on_page(page)
        return {"pages": pages}

    async def write_profile(state: ResearcherState) -> dict[str, Any]:
        search_text = "\n".join(
            f"- [{r['title']}]({r['url']}): {r['content']}" for r in state.get("search_results", [])
        )
        pages_text = "\n\n".join(
            f"### {p.get('title') or p['url']}\nURL: {p['url']}\n"
            f"{p['text'][:CONTEXT_CHARS_PER_PAGE]}"
            for p in state.get("pages", [])
        )
        writer = deps.llm.with_structured_output(CompanyProfile)
        profile = await writer.ainvoke(
            [
                SystemMessage(prompts.PROFILE_SYSTEM.format(today=date.today().isoformat())),
                HumanMessage(
                    prompts.PROFILE_USER.format(
                        prompt=state["prompt"],
                        company=state["company"],
                        search_results=search_text or "(none)",
                        pages=pages_text or "(none)",
                    )
                ),
            ]
        )
        assert isinstance(profile, CompanyProfile)
        # Keep sources honest: only URLs we actually saw.
        seen = {r["url"] for r in state.get("search_results", [])} | {
            p["url"] for p in state.get("pages", [])
        }
        profile.sources = [s for s in profile.sources if s in seen] or sorted(seen)
        return {"profile": profile.model_dump()}

    async def render_report(state: ResearcherState) -> dict[str, Any]:
        profile = CompanyProfile.model_validate(state["profile"])
        return {"report_markdown": render_markdown(profile)}

    graph = StateGraph(ResearcherState)
    graph.add_node("plan_queries", plan_queries)
    graph.add_node("web_search", web_search)
    graph.add_node("scrape_site", scrape_site)
    graph.add_node("write_profile", write_profile)
    graph.add_node("render_report", render_report)
    graph.add_edge(START, NODE_ORDER[0])
    for a, b in itertools.pairwise(NODE_ORDER):
        graph.add_edge(a, b)
    graph.add_edge(NODE_ORDER[-1], END)
    return graph.compile(checkpointer=checkpointer, name="researcher")
