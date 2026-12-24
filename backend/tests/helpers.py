"""Test helpers: scripted fake LLMs, supervisor deps, in-memory retriever, tiny PDF writer."""

import re
from collections.abc import Callable
from typing import Any

from langchain_core.messages import BaseMessage

from app.agents.researcher.graph import ResearcherDeps
from app.agents.supervisor.graph import SupervisorDeps
from app.llm.demo import demo_fake_model
from app.llm.embeddings import HashingEmbeddings
from app.llm.fake import ArgsFactory, FakeChatModel
from app.services.documents import RetrievedChunk, cosine
from app.tools.scrape import fake_fetch_page
from app.tools.search import fake_web_search


def scripted_llm(**overrides: ArgsFactory) -> FakeChatModel:
    """The demo fake LLM, with some structured outputs replaced (keyed by schema name)."""
    llm = demo_fake_model()
    llm.structured = {**llm.structured, **overrides}
    return llm


def critic_scores(*overall: int) -> Callable[[list[BaseMessage]], dict[str, Any]]:
    """Critic that returns uniform rubric scores, one value per call (last value repeats)."""
    calls = {"n": 0}

    def critique(_: list[BaseMessage]) -> dict[str, Any]:
        value = overall[min(calls["n"], len(overall) - 1)]
        calls["n"] += 1
        return {
            "scores": dict.fromkeys(
                ("relevance", "evidence", "specificity", "structure", "tone"), value
            ),
            "strengths": ["ok"],
            "revisions": [] if value >= 4 else [f"Fix issue #{calls['n']}"],
        }

    return critique


def memory_retriever(texts: dict[str, list[str]]) -> Callable[..., Any]:
    """Retriever over {filename: [page texts]} using the same hashing embeddings as the app."""
    emb = HashingEmbeddings(768)
    chunks = [
        (
            RetrievedChunk(
                chunk_id=f"{name}-{i}",
                document_id=name,
                filename=name,
                page=i + 1,
                text=t,
                score=0.0,
            ),
            emb.embed_query(t),
        )
        for name, pages in texts.items()
        for i, t in enumerate(pages)
    ]

    async def retrieve(document_ids: list[str], query: str, k: int) -> list[RetrievedChunk]:
        q = emb.embed_query(query)
        ranked = sorted(
            (c for c in chunks if c[0].document_id in document_ids),
            key=lambda c: cosine(c[1], q),
            reverse=True,
        )
        return [c for c, _ in ranked[:k]]

    return retrieve


def make_deps(
    llm: FakeChatModel | None = None,
    writer_llm: FakeChatModel | None = None,
    retrieve: Callable[..., Any] | None = None,
    max_revisions: int = 2,
) -> SupervisorDeps:
    llm = llm or demo_fake_model()
    return SupervisorDeps(
        llm=llm,
        writer_llm=writer_llm or llm,
        research=ResearcherDeps(llm=llm, search_tool=fake_web_search, fetch_tool=fake_fetch_page),
        retrieve=retrieve or memory_retriever({}),
        max_revisions=max_revisions,
    )


def make_pdf(pages: list[str]) -> bytes:
    """Build a minimal valid PDF with one Helvetica text block per page (no dependencies)."""

    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    objects: list[bytes] = []
    n = len(pages)
    font_id = 3 + 2 * n
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(n))
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode())
    for i, text in enumerate(pages):
        lines = re.findall(r".{1,80}(?:\s|$)", text) or [text]
        ops = " T* ".join(f"({esc(line.strip())}) Tj" for line in lines)
        stream = f"BT /F1 11 Tf 14 TL 72 720 Td {ops} ET".encode()
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> /Contents {4 + 2 * i} 0 R >>".encode()
        )
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for num, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{num} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(out)


RFP_PAGES = [
    "Acme Corp Request for Proposal. Acme Corp seeks a workflow automation vendor for its "
    "European plants. Key requirements: ERP integration with SAP, single sign-on, and German "
    "language support.",
    "Budget and pricing: the approved budget is EUR 250,000 for the first year. Pricing must be "
    "per plant, billed annually.",
    "Timeline: proposals are due March 15, 2027. The pilot must start by May 1, 2027.",
]
