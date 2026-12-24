"""Human-readable step summaries (and compact stored output) for each Researcher node."""

from typing import Any


def summarize_node(name: str, result: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
    match name:
        case "plan_queries":
            queries = result.get("queries", [])
            return (
                f"Planned {len(queries)} searches for {result.get('company', 'the company')}",
                {
                    "company": result.get("company"),
                    "website": result.get("website"),
                    "queries": queries,
                },
            )
        case "web_search":
            hits = result.get("search_results", [])
            return (
                f"Found {len(hits)} unique results",
                {"results": [{"title": h.get("title"), "url": h.get("url")} for h in hits]},
            )
        case "scrape_site":
            pages = result.get("pages", [])
            return (
                f"Read {len(pages)} pages",
                {"pages": [{"title": p.get("title"), "url": p.get("url")} for p in pages]},
            )
        case "write_profile":
            profile = result.get("profile", {})
            return (f"Built profile from {len(profile.get('sources', []))} sources", None)
        case "render_report":
            return (f"Report ready ({len(result.get('report_markdown', ''))} characters)", None)
        case _:
            return (f"{name} finished", None)
