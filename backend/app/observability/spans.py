"""Where spans live: MongoDB ``spans`` in the app, in memory when Mongo is disabled (tests)."""

import logging
from collections import defaultdict
from typing import Any, Protocol

from app.core.config import Settings
from app.mongo import get_mongo_db

log = logging.getLogger(__name__)


class SpanStore(Protocol):
    async def write(self, span: dict[str, Any]) -> None: ...
    async def list(self, run_id: str) -> list[dict[str, Any]]: ...


class MongoSpanStore:
    collection = "spans"

    async def ensure_indexes(self) -> None:
        try:
            coll = get_mongo_db()[self.collection]
            await coll.create_index([("run_id", 1), ("start_offset_ms", 1)])
            await coll.create_index("span_id", unique=True)
        except Exception:
            log.warning("Could not create span indexes", exc_info=True)

    async def write(self, span: dict[str, Any]) -> None:
        await get_mongo_db()[self.collection].insert_one(dict(span))

    async def list(self, run_id: str) -> list[dict[str, Any]]:
        cursor = (
            get_mongo_db()[self.collection]
            .find({"run_id": run_id}, {"_id": 0})
            .sort("start_offset_ms", 1)
        )
        return [doc async for doc in cursor]


class MemorySpanStore:
    def __init__(self) -> None:
        self._spans: dict[str, list[dict[str, Any]]] = defaultdict(list)

    async def write(self, span: dict[str, Any]) -> None:
        self._spans[span["run_id"]].append(dict(span))

    async def list(self, run_id: str) -> list[dict[str, Any]]:
        return sorted(self._spans.get(run_id, []), key=lambda s: s["start_offset_ms"])


def make_span_store(settings: Settings) -> SpanStore:
    return MongoSpanStore() if settings.mongo_enabled else MemorySpanStore()
