from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, status
from langchain_core.embeddings import Embeddings
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession
from app.core.config import get_settings
from app.db.models import Document
from app.llm.embeddings import get_embeddings
from app.llm.models import LLMConfigError
from app.schemas.documents import DocumentOut
from app.services.documents import DocumentError, ingest_document

router = APIRouter(prefix="/documents", tags=["documents"])


def get_embedder() -> Embeddings:
    try:
        return get_embeddings()
    except LLMConfigError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc


@router.post("", status_code=status.HTTP_201_CREATED, response_model=DocumentOut)
async def upload_document(
    file: UploadFile,
    db: DbSession,
    user: CurrentUser,
    embeddings: Annotated[Embeddings, Depends(get_embedder)],
) -> Document:
    settings = get_settings()
    data = await file.read(settings.upload_max_bytes + 1)
    try:
        return await ingest_document(
            db,
            user_id=user.id,
            filename=file.filename or "upload",
            content_type=file.content_type,
            data=data,
            embeddings=embeddings,
            settings=settings,
        )
    except DocumentError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc


@router.get("", response_model=list[DocumentOut])
async def list_documents(
    db: DbSession, user: CurrentUser, limit: int = Query(50, ge=1, le=200)
) -> list[Document]:
    rows = await db.execute(
        select(Document)
        .where(Document.user_id == user.id)
        .order_by(Document.created_at.desc())
        .limit(limit)
    )
    return list(rows.scalars())
