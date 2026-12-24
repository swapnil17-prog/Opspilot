"""Stand-ins that serve a fixture's data in place of the web, the mailbox and memory.

An eval run uses the real graph, prompts, models, approval gate and database, but these are its
only contact with the outside: nothing is searched, fetched or delivered for real.
"""

import re
import uuid
from typing import Any

from langchain_core.tools import BaseTool, tool

from app.evals.schemas import Fixture
from app.integrations.gmail import EmailMessage, EmailThread
from app.tools.base import tag_tool

MAX_RESULTS = 5
SNIPPET_CHARS = 300


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]{3,}", text.lower()))


def fixture_search_tool(fixture: Fixture) -> BaseTool:
    @tool("web_search")
    async def web_search(query: str) -> list[dict[str, Any]]:
        """Search the web. Returns a list of {title, url, content} results."""
        wanted = _words(query)
        ranked = sorted(
            fixture.web, key=lambda p: len(wanted & _words(f"{p.title} {p.text}")), reverse=True
        )
        return [
            {"title": p.title, "url": p.url, "content": " ".join(p.text.split())[:SNIPPET_CHARS]}
            for p in ranked[:MAX_RESULTS]
        ]

    return tag_tool(web_search, requires_approval=False, fake=True)


def fixture_fetch_tool(fixture: Fixture) -> BaseTool:
    pages = {p.url.rstrip("/"): p for p in fixture.web}

    @tool("fetch_page")
    async def fetch_page(url: str) -> dict[str, Any]:
        """Fetch a public web page and return {url, title, text}."""
        page = pages.get(url.rstrip("/"))
        if page is None:
            raise RuntimeError(f"404 Not Found: {url}")
        return {"url": page.url, "title": page.title, "text": " ".join(page.text.split())}

    return tag_tool(fetch_page, requires_approval=False, fake=True)


class FixtureMailbox:
    """The fixture's inbox, plus a sender that delivers to nobody."""

    def __init__(self, fixture: Fixture) -> None:
        self._mails = fixture.inbox or []

    async def search_threads(self, query: str, max_threads: int) -> list[EmailThread]:
        out = []
        for i, m in enumerate(self._mails[:max_threads], 1):
            body = m.body.strip()
            message = EmailMessage(
                id=f"m{i}",
                thread_id=f"t{i}",
                sender=m.sender,
                to="you@seller.example",
                date=m.date,
                subject=m.subject,
                snippet=body[:100],
                body=body,
            )
            out.append(EmailThread(id=f"t{i}", subject=m.subject, messages=[message]))
        return out

    async def is_ready(self) -> bool:
        return True

    async def send(self, to: list[str], subject: str, body: str) -> str:
        return f"sandbox-{uuid.uuid4().hex[:12]}"


def fixture_mailbox(fixture: Fixture) -> FixtureMailbox | None:
    return None if fixture.inbox is None else FixtureMailbox(fixture)


def fixture_memories(fixture: Fixture, company: str) -> list[dict[str, Any]]:
    return [
        {
            "id": f"fixture-{i}",
            "company": company,
            "fact": fact,
            "category": "other",
            "source_run_id": None,
            "created_at": "2026-11-01T00:00:00+00:00",
            "recall_count": 1,
        }
        for i, fact in enumerate(fixture.memories, 1)
    ]
