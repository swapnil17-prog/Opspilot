"""Emailer: draft a follow-up email (LLM) → send it through the approval gate.

Two nodes on purpose: on resume LangGraph re-runs the interrupted node from its start, so the LLM
call lives in ``draft_email`` (already finished and checkpointed) and ``send_email`` contains only
the gate. The run pauses inside ``send_email`` until a human approves, edits or rejects.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, TypedDict

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import BaseTool
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.agents.approvals import run_gated_tool
from app.agents.emailer import prompts
from app.agents.emailer.schemas import EmailDraft
from app.agents.events import emit


@dataclass
class EmailerDeps:
    llm: BaseChatModel
    send_tool: BaseTool  # gated send_email
    sender_ready: Callable[[], Awaitable[bool]]


class EmailerState(TypedDict, total=False):
    prompt: str
    company: str | None
    proposal: str
    contacts: list[dict[str, Any]]
    action_items: list[dict[str, Any]]
    email_draft: dict[str, Any]
    outcome: dict[str, Any]
    decision: dict[str, Any]


def build_emailer_graph(deps: EmailerDeps) -> CompiledStateGraph[Any, Any, Any, Any]:
    async def draft_email(state: EmailerState) -> dict[str, Any]:
        contacts = state.get("contacts", [])
        actions = state.get("action_items", [])
        draft = await deps.llm.with_structured_output(EmailDraft).ainvoke(
            [
                SystemMessage(prompts.SYSTEM),
                HumanMessage(
                    prompts.USER.format(
                        prompt=state["prompt"],
                        company=state.get("company") or "unknown",
                        contacts="\n".join(f"- {c['name']} <{c['email']}>" for c in contacts)
                        or "(none)",
                        actions="\n".join(f"- {a['task']}" for a in actions) or "(none)",
                        proposal=state.get("proposal", "")[:4000],
                    )
                ),
            ]
        )
        assert isinstance(draft, EmailDraft)
        known = {c["email"].lower() for c in contacts}
        to = [a for a in draft.to if a.lower() in known]  # never a made-up recipient
        emit("emailer", f"Drafted email to {', '.join(to) or '(no recipient yet)'}")
        return {"email_draft": {"to": to, "subject": draft.subject, "body": draft.body}}

    async def send_email(state: EmailerState) -> dict[str, Any]:
        draft = state["email_draft"]
        ready = await deps.sender_ready()
        result = await run_gated_tool(
            deps.send_tool,
            draft,
            agent="emailer",
            title=f"Send email: {draft['subject']}",
            summary=f"To {', '.join(draft['to']) or '(add a recipient)'}",
            context={"company": state.get("company"), "sender_ready": ready},
        )
        decision = result.decision.model_dump() if result.decision else None
        status = {"executed": "sent", "rejected": "rejected", "failed": "failed"}[result.status]
        outcome = {
            "status": status,
            **result.args,
            "message_id": (result.output or {}).get("message_id") if result.output else None,
            "error": result.error,
            "action": decision["action"] if decision else None,
            "comment": decision["comment"] if decision else None,
        }
        emit(
            "emailer",
            {
                "sent": f"Email sent to {', '.join(result.args['to'])}",
                "rejected": "Email rejected by the reviewer; nothing was sent",
                "failed": f"Email not sent: {result.error}",
            }[status],
            **({"level": "error"} if status == "failed" else {}),
        )
        return {"outcome": outcome, "decision": decision or {}}

    graph = StateGraph(EmailerState)
    graph.add_node("draft_email", draft_email)
    graph.add_node("send_email", send_email)
    graph.add_edge(START, "draft_email")
    graph.add_edge("draft_email", "send_email")
    graph.add_edge("send_email", END)
    return graph.compile(name="emailer")
