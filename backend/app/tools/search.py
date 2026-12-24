"""Web search tool (Tavily) plus a deterministic fake for tests and key-less demos."""

import re
from typing import Any

from langchain_core.tools import BaseTool, tool

from app.core.config import Settings
from app.tools.base import tag_tool


class ToolConfigError(RuntimeError):
    """A tool is enabled but its configuration (usually an API key) is missing."""


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower()) or "example"


def make_search_tool(settings: Settings) -> BaseTool:
    if settings.search_provider == "fake":
        return fake_web_search
    if not settings.tavily_api_key:
        raise ToolConfigError("TAVILY_API_KEY is not set (or set SEARCH_PROVIDER=fake for a demo)")

    from langchain_tavily import TavilySearch

    tavily = TavilySearch(
        max_results=settings.search_max_results,
        tavily_api_key=settings.tavily_api_key,
    )

    @tool("web_search")
    async def web_search(query: str) -> list[dict[str, Any]]:
        """Search the web. Returns a list of {title, url, content} results."""
        raw = await tavily.ainvoke({"query": query})
        if isinstance(raw, dict) and raw.get("error"):
            raise RuntimeError(f"Tavily error: {raw['error']}")
        results = raw.get("results", []) if isinstance(raw, dict) else []
        return [
            {"title": r.get("title", ""), "url": r.get("url", ""), "content": r.get("content", "")}
            for r in results
            if r.get("url")
        ]

    return tag_tool(web_search, requires_approval=False)


@tool("web_search")
async def fake_web_search(query: str) -> list[dict[str, Any]]:
    """Fake web search: returns canned results derived from the query (no network)."""
    words = [w for w in re.findall(r"[A-Za-z0-9]+", query) if w[0].isupper()]
    company = " ".join(words[:2]) or "Example Co"
    domain = f"https://www.{_slug(company)}.com"
    return [
        {
            "title": f"{company} — Official site",
            "url": domain,
            "content": f"{company} builds workflow software for mid-market manufacturers.",
        },
        {
            "title": f"{company} raises Series C to expand in Europe",
            "url": f"https://news.example.com/{_slug(company)}-series-c",
            "content": f"{company} announced a $40M Series C led by Example Ventures.",
        },
    ]


tag_tool(fake_web_search, requires_approval=False, fake=True)
