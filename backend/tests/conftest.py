"""Test setup: SQLite DB, in-memory checkpointer, fake LLM and fake tools. No network."""

import os
import tempfile
from collections.abc import AsyncIterator, Callable
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="opspilot-tests-"))
os.environ.update(
    {
        "APP_ENV": "test",
        "DATABASE_URL": f"sqlite+aiosqlite:///{(_TMP / 'test.db').as_posix()}",
        "MONGO_URL": "mongodb://127.0.0.1:1",  # never reachable; Mongo is mocked where needed
        "CHECKPOINTER": "memory",
        "LLM_PROVIDER": "fake",
        "SEARCH_PROVIDER": "fake",
        "EMBEDDING_PROVIDER": "fake",
        "MONGO_ENABLED": "false",
        "GMAIL_PROVIDER": "disabled",  # Phase 4 tests opt in with a FakeGmail
    }
)

import httpx  # noqa: E402
import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402

from app.core.config import Settings, get_settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.session import init_engine  # noqa: E402
from app.main import create_app  # noqa: E402
from app.services.task_runner import DepsFactory  # noqa: E402

get_settings.cache_clear()


@pytest.fixture(scope="session", autouse=True)
async def _create_schema() -> AsyncIterator[None]:
    engine = init_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield


@pytest.fixture
def make_client() -> Callable[..., object]:
    """Factory: build an app (default deps = fake providers from the env) and yield a client."""

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def _make(
        deps_factory: DepsFactory | None = None,
        settings: Settings | None = None,
    ) -> AsyncIterator[tuple[httpx.AsyncClient, FastAPI]]:
        app = create_app(settings or get_settings(), deps_factory=deps_factory)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                yield client, app

    return _make
