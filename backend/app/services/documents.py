"""Document ingestion (parse → chunk → embed → store) and vector retrieval."""

import io
import logging
import math
import uuid
from dataclasses import asdict, dataclass
from pathlib import PurePath
from typing import Any

from langchain_core.embeddings import Embeddings
from langchain_text_splitters import RecursiveCharacterTextSplitter
from pypdf import PdfReader
from pypdf.errors import PdfReadError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.db.base import utcnow
from app.db.models import Document, DocumentChunk, DocumentStatus
from app.mongo import save_best_effort

log = logging.getLogger(__name__)

EMBED_BATCH = 64
TEXT_EXTENSIONS = {".txt", ".md", ".markdown"}


class DocumentError(ValueError):
    """The upload cannot be ingested (bad type, unreadable, empty, too large)."""


@dataclass
class RetrievedChunk:
    chunk_id: str
    document_id: str
    filename: str
    page: int
    text: str
    score: float  # cosine similarity, higher is closer

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def detect_kind(filename: str, content_type: str | None, data: bytes) -> str:
    ext = PurePath(filename).suffix.lower()
    if data.startswith(b"%PDF") or ext == ".pdf" or content_type == "application/pdf":
        if not data.startswith(b"%PDF"):
            raise DocumentError(f"{filename} is not a valid PDF")
        return "pdf"
    if ext in TEXT_EXTENSIONS or (content_type or "").startswith("text/"):
        return "text"
    raise DocumentError(f"Unsupported file type for {filename}: upload a PDF, .txt or .md file")


def parse_document(
    filename: str, content_type: str | None, data: bytes, max_pages: int
) -> list[tuple[int, str]]:
    """Return ``[(page_number, text), ...]`` with 1-based page numbers."""
    kind = detect_kind(filename, content_type, data)
    if kind == "text":
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("latin-1")
        pages = [(1, text)]
    else:
        try:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise DocumentError(f"{filename} is password-protected")
            if len(reader.pages) > max_pages:
                raise DocumentError(f"{filename} has {len(reader.pages)} pages (max {max_pages})")
            pages = [(i + 1, page.extract_text() or "") for i, page in enumerate(reader.pages)]
        except PdfReadError as exc:
            raise DocumentError(f"Could not read {filename}: {exc}") from exc
    pages = [(n, " ".join(t.split())) for n, t in pages]
    if not any(t for _, t in pages):
        raise DocumentError(f"No extractable text in {filename} (scanned PDFs need OCR)")
    return pages


def chunk_pages(pages: list[tuple[int, str]], size: int, overlap: int) -> list[tuple[int, str]]:
    splitter = RecursiveCharacterTextSplitter(chunk_size=size, chunk_overlap=overlap)
    return [(page, chunk) for page, text in pages if text for chunk in splitter.split_text(text)]


async def ingest_document(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    filename: str,
    content_type: str | None,
    data: bytes,
    embeddings: Embeddings,
    settings: Settings,
) -> Document:
    if len(data) > settings.upload_max_bytes:
        raise DocumentError(
            f"{filename} is larger than {settings.upload_max_bytes // 1_000_000} MB"
        )
    pages = parse_document(filename, content_type, data, settings.upload_max_pages)
    chunks = chunk_pages(pages, settings.chunk_size, settings.chunk_overlap)

    vectors: list[list[float]] = []
    for i in range(0, len(chunks), EMBED_BATCH):
        vectors += await embeddings.aembed_documents([t for _, t in chunks[i : i + EMBED_BATCH]])

    doc = Document(
        user_id=user_id,
        filename=PurePath(filename).name[:255],
        content_type=content_type or "application/octet-stream",
        size_bytes=len(data),
        page_count=len(pages),
        chunk_count=len(chunks),
        status=DocumentStatus.ready,
    )
    doc.chunks = [
        DocumentChunk(position=i, page=page, text=text, embedding=vec)
        for i, ((page, text), vec) in enumerate(zip(chunks, vectors, strict=True))
    ]
    db.add(doc)
    await db.commit()
    await save_best_effort(
        "documents",
        {
            "document_id": str(doc.id),
            "filename": doc.filename,
            "pages": [{"page": n, "text": t} for n, t in pages],
            "parsed_at": utcnow(),
        },
    )
    return doc


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


async def search_chunks(
    db: AsyncSession, document_ids: list[uuid.UUID], query_embedding: list[float], k: int
) -> list[RetrievedChunk]:
    """Top-k chunks by cosine similarity, restricted to the given documents."""
    if not document_ids:
        return []
    if db.bind.dialect.name == "postgresql":
        distance = DocumentChunk.embedding.cosine_distance(query_embedding).label("distance")
        rows = (
            await db.execute(
                select(DocumentChunk, Document.filename, distance)
                .join(Document)
                .where(DocumentChunk.document_id.in_(document_ids))
                .order_by(distance)
                .limit(k)
            )
        ).all()
        scored = [(c, fn, 1.0 - float(d)) for c, fn, d in rows]
    else:
        # Portable fallback (SQLite in unit tests): brute-force cosine in Python.
        rows = (
            await db.execute(
                select(DocumentChunk, Document.filename)
                .join(Document)
                .where(DocumentChunk.document_id.in_(document_ids))
            )
        ).all()
        scored = [(c, fn, cosine(list(c.embedding), query_embedding)) for c, fn in rows]
        scored = sorted(scored, key=lambda r: r[2], reverse=True)[:k]
    return [
        RetrievedChunk(
            chunk_id=str(c.id),
            document_id=str(c.document_id),
            filename=fn,
            page=c.page,
            text=c.text,
            score=round(score, 4),
        )
        for c, fn, score in scored
    ]
