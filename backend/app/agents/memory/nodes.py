"""Memory nodes of the supervisor graph: ``recall`` after planning, ``memorize`` after finalize.

Both are best effort: a memory failure is reported as activity, never fails the run (except
interrupts and budget aborts, which always propagate).
"""

import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.errors import GraphBubbleUp

from app.agents.events import emit
from app.agents.memory import prompts
from app.agents.memory.schemas import ExtractedFacts
from app.observability.tracing import BudgetExceededError

log = logging.getLogger(__name__)

Recall = Callable[[str, str], Awaitable[list[dict[str, Any]]]]  # (company, query) → facts
# (company, facts) → {"saved": [...], "duplicates": n}
Save = Callable[[str, list[dict[str, str]]], Awaitable[dict[str, Any]]]


@dataclass
class MemoryDeps:
    llm: BaseChatModel
    recall: Recall
    save: Save
    max_facts: int = 12


def render_memories(memories: list[dict[str, Any]]) -> str:
    return "\n".join(f"- {m['fact']}" for m in memories)


def _evidence(state: dict[str, Any]) -> str:
    parts: list[str] = []
    if profile := state.get("research", {}).get("profile"):
        parts.append("### Company profile (web research)\n" + json.dumps(profile, default=str))
    if findings := state.get("inbox", {}).get("findings"):
        parts.append("### Seller's inbox (action items, contacts)\n" + json.dumps(findings))
    if answers := state.get("doc_findings", {}).get("answers"):
        qa = [{"question": a.get("question"), "answer": a.get("answer")} for a in answers]
        parts.append("### Customer documents (questions answered)\n" + json.dumps(qa))
    return "\n\n".join(parts)


def make_recall_node(deps: MemoryDeps, top_k: int) -> Callable[..., Awaitable[dict[str, Any]]]:
    async def recall(state: dict[str, Any]) -> dict[str, Any]:
        company = state.get("company")
        if not company:
            return {"memories": []}
        try:
            memories = await deps.recall(company, f"{company}: {state['prompt']}")
        except (GraphBubbleUp, BudgetExceededError):
            raise
        except Exception as exc:
            log.warning("Memory recall failed", exc_info=True)
            emit("memory", f"Couldn't recall memories: {type(exc).__name__}: {exc}", level="error")
            return {"memories": []}
        if memories:
            emit("memory", f"Recalled {len(memories)} fact(s) about {company} from earlier runs")
        else:
            emit("memory", f"Nothing remembered about {company} yet")
        return {"memories": memories[:top_k]}

    return recall


def make_memorize_node(deps: MemoryDeps) -> Callable[..., Awaitable[dict[str, Any]]]:
    async def memorize(state: dict[str, Any]) -> dict[str, Any]:
        company = state.get("company")
        evidence = _evidence(state)
        if not company or not evidence:
            return {"memory_saved": {"saved": [], "duplicates": 0, "skipped": "no evidence"}}
        recalled = state.get("memories") or []
        try:
            extracted = await deps.llm.with_structured_output(ExtractedFacts).ainvoke(
                [
                    SystemMessage(prompts.EXTRACT_SYSTEM.format(max_facts=deps.max_facts)),
                    HumanMessage(
                        prompts.EXTRACT_USER.format(
                            company=company,
                            known=render_memories(recalled) or "(nothing yet)",
                            evidence=evidence,
                        )
                    ),
                ]
            )
            assert isinstance(extracted, ExtractedFacts)
            facts = [f.model_dump() for f in extracted.facts[: deps.max_facts]]
            result = await deps.save(company, facts)
        except (GraphBubbleUp, BudgetExceededError):
            raise
        except Exception as exc:
            log.warning("Memory extraction failed", exc_info=True)
            emit("memory", f"Couldn't save memories: {type(exc).__name__}: {exc}", level="error")
            return {"memory_saved": {"saved": [], "duplicates": 0, "error": str(exc)}}
        if result.get("skipped"):
            emit("memory", f"Nothing saved to memory ({result['skipped']})")
            return {"memory_saved": result}
        saved, dupes = len(result["saved"]), result["duplicates"]
        emit(
            "memory",
            f"Remembered {saved} new fact(s) about {company}"
            + (f" ({dupes} already known)" if dupes else ""),
        )
        return {"memory_saved": result}

    return memorize
