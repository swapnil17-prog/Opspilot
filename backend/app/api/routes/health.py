import logging
from typing import Literal

from fastapi import APIRouter, Response, status
from pydantic import BaseModel
from sqlalchemy import text

from app.api.deps import DbSession
from app.mongo import mongo_ping

router = APIRouter(tags=["health"])
log = logging.getLogger(__name__)

Check = Literal["ok", "error"]


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    postgres: Check
    mongo: Check


@router.get("/health", response_model=Health)
async def health(db: DbSession, response: Response) -> Health:
    try:
        await db.execute(text("SELECT 1"))
        pg: Check = "ok"
    except Exception:
        log.warning("Postgres health check failed", exc_info=True)
        pg = "error"
    mongo: Check = "ok" if await mongo_ping() else "error"
    healthy = pg == "ok" and mongo == "ok"
    if not healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return Health(status="ok" if healthy else "degraded", postgres=pg, mongo=mongo)
