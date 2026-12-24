"""Parsing, chunking, embeddings, upload endpoint and retrieval (SQLite fallback path)."""

import uuid
from typing import Any

import pytest

from app.core.config import EMBEDDING_DIM, get_settings
from app.db.session import get_sessionmaker
from app.llm.embeddings import HashingEmbeddings
from app.services.documents import (
    DocumentError,
    chunk_pages,
    cosine,
    parse_document,
    search_chunks,
)
from tests.helpers import RFP_PAGES, make_pdf


def test_parse_pdf_keeps_page_numbers() -> None:
    pages = parse_document("rfp.pdf", "application/pdf", make_pdf(RFP_PAGES), max_pages=10)
    assert [n for n, _ in pages] == [1, 2, 3]
    assert "EUR 250,000" in pages[1][1]
    assert "March 15, 2027" in pages[2][1]


def test_parse_text_file() -> None:
    assert parse_document("notes.md", "text/markdown", b"# Hi\nthere", 10) == [(1, "# Hi there")]


@pytest.mark.parametrize(
    ("name", "ctype", "data", "message"),
    [
        ("evil.exe", "application/octet-stream", b"MZ\x90\x00", "Unsupported file type"),
        ("fake.pdf", "application/pdf", b"not a pdf", "not a valid PDF"),
        ("blank.pdf", "application/pdf", make_pdf([""]), "No extractable text"),
        ("big.pdf", "application/pdf", make_pdf(["a", "b", "c"]), "max 2"),
    ],
)
def test_parse_rejects_bad_files(name: str, ctype: str, data: bytes, message: str) -> None:
    with pytest.raises(DocumentError, match=message):
        parse_document(name, ctype, data, max_pages=2)


def test_chunking_respects_size_and_keeps_pages() -> None:
    chunks = chunk_pages([(1, "word " * 500), (2, "short page")], size=200, overlap=20)
    assert all(len(text) <= 200 for _, text in chunks)
    assert chunks[-1] == (2, "short page")
    assert {page for page, _ in chunks} == {1, 2}


def test_hashing_embeddings_are_normalised_and_lexical() -> None:
    emb = HashingEmbeddings(EMBEDDING_DIM)
    budget, timeline = emb.embed_documents(RFP_PAGES[1:3])
    query = emb.embed_query("What is the approved budget and pricing?")
    assert len(query) == EMBEDDING_DIM
    assert abs(cosine(query, query) - 1.0) < 1e-9
    assert cosine(query, budget) > cosine(query, timeline)


async def test_upload_and_retrieve(make_client: Any) -> None:
    async with make_client() as (client, _):
        resp = await client.post(
            "/api/documents",
            files={"file": ("rfp.pdf", make_pdf(RFP_PAGES), "application/pdf")},
        )
        assert resp.status_code == 201, resp.text
        doc = resp.json()
        assert (doc["page_count"], doc["chunk_count"], doc["status"]) == (3, 3, "ready")

        listed = (await client.get("/api/documents")).json()
        assert doc["id"] in [d["id"] for d in listed]

        bad = await client.post(
            "/api/documents", files={"file": ("x.exe", b"MZ", "application/octet-stream")}
        )
        assert bad.status_code == 422

    query = HashingEmbeddings(EMBEDDING_DIM).embed_query("When are proposals due? timeline")
    async with get_sessionmaker()() as db:
        hits = await search_chunks(db, [uuid.UUID(doc["id"])], query, k=2)
        assert hits[0].page == 3 and "March 15" in hits[0].text
        assert hits[0].score >= hits[1].score
        assert await search_chunks(db, [uuid.uuid4()], query, k=2) == []


async def test_upload_size_limit(make_client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "upload_max_bytes", 100)
    async with make_client() as (client, _):
        resp = await client.post(
            "/api/documents", files={"file": ("rfp.pdf", make_pdf(RFP_PAGES), "application/pdf")}
        )
    assert resp.status_code == 422
    assert "larger than" in resp.json()["detail"]
