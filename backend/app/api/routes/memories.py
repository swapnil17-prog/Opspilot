"""Long-term memory: browse by company, search, delete. Deleted facts are never recalled again."""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import BaseModel
from sqlalchemy import delete, select

from app.api.deps import CurrentUser, DbSession
from app.db.models import Memory, Run
from app.services.memory import company_key, list_companies

router = APIRouter(prefix="/memories", tags=["memories"])


class MemoryOut(BaseModel):
    id: uuid.UUID
    company: str
    company_key: str
    fact: str
    category: str
    source_run_id: uuid.UUID | None
    source_task_id: uuid.UUID | None
    recall_count: int
    last_recalled_at: datetime | None
    created_at: datetime


class CompanyOut(BaseModel):
    company_key: str
    company: str
    count: int
    last_updated: datetime


@router.get("/companies", response_model=list[CompanyOut])
async def companies(db: DbSession, user: CurrentUser) -> list[dict]:
    return await list_companies(db, user.id)


@router.get("", response_model=list[MemoryOut])
async def list_memories(
    db: DbSession,
    user: CurrentUser,
    company: Annotated[str | None, Query(description="Company name or key")] = None,
    q: Annotated[str | None, Query(max_length=200, description="Text to search for")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> list[MemoryOut]:
    stmt = (
        select(Memory, Run.task_id)
        .outerjoin(Run, Run.id == Memory.source_run_id)
        .where(Memory.user_id == user.id)
        .order_by(Memory.company_key, Memory.created_at.desc())
        .limit(limit)
    )
    if company:
        stmt = stmt.where(Memory.company_key == company_key(company))
    if q:
        for word in q.split():
            escaped = word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            stmt = stmt.where(Memory.fact.ilike(f"%{escaped}%", escape="\\"))
    rows = (await db.execute(stmt)).all()
    return [
        MemoryOut(
            id=m.id,
            company=m.company,
            company_key=m.company_key,
            fact=m.fact,
            category=m.category,
            source_run_id=m.source_run_id,
            source_task_id=task_id,
            recall_count=m.recall_count,
            last_recalled_at=m.last_recalled_at,
            created_at=m.created_at,
        )
        for m, task_id in rows
    ]


@router.delete("/{memory_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_memory(memory_id: uuid.UUID, db: DbSession, user: CurrentUser) -> Response:
    result = await db.execute(
        delete(Memory).where(Memory.id == memory_id, Memory.user_id == user.id)
    )
    if result.rowcount == 0:  # type: ignore[attr-defined]
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Memory not found")
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("")
async def delete_company_memories(
    db: DbSession,
    user: CurrentUser,
    company: Annotated[str, Query(min_length=1, description="Forget everything about it")],
) -> dict[str, int]:
    result = await db.execute(
        delete(Memory).where(Memory.user_id == user.id, Memory.company_key == company_key(company))
    )
    await db.commit()
    return {"deleted": result.rowcount}  # type: ignore[attr-defined]
