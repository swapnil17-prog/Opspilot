"""MongoDB access via PyMongo's native async client (motor's successor)."""

import logging
from typing import Any

from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from app.core.config import get_settings

log = logging.getLogger(__name__)

_client: AsyncMongoClient[dict[str, Any]] | None = None


def get_mongo_client() -> AsyncMongoClient[dict[str, Any]]:
    global _client
    if _client is None:
        _client = AsyncMongoClient(get_settings().mongo_url, serverSelectionTimeoutMS=3000)
    return _client


def get_mongo_db() -> AsyncDatabase[dict[str, Any]]:
    return get_mongo_client()[get_settings().mongo_db]


async def close_mongo() -> None:
    global _client
    if _client is not None:
        await _client.close()
        _client = None


async def mongo_ping() -> bool:
    try:
        await get_mongo_client().admin.command("ping")
        return True
    except Exception:  # health check: report, don't raise
        log.warning("Mongo ping failed", exc_info=True)
        return False


async def save_best_effort(collection: str, doc: dict[str, Any]) -> None:
    """Best effort: a Mongo outage must not fail an agent run or an upload."""
    if not get_settings().mongo_enabled:
        return
    try:
        await get_mongo_db()[collection].insert_one(dict(doc))
    except Exception:
        log.warning("Could not store document in Mongo collection %s", collection, exc_info=True)


async def save_scraped_page(doc: dict[str, Any]) -> None:
    await save_best_effort("scraped_pages", doc)
