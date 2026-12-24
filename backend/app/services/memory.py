"""Long-term memory: durable facts per (user, company), embedded and recalled with pgvector.

Facts are written at the end of a run (``save``) and the top-k most relevant ones for the same
company are recalled at the start of the next run (``recall``). Companies are matched on a
normalised key, so "Acme Corp", "ACME Corporation" and "acme" share memories.
"""

import logging
import re
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from langchain_core.embeddings import Embeddings
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.base import utcnow
from app.db.models import Memory
from app.services.documents import cosine

log = logging.getLogger(__name__)

_LEGAL_SUFFIXES = {
    "inc", "incorporated", "corp", "corporation", "co", "company", "ltd", "limited", "llc",
    "plc", "gmbh", "ag", "sa", "bv", "pty", "group", "holdings",
}  # fmt: skip


def company_key(name: str) -> str:
    """'Acme Corp.' → 'acme'; 'The Globex Corporation, Inc.' → 'globex'."""
    words = re.findall(r"[a-z0-9]+", name.lower().replace("&", " and "))
    if words and words[0] == "the" and len(words) > 1:
        words = words[1:]
    while len(words) > 1 and words[-1] in _LEGAL_SUFFIXES:
        words.pop()
    return " ".join(words)[:200]


def normalise_fact(text: str) -> str:
    """Comparison form of a fact: lowercase words, legal suffixes dropped, so that
    "Acme Corp raised a Series C." and "Acme raised a Series C" count as the same fact."""
    words = (w.strip(".") for w in re.findall(r"[a-z0-9$%.]+", text.lower()))
    return " ".join(w for w in words if w and w not in _LEGAL_SUFFIXES)


@dataclass(frozen=True)
class FactIn:
    fact: str
    category: str = "other"


@dataclass(frozen=True)
class SaveResult:
    saved: list[dict[str, Any]]
    duplicates: int


def memory_out(m: Memory, score: float | None = None) -> dict[str, Any]:
    return {
        "id": str(m.id),
        "company": m.company,
        "fact": m.fact,
        "category": m.category,
        "source_run_id": str(m.source_run_id) if m.source_run_id else None,
        "created_at": m.created_at.isoformat(),
        "recall_count": m.recall_count,
        **({"score": round(score, 4)} if score is not None else {}),
    }


class MemoryStore:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        embeddings: Callable[[], Embeddings],
        dedupe_similarity: float = 0.92,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._embeddings_factory = embeddings
        self._embeddings: Embeddings | None = None
        self.dedupe_similarity = dedupe_similarity

    @property
    def embeddings(self) -> Embeddings:
        # Created lazily: a run that never touches memory needs no embedding key.
        self._embeddings = self._embeddings or self._embeddings_factory()
        return self._embeddings

    async def recall(
        self, user_id: uuid.UUID, company: str, query: str, k: int
    ) -> list[dict[str, Any]]:
        """Top-k facts about ``company`` by cosine similarity to ``query``."""
        key = company_key(company)
        if not key or k <= 0:
            return []
        vector = await self.embeddings.aembed_query(query)
        async with self._sessionmaker() as db:
            scope = (Memory.user_id == user_id, Memory.company_key == key)
            if db.bind.dialect.name == "postgresql":
                distance = Memory.embedding.cosine_distance(vector).label("distance")
                rows = (
                    await db.execute(
                        select(Memory, distance).where(*scope).order_by(distance).limit(k)
                    )
                ).all()
                scored = [(m, 1.0 - float(d)) for m, d in rows]
            else:  # SQLite (unit tests): brute force
                found = (await db.scalars(select(Memory).where(*scope))).all()
                scored = sorted(
                    ((m, cosine(list(m.embedding), vector)) for m in found),
                    key=lambda r: r[1],
                    reverse=True,
                )[:k]
            if scored:
                await db.execute(
                    update(Memory)
                    .where(Memory.id.in_([m.id for m, _ in scored]))
                    .values(recall_count=Memory.recall_count + 1, last_recalled_at=utcnow())
                )
                await db.commit()
            return [memory_out(m, score) for m, score in scored]

    async def save(
        self,
        user_id: uuid.UUID,
        company: str,
        facts: Sequence[FactIn],
        source_run_id: uuid.UUID | None,
    ) -> SaveResult:
        """Store new facts; skip ones already known (same text, or nearly the same meaning)."""
        key = company_key(company)
        facts = [f for f in facts if f.fact.strip()]
        if not key or not facts:
            return SaveResult(saved=[], duplicates=0)
        vectors = await self.embeddings.aembed_documents([f.fact for f in facts])
        async with self._sessionmaker() as db:
            existing = (
                await db.scalars(
                    select(Memory).where(Memory.user_id == user_id, Memory.company_key == key)
                )
            ).all()
            known_text = {normalise_fact(m.fact) for m in existing}
            known_vecs = [list(m.embedding) for m in existing]
            saved: list[Memory] = []
            duplicates = 0
            for fact, vec in zip(facts, vectors, strict=True):
                text = normalise_fact(fact.fact)
                if text in known_text or any(
                    cosine(vec, other) >= self.dedupe_similarity for other in known_vecs
                ):
                    duplicates += 1
                    continue
                memory = Memory(
                    user_id=user_id,
                    company=company.strip()[:200],
                    company_key=key,
                    fact=fact.fact.strip(),
                    category=fact.category,
                    embedding=vec,
                    source_run_id=source_run_id,
                    recall_count=0,
                    created_at=utcnow(),
                )
                db.add(memory)
                saved.append(memory)
                known_text.add(text)
                known_vecs.append(vec)
            await db.commit()
            return SaveResult(saved=[memory_out(m) for m in saved], duplicates=duplicates)


async def list_companies(db: AsyncSession, user_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(
                Memory.company_key,
                func.min(Memory.company),
                func.count(),
                func.max(Memory.created_at),
            )
            .where(Memory.user_id == user_id)
            .group_by(Memory.company_key)
            .order_by(func.max(Memory.created_at).desc())
        )
    ).all()
    return [
        {"company_key": k, "company": name, "count": n, "last_updated": last}
        for k, name, n, last in rows
    ]
