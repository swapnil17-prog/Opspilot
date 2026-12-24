"""Doc analyst: draft questions → retrieve chunks (pgvector) → answer with citations."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, TypedDict

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import tool
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.agents.doc_analyst.schemas import DocAnswers, DocQuestions
from app.agents.events import emit
from app.services.documents import RetrievedChunk

Retrieve = Callable[[list[str], str, int], Awaitable[list[RetrievedChunk]]]

QUESTIONS_SYSTEM = """You help a B2B seller use the customer's documents (RFPs, pricing sheets,
requirements). Write the questions whose answers, found in those documents, matter most for the
seller's task. Be specific; avoid questions the documents are unlikely to answer."""

ANSWER_SYSTEM = """Answer each question using ONLY the numbered excerpts below. Cite the excerpt
labels you used (e.g. ["C2"]). If the excerpts do not contain the answer, answer "Not found in
the documents." and cite nothing. Quote numbers, dates and requirements exactly."""


class DocAnalystState(TypedDict, total=False):
    prompt: str
    company: str | None
    document_ids: list[str]
    questions: list[str]
    excerpts: list[dict[str, Any]]  # [{label, question, chunk...}]
    answers: list[dict[str, Any]]
    markdown: str


@dataclass
class DocAnalystDeps:
    llm: BaseChatModel
    retrieve: Retrieve
    top_k: int = 4


def render_findings(answers: list[dict[str, Any]]) -> str:
    lines = ["## Findings from your documents", ""]
    for a in answers:
        refs = ", ".join(f"{c['filename']} p.{c['page']}" for c in a["citations"])
        lines += [f"**{a['question']}**", "", a["answer"] + (f" _({refs})_" if refs else ""), ""]
    return "\n".join(lines).strip() + "\n"


def build_doc_analyst_graph(deps: DocAnalystDeps) -> CompiledStateGraph[Any, Any, Any, Any]:
    # A real LangChain tool, so every retrieval shows up as a ``tool`` span in the trace.
    @tool("search_documents")
    async def search_documents(query: str, document_ids: list[str], k: int) -> list[dict[str, Any]]:
        """Semantic search (pgvector) over the task's documents. Returns the top-k chunks."""
        return [c.to_dict() for c in await deps.retrieve(document_ids, query, k)]

    async def draft_questions(state: DocAnalystState) -> dict[str, Any]:
        company = state.get("company") or "the customer"
        plan = await deps.llm.with_structured_output(DocQuestions).ainvoke(
            [
                SystemMessage(QUESTIONS_SYSTEM),
                HumanMessage(f"Task: {state['prompt']}\nCompany: {company}"),
            ]
        )
        assert isinstance(plan, DocQuestions)
        emit("doc_analyst", f"Looking for {len(plan.questions)} answers in your documents")
        return {"questions": plan.questions}

    async def retrieve(state: DocAnalystState) -> dict[str, Any]:
        excerpts: list[dict[str, Any]] = []
        seen: dict[str, str] = {}  # chunk_id -> label, so shared chunks get one label
        for question in state["questions"]:
            found = await search_documents.ainvoke(
                {"query": question, "document_ids": state["document_ids"], "k": deps.top_k}
            )
            for chunk in (RetrievedChunk(**c) for c in found):
                label = seen.get(chunk.chunk_id)
                if label is None:
                    label = seen[chunk.chunk_id] = f"C{len(seen) + 1}"
                excerpts.append({"label": label, "question": question, **chunk.to_dict()})
        emit("doc_analyst", f"Retrieved {len(seen)} relevant passages")
        return {"excerpts": excerpts}

    async def answer(state: DocAnalystState) -> dict[str, Any]:
        blocks = []
        for i, q in enumerate(state["questions"], start=1):
            hits = [e for e in state["excerpts"] if e["question"] == q]
            body = "\n".join(
                f"[{e['label']}] ({e['filename']} p.{e['page']}) {e['text']}" for e in hits
            )
            blocks.append(f"Q{i}: {q}\n{body or '(no excerpts found)'}")
        result = await deps.llm.with_structured_output(DocAnswers).ainvoke(
            [SystemMessage(ANSWER_SYSTEM), HumanMessage("\n\n".join(blocks))]
        )
        assert isinstance(result, DocAnswers)

        by_label = {e["label"]: e for e in state["excerpts"]}
        answers = []
        for a in result.answers:
            cites = [
                by_label[c] for c in dict.fromkeys(a.citations) if c in by_label
            ]  # drop unknown
            answers.append(
                {
                    "question": a.question,
                    "answer": a.answer,
                    "citations": [
                        {
                            "chunk_id": c["chunk_id"],
                            "document_id": c["document_id"],
                            "filename": c["filename"],
                            "page": c["page"],
                            "quote": c["text"][:300],
                        }
                        for c in cites
                    ],
                }
            )
        cited = sum(1 for a in answers if a["citations"])
        emit("doc_analyst", f"Answered {len(answers)} questions ({cited} with citations)")
        return {"answers": answers, "markdown": render_findings(answers)}

    graph = StateGraph(DocAnalystState)
    graph.add_node("draft_questions", draft_questions)
    graph.add_node("retrieve", retrieve)
    graph.add_node("answer", answer)
    graph.add_edge(START, "draft_questions")
    graph.add_edge("draft_questions", "retrieve")
    graph.add_edge("retrieve", "answer")
    graph.add_edge("answer", END)
    return graph.compile(name="doc_analyst")
