"""Supervisor graph: plan → (route → worker)* → finalize.

The supervisor node is the only router. It reads ``plan`` (a checklist in graph state), picks the
first pending step, marks it running and hands off with ``Command(goto=worker)``. Every worker
returns to the supervisor. The Critic never routes: it re-opens the writer/critic steps in the plan
when it wants a revision, so the whole control flow stays visible in state.
"""

import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from statistics import mean
from typing import Any, Literal

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.errors import GraphBubbleUp
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command

from app.agents.doc_analyst.graph import DocAnalystDeps, Retrieve, build_doc_analyst_graph
from app.agents.emailer.graph import EmailerDeps, build_emailer_graph
from app.agents.events import emit
from app.agents.inbox_analyst.graph import InboxDeps, build_inbox_analyst_graph
from app.agents.memory.nodes import (
    MemoryDeps,
    make_memorize_node,
    make_recall_node,
    render_memories,
)
from app.agents.researcher.graph import ResearcherDeps, build_researcher_graph
from app.agents.supervisor import prompts
from app.agents.supervisor.plan import normalize_plan, update_step
from app.agents.supervisor.schemas import Critique, TaskPlan
from app.agents.supervisor.state import RouteDecision, SupervisorState
from app.observability.tracing import BudgetExceededError

log = logging.getLogger(__name__)

WORKERS = ("researcher", "inbox_analyst", "doc_analyst", "writer", "critic", "emailer")
NodeFn = Callable[[SupervisorState], Awaitable[dict[str, Any]]]


class NoOutputError(RuntimeError):
    """Every worker failed, so there is nothing to return."""


@dataclass
class SupervisorDeps:
    llm: BaseChatModel  # planner, doc analyst, critic (and the researcher, via ``research``)
    writer_llm: BaseChatModel
    research: ResearcherDeps
    retrieve: Retrieve
    rag_top_k: int = 4
    critic_pass_score: float = 4.0
    max_revisions: int = 2
    inbox: InboxDeps | None = None  # None: no Gmail provider configured
    emailer: EmailerDeps | None = None  # None: the run can never send email
    doc_llm: BaseChatModel | None = None  # defaults to ``llm``
    critic_llm: BaseChatModel | None = None  # defaults to ``llm``
    memory: MemoryDeps | None = None  # None: no long-term memory
    memory_top_k: int = 8
    models: dict[str, Any] = field(default_factory=dict)  # router decisions, recorded in state


def _guarded(worker: str, fn: NodeFn) -> NodeFn:
    """A failing worker marks its plan step failed instead of killing the run."""

    async def node(state: SupervisorState) -> dict[str, Any]:
        try:
            return await fn(state)
        # Interrupts (Phase 4 approvals) and budget aborts must stop the run, not just this step.
        except (GraphBubbleUp, BudgetExceededError):
            raise
        except Exception as exc:
            log.warning("Worker %s failed", worker, exc_info=True)
            message = f"{type(exc).__name__}: {exc}"
            emit(worker, f"Failed: {message}", level="error")
            return {"plan": update_step(state["plan"], worker, "failed", message)}

    node.__name__ = worker
    return node


def _evidence(state: SupervisorState) -> tuple[str, str, str]:
    research = state.get("research", {}).get("report_markdown") or "(no research available)"
    findings = state.get("doc_findings", {}).get("markdown") or "(no documents attached)"
    inbox = state.get("inbox", {}).get("markdown") or "(inbox not checked)"
    return research, findings, inbox


def build_supervisor_graph(
    deps: SupervisorDeps, checkpointer: BaseCheckpointSaver[Any] | None = None
) -> CompiledStateGraph[Any, Any, Any, Any]:
    research_graph = build_researcher_graph(deps.research)  # subgraph: inherits checkpointer
    doc_graph = build_doc_analyst_graph(
        DocAnalystDeps(llm=deps.doc_llm or deps.llm, retrieve=deps.retrieve, top_k=deps.rag_top_k)
    )
    inbox_graph = build_inbox_analyst_graph(deps.inbox) if deps.inbox else None
    email_graph = build_emailer_graph(deps.emailer) if deps.emailer else None

    async def planner(state: SupervisorState) -> dict[str, Any]:
        docs = state.get("documents", [])
        doc_list = ", ".join(d["filename"] for d in docs) or "none"
        gmail = deps.inbox is not None and await deps.inbox.available()
        raw = await deps.llm.with_structured_output(TaskPlan).ainvoke(
            [
                SystemMessage(prompts.PLANNER_SYSTEM),
                HumanMessage(
                    prompts.PLANNER_USER.format(
                        prompt=state["prompt"], documents=doc_list, gmail="yes" if gmail else "no"
                    )
                ),
            ]
        )
        assert isinstance(raw, TaskPlan)
        plan = normalize_plan(
            raw,
            has_documents=bool(docs),
            gmail_connected=gmail,
            can_email=email_graph is not None,
        )
        emit("supervisor", "Plan: " + " → ".join(s["title"] for s in plan))
        for agent, m in deps.models.items():
            if m.get("fallback"):
                emit(
                    "supervisor",
                    f"{agent} uses {m['provider']}:{m['model']} (fallback: "
                    + "; ".join(m.get("skipped", []))
                    + ")",
                )
        return {
            "models": deps.models,
            "plan": plan,
            "company": raw.company,
            "document_ids": [d["id"] for d in docs],
            "gmail_connected": gmail,
            "revision_count": 0,
            "draft_version": 0,
        }

    def supervisor(
        state: SupervisorState,
    ) -> Command[
        Literal[
            "researcher", "inbox_analyst", "doc_analyst", "writer", "critic", "emailer", "finalize"
        ]
    ]:
        plan = state["plan"]
        step = next((s for s in plan if s["status"] == "pending"), None)
        if step is None:
            decision: RouteDecision = {
                "to": "finalize",
                "step_id": None,
                "reason": "All plan steps are finished",
            }
            emit("supervisor", "All steps finished; assembling the result")
            return Command(
                goto="finalize", update={"next_worker": "finalize", "route_log": [decision]}
            )

        reason = f"Next pending step: {step['title']}"
        critiques = state.get("critiques", [])
        if step["worker"] == "writer" and critiques and critiques[-1]["decision"] == "revise":
            last = critiques[-1]
            reason = (
                f"Critic scored v{last['version']} {last['overall']}/5; "
                f"revision {state.get('revision_count', 0)} of {deps.max_revisions}"
            )
        decision = {"to": step["worker"], "step_id": step["id"], "reason": reason}
        emit("supervisor", f"Routing to {step['worker']}: {reason}")
        return Command(
            goto=step["worker"],
            update={
                "plan": update_step(plan, step["worker"], "running", attempt=True),
                "next_worker": step["worker"],
                "route_log": [decision],
            },
        )

    async def researcher(state: SupervisorState) -> dict[str, Any]:
        result = await research_graph.ainvoke({"prompt": state["prompt"]})
        profile = result.get("profile", {})
        company = state.get("company") or result.get("company")
        summary = f"Profile of {company} from {len(profile.get('sources', []))} sources"
        return {
            "company": company,
            "research": {
                "company": result.get("company"),
                "profile": profile,
                "report_markdown": result.get("report_markdown"),
            },
            "plan": update_step(state["plan"], "researcher", "done", summary),
        }

    async def inbox_analyst(state: SupervisorState) -> dict[str, Any]:
        if inbox_graph is None:
            return {"plan": update_step(state["plan"], "inbox_analyst", "skipped", "No Gmail")}
        result = await inbox_graph.ainvoke(
            {"prompt": state["prompt"], "company": state.get("company")}
        )
        findings = result.get("findings", {})
        n = len(result.get("threads", []))
        summary = f"{n} thread(s), {len(findings.get('action_items', []))} action item(s)"
        return {
            "inbox": {
                "query": result.get("query"),
                "thread_count": n,
                "findings": findings,
                "markdown": result.get("markdown", ""),
            },
            "plan": update_step(state["plan"], "inbox_analyst", "done", summary),
        }

    async def emailer(state: SupervisorState) -> dict[str, Any]:
        # Re-runs from the top when the run resumes after an approval; the subgraph then
        # continues from its checkpoint (the draft is not written again).
        if email_graph is None or not state.get("draft"):
            return {"plan": update_step(state["plan"], "emailer", "skipped", "Nothing to send")}
        findings = state.get("inbox", {}).get("findings", {})
        result = await email_graph.ainvoke(
            {
                "prompt": state["prompt"],
                "company": state.get("company"),
                "proposal": state["draft"],
                "contacts": findings.get("contacts", []),
                "action_items": findings.get("action_items", []),
            }
        )
        outcome = result["outcome"]
        summary = {
            "sent": f"Sent to {', '.join(outcome['to'])}"
            + (" (edited by you)" if outcome.get("action") == "edit" else ""),
            "rejected": "You rejected the email; nothing was sent",
            "failed": f"Not sent: {outcome.get('error')}",
        }[outcome["status"]]
        status = "failed" if outcome["status"] == "failed" else "done"
        return {
            "email": outcome,
            "approvals": [result["decision"]] if result.get("decision") else [],
            "plan": update_step(state["plan"], "emailer", status, summary),
        }

    async def doc_analyst(state: SupervisorState) -> dict[str, Any]:
        result = await doc_graph.ainvoke(
            {
                "prompt": state["prompt"],
                "company": state.get("company"),
                "document_ids": state.get("document_ids", []),
            }
        )
        answers = result.get("answers", [])
        cited = sum(1 for a in answers if a["citations"])
        return {
            "doc_findings": {
                "questions": result.get("questions", []),
                "answers": answers,
                "markdown": result.get("markdown", ""),
            },
            "plan": update_step(
                state["plan"],
                "doc_analyst",
                "done",
                f"Answered {len(answers)} questions, {cited} with citations",
            ),
        }

    async def writer(state: SupervisorState) -> dict[str, Any]:
        research, findings, inbox = _evidence(state)
        user = prompts.WRITER_USER.format(
            prompt=state["prompt"],
            company=state.get("company") or "unknown",
            research=research,
            findings=findings,
            inbox=inbox,
            memory=render_memories(state.get("memories") or []) or "(nothing remembered yet)",
        )
        critiques = state.get("critiques", [])
        if state.get("draft") and critiques and critiques[-1]["decision"] == "revise":
            last = critiques[-1]
            feedback = "\n".join(f"- {r}" for r in last["revisions"]) or "- Improve overall quality"
            user += prompts.WRITER_REVISION.format(
                version=state.get("draft_version", 1), draft=state["draft"], feedback=feedback
            )
        message = await deps.writer_llm.ainvoke(
            [SystemMessage(prompts.WRITER_SYSTEM), HumanMessage(user)]
        )
        draft = message.text.strip()
        if not draft:
            raise RuntimeError("Writer returned an empty draft")
        version = state.get("draft_version", 0) + 1
        words = len(draft.split())
        emit("writer", f"Wrote draft v{version} ({words} words)")
        return {
            "draft": draft,
            "draft_version": version,
            "plan": update_step(
                state["plan"], "writer", "done", f"Draft v{version}, {words} words"
            ),
        }

    async def critic(state: SupervisorState) -> dict[str, Any]:
        plan = state["plan"]
        if not state.get("draft"):
            return {"plan": update_step(plan, "critic", "skipped", "No draft to review")}
        research, findings, inbox = _evidence(state)
        version = state.get("draft_version", 1)
        memory = render_memories(state.get("memories") or [])
        if memory:
            inbox += "\n\n## Remembered from earlier runs\n" + memory
        critique = (
            await (deps.critic_llm or deps.llm)
            .with_structured_output(Critique)
            .ainvoke(
                [
                    SystemMessage(prompts.CRITIC_SYSTEM),
                    HumanMessage(
                        prompts.CRITIC_USER.format(
                            prompt=state["prompt"],
                            company=state.get("company") or "unknown",
                            evidence=f"{research}\n\n{findings}\n\n{inbox}",
                            version=version,
                            draft=state["draft"],
                        )
                    ),
                ]
            )
        )
        assert isinstance(critique, Critique)
        scores = critique.scores.model_dump()
        overall = round(mean(scores.values()), 2)
        revisions_done = state.get("revision_count", 0)
        # The pass/fail decision is computed, never taken from the model.
        if overall >= deps.critic_pass_score:
            decision, summary = "accept", f"v{version} scored {overall}/5: accepted"
        elif revisions_done < deps.max_revisions:
            decision, summary = "revise", f"v{version} scored {overall}/5: revision requested"
        else:
            decision = "accept_max_revisions"
            summary = f"v{version} scored {overall}/5: revision limit reached, keeping it"

        record = {
            "version": version,
            "scores": scores,
            "overall": overall,
            "passed": overall >= deps.critic_pass_score,
            "decision": decision,
            "strengths": critique.strengths,
            "revisions": critique.revisions,
        }
        emit("critic", summary, scores=scores)
        if decision == "revise":
            plan = update_step(plan, "writer", "pending", f"Revising after v{version} review")
            plan = update_step(plan, "critic", "pending", summary)
            return {"plan": plan, "critiques": [record], "revision_count": revisions_done + 1}
        return {"plan": update_step(plan, "critic", "done", summary), "critiques": [record]}

    async def finalize(state: SupervisorState) -> dict[str, Any]:
        if state.get("draft"):
            final = state["draft"]
        else:
            parts = [
                state.get("research", {}).get("report_markdown"),
                state.get("doc_findings", {}).get("markdown"),
            ]
            final = "\n\n".join(p for p in parts if p)
        if not final:
            failures = [
                f"{s['title']}: {s['summary']}" for s in state["plan"] if s["status"] == "failed"
            ]
            raise NoOutputError("No worker produced output. " + "; ".join(failures))
        if memories := state.get("memories"):
            # Show, in the deliverable, which remembered facts were available to the agents.
            final += (
                f"\n\n## From earlier runs\n_What OpsPilot remembered about "
                f"{state.get('company')} before this run (verify before relying on it):_\n\n"
                + render_memories(memories)
                + "\n"
            )
        return {"final_output": final, "next_worker": None}

    graph = StateGraph(SupervisorState)
    graph.add_node("planner", planner)
    graph.add_node("supervisor", supervisor)
    for name, fn in [
        ("researcher", researcher),
        ("inbox_analyst", inbox_analyst),
        ("doc_analyst", doc_analyst),
        ("writer", writer),
        ("critic", critic),
        ("emailer", emailer),
    ]:
        graph.add_node(name, _guarded(name, fn))
        graph.add_edge(name, "supervisor")
    graph.add_node("finalize", finalize)
    graph.add_edge(START, "planner")
    if deps.memory is not None:
        graph.add_node("recall", make_recall_node(deps.memory, deps.memory_top_k))
        graph.add_node("memorize", make_memorize_node(deps.memory))
        graph.add_edge("planner", "recall")
        graph.add_edge("recall", "supervisor")
        graph.add_edge("finalize", "memorize")
        graph.add_edge("memorize", END)
    else:
        graph.add_edge("planner", "supervisor")
        graph.add_edge("finalize", END)
    return graph.compile(checkpointer=checkpointer, name="supervisor")


def result_payload(state: dict[str, Any]) -> dict[str, Any]:
    """What the API stores in ``runs.result_data`` (JSON-safe)."""
    keys = (
        "company",
        "plan",
        "route_log",
        "research",
        "inbox",
        "doc_findings",
        "critiques",
        "email",
        "approvals",
        "revision_count",
        "draft_version",
        "memories",
        "memory_saved",
        "models",
    )
    return json.loads(json.dumps({k: state.get(k) for k in keys}, default=str))
