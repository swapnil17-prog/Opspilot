"""Inbox analyst: search Gmail (read-only) for the company → extract action items → markdown."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, TypedDict

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import BaseTool
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.agents.events import emit
from app.agents.inbox_analyst import prompts
from app.agents.inbox_analyst.schemas import InboxFindings
from app.integrations.gmail import sender_address

OnThreads = Callable[[list[dict[str, Any]]], Awaitable[None]]


@dataclass
class InboxDeps:
    llm: BaseChatModel
    search_tool: BaseTool  # read-only search_gmail
    available: Callable[[], Awaitable[bool]]  # is Gmail (read) connected for this user?
    lookback_days: int = 180
    on_threads: OnThreads | None = None  # e.g. store parsed emails in Mongo


class InboxState(TypedDict, total=False):
    prompt: str
    company: str | None
    query: str
    threads: list[dict[str, Any]]
    findings: dict[str, Any]
    markdown: str


def _thread_text(threads: list[dict[str, Any]]) -> str:
    blocks = []
    for i, t in enumerate(threads, 1):
        msgs = "\n".join(
            f"From: {m['sender']}\nTo: {m['to']}\nDate: {m['date']}\n{m['body']}"
            for m in t["messages"]
        )
        blocks.append(f"[T{i}] Subject: {t['subject']}\n{msgs}")
    return "\n\n".join(blocks)


def render_findings(company: str | None, findings: dict[str, Any], n_threads: int) -> str:
    lines = [f"## Inbox: {company or 'this account'}", "", findings["summary"], ""]
    if findings["action_items"]:
        lines.append("### Action items")
        for a in findings["action_items"]:
            meta = ", ".join(x for x in (a.get("owner"), a.get("due") and f"due {a['due']}") if x)
            lines.append(f"- [ ] {a['task']}" + (f" ({meta})" if meta else ""))
        lines.append("")
    if findings["contacts"]:
        lines.append("### Contacts")
        for c in findings["contacts"]:
            lines.append(
                f"- {c['name']} <{c['email']}>" + (f", {c['role']}" if c.get("role") else "")
            )
        lines.append("")
    lines.append(f"_From {n_threads} email thread(s); Gmail was read with the read-only scope._")
    return "\n".join(lines)


def build_inbox_analyst_graph(deps: InboxDeps) -> CompiledStateGraph[Any, Any, Any, Any]:
    async def search_inbox(state: InboxState) -> dict[str, Any]:
        company = state.get("company")
        if not company:
            emit("inbox_analyst", "No company named in the task; skipping the inbox search")
            return {"query": "", "threads": []}
        query = f'"{company}" newer_than:{deps.lookback_days}d'
        threads = await deps.search_tool.ainvoke({"query": query})
        emit("inbox_analyst", f"Found {len(threads)} email thread(s) mentioning {company}")
        if threads and deps.on_threads is not None:
            await deps.on_threads(threads)
        return {"query": query, "threads": threads}

    async def extract(state: InboxState) -> dict[str, Any]:
        threads = state.get("threads", [])
        company = state.get("company")
        if not threads:
            findings = {
                "summary": f"No recent email threads mention {company or 'this company'}.",
                "action_items": [],
                "contacts": [],
            }
            return {"findings": findings, "markdown": render_findings(company, findings, 0)}
        result = await deps.llm.with_structured_output(InboxFindings).ainvoke(
            [
                SystemMessage(prompts.SYSTEM),
                HumanMessage(
                    prompts.USER.format(
                        company=company,
                        prompt=state["prompt"],
                        count=len(threads),
                        threads=_thread_text(threads),
                    )
                ),
            ]
        )
        assert isinstance(result, InboxFindings)
        findings = result.model_dump()
        # Keep only addresses that really appear in the emails (models invent plausible ones).
        seen = {
            sender_address(addr)[1]
            for t in threads
            for m in t["messages"]
            for field in ("sender", "to")
            for addr in m[field].split(",")
        }
        findings["contacts"] = [c for c in findings["contacts"] if c["email"].lower() in seen]
        emit(
            "inbox_analyst",
            f"{len(findings['action_items'])} action item(s), "
            f"{len(findings['contacts'])} contact(s)",
        )
        return {"findings": findings, "markdown": render_findings(company, findings, len(threads))}

    graph = StateGraph(InboxState)
    graph.add_node("search_inbox", search_inbox)
    graph.add_node("extract_actions", extract)
    graph.add_edge(START, "search_inbox")
    graph.add_edge("search_inbox", "extract_actions")
    graph.add_edge("extract_actions", END)
    return graph.compile(name="inbox_analyst")
