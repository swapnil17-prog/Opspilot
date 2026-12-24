"""Per-run event log + live notification.

Postgres (``run_events``) is the source of truth, so a client that reconnects replays everything
after its ``Last-Event-ID``. An in-process ``asyncio.Event`` per run wakes streaming clients as soon
as something is published; a short timeout falls back to polling, which keeps it correct even
across API processes.
"""

import asyncio
import contextlib
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import TERMINAL_RUN_STATUSES, Run, RunEvent

TERMINAL = TERMINAL_RUN_STATUSES
POLL_SECONDS = 2.0


@dataclass(frozen=True)
class Event:
    seq: int
    type: str
    data: dict[str, Any]


class EventBus:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self._sessionmaker = sessionmaker
        self._seq: dict[uuid.UUID, int] = {}
        self._locks: dict[uuid.UUID, asyncio.Lock] = {}
        self._signals: dict[uuid.UUID, asyncio.Event] = {}

    def _signal(self, run_id: uuid.UUID) -> asyncio.Event:
        return self._signals.setdefault(run_id, asyncio.Event())

    async def publish(self, run_id: uuid.UUID, type_: str, data: dict[str, Any]) -> Event:
        lock = self._locks.setdefault(run_id, asyncio.Lock())
        async with lock, self._sessionmaker() as db:
            if run_id not in self._seq:
                current = await db.scalar(
                    select(func.max(RunEvent.seq)).where(RunEvent.run_id == run_id)
                )
                self._seq[run_id] = current or 0
            seq = self._seq[run_id] + 1
            db.add(RunEvent(run_id=run_id, seq=seq, type=type_, data=data))
            await db.commit()
            self._seq[run_id] = seq
        # Wake current listeners, then give future listeners a fresh event.
        self._signals.pop(run_id, asyncio.Event()).set()
        if type_ == "end":
            self._seq.pop(run_id, None)
            self._locks.pop(run_id, None)
        return Event(seq, type_, data)

    async def _fetch(self, run_id: uuid.UUID, after: int) -> list[Event]:
        async with self._sessionmaker() as db:
            rows = await db.scalars(
                select(RunEvent)
                .where(RunEvent.run_id == run_id, RunEvent.seq > after)
                .order_by(RunEvent.seq)
            )
            return [Event(r.seq, r.type, r.data) for r in rows]

    async def _is_finished(self, run_id: uuid.UUID) -> bool:
        async with self._sessionmaker() as db:
            status = await db.scalar(select(Run.status).where(Run.id == run_id))
            return status is None or status in TERMINAL

    async def stream(self, run_id: uuid.UUID, after: int = 0) -> AsyncIterator[Event]:
        """Yield events with ``seq > after`` and follow the run live until its ``end`` event."""
        while True:
            signal = self._signal(run_id)  # take it BEFORE reading, so no publish is missed
            events = await self._fetch(run_id, after)
            for event in events:
                yield event
                after = event.seq
                if event.type == "end":
                    return
            if not events and await self._is_finished(run_id):
                # The runner publishes ``end`` before marking the run finished, so re-check once;
                # runs from before Phase 2 (or killed by a restart) have no ``end`` event at all.
                for event in await self._fetch(run_id, after):
                    yield event
                    if event.type == "end":
                        return
                yield Event(after, "end", {"status": "finished", "replayed": True})
                return
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(signal.wait(), timeout=POLL_SECONDS)
