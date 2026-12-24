from typing import Any, TypedDict


class ResearcherState(TypedDict, total=False):
    # input
    prompt: str
    # plan_queries
    company: str
    website: str | None
    queries: list[str]
    # web_search: [{title, url, content}]
    search_results: list[dict[str, Any]]
    # scrape_site: [{url, title, text}]
    pages: list[dict[str, Any]]
    # write_profile: CompanyProfile.model_dump()
    profile: dict[str, Any]
    # render_report
    report_markdown: str
