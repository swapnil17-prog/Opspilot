"""pgvector retrieval against a real Postgres. Skipped unless TEST_POSTGRES_URL is set.

Run inside Docker (psycopg's native driver is blocked on some Windows machines); the exact
command is in CLAUDE.md ("Postgres-backed tests").
"""

import os
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import EMBEDDING_DIM
from app.db.models import Document, DocumentChunk, User
from app.llm.embeddings import HashingEmbeddings
from app.services.documents import search_chunks
from tests.helpers import RFP_PAGES

URL = os.environ.get("TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_POSTGRES_URL not set")


async def test_cosine_search_uses_pgvector_and_filters_documents() -> None:
    engine = create_async_engine(URL)  # type: ignore[arg-type]
    sm = async_sessionmaker(engine, expire_on_commit=False)
    emb = HashingEmbeddings(EMBEDDING_DIM)
    user = User(email=f"pgvector-{uuid.uuid4()}@test.local")

    def doc(name: str, pages: list[str]) -> Document:
        d = Document(
            filename=name,
            content_type="application/pdf",
            size_bytes=1,
            page_count=len(pages),
            chunk_count=len(pages),
        )
        d.chunks = [
            DocumentChunk(position=i, page=i + 1, text=t, embedding=emb.embed_query(t))
            for i, t in enumerate(pages)
        ]
        return d

    rfp = doc("rfp.pdf", RFP_PAGES)
    other = doc("other.pdf", ["Proposals due date timeline March deadline schedule"])
    try:
        async with sm() as db:
            db.add(user)
            await db.flush()
            rfp.user_id = other.user_id = user.id
            db.add_all([rfp, other])
            await db.commit()

            # The HNSW index from migration 0002 exists.
            idx = await db.scalar(
                text(
                    "select indexdef from pg_indexes "
                    "where indexname = 'ix_document_chunks_embedding'"
                )
            )
            assert idx and "hnsw" in idx and "vector_cosine_ops" in idx

            query = emb.embed_query("When are proposals due? timeline")
            hits = await search_chunks(db, [rfp.id], query, k=2)
            assert [h.filename for h in hits] == ["rfp.pdf", "rfp.pdf"]  # other.pdf excluded
            assert hits[0].page == 3 and hits[0].score >= hits[1].score

            both = await search_chunks(db, [rfp.id, other.id], query, k=1)
            assert both[0].filename == "other.pdf"  # closest overall when allowed
    finally:
        async with sm() as db:
            await db.execute(text("delete from users where id = :id"), {"id": user.id})
            await db.commit()
        await engine.dispose()


async def test_memory_recall_uses_pgvector_scoped_to_user_and_company() -> None:
    from app.services.memory import FactIn, MemoryStore

    engine = create_async_engine(URL)  # type: ignore[arg-type]
    sm = async_sessionmaker(engine, expire_on_commit=False)
    emb = HashingEmbeddings(EMBEDDING_DIM)
    user, other = (User(email=f"mem-{uuid.uuid4()}@test.local") for _ in range(2))
    company = f"Pgv{uuid.uuid4().hex[:8]} Corp"
    try:
        async with sm() as db:
            db.add_all([user, other])
            await db.commit()
        memory = MemoryStore(sm, lambda: emb, dedupe_similarity=0.92)
        facts = [
            FactIn("Needs SAP integration across three plants", "needs"),
            FactIn("Headquartered in Austin Texas", "profile"),
            FactIn("Jane Doe is the CEO", "people"),
        ]
        saved = await memory.save(user.id, company, facts, None)
        assert len(saved.saved) == 3
        await memory.save(other.id, company, [FactIn("SAP integration private note")], None)
        await memory.save(user.id, "Unrelated Inc", [FactIn("SAP integration elsewhere")], None)

        recalled = await memory.recall(user.id, company.upper(), "SAP integration plants", k=2)
        assert recalled[0]["fact"] == "Needs SAP integration across three plants"
        assert len(recalled) == 2 and recalled[0]["score"] > recalled[1]["score"]

        async with sm() as db:
            idx = await db.scalar(
                text("select indexdef from pg_indexes where indexname = 'ix_memories_embedding'")
            )
            assert idx is not None and "hnsw" in idx and "vector_cosine_ops" in idx
    finally:
        async with sm() as db:
            for u in (user, other):
                await db.execute(text("delete from users where id = :id"), {"id": u.id})
            await db.execute(text("delete from memories where company = 'Unrelated Inc'"))
            await db.commit()
        await engine.dispose()
