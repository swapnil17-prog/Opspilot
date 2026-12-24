import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.agents.checkpointer import open_checkpointer
from app.api.deps import ensure_demo_user
from app.api.routes import (
    approvals,
    documents,
    evals,
    health,
    integrations,
    memories,
    models,
    replays,
    runs,
    tasks,
    usage,
)
from app.core.config import Settings, get_settings
from app.db.session import dispose_engine, get_sessionmaker
from app.evals.harness import fail_orphaned_evals
from app.mongo import close_mongo
from app.observability.spans import MongoSpanStore, make_span_store
from app.services.events import EventBus
from app.services.task_runner import (
    DepsFactory,
    TaskRunner,
    default_deps_factory,
    fail_orphaned_runs,
)

log = logging.getLogger("opspilot")


def create_app(
    settings: Settings | None = None, deps_factory: DepsFactory | None = None
) -> FastAPI:
    settings = settings or get_settings()
    logging.basicConfig(
        level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        sessionmaker = get_sessionmaker()
        async with sessionmaker() as db:
            await ensure_demo_user(db)
        if orphaned := await fail_orphaned_runs(sessionmaker):
            log.warning("Marked %d interrupted runs as failed", orphaned)
        if orphaned := await fail_orphaned_evals(sessionmaker):
            log.warning("Marked %d interrupted eval runs as failed", orphaned)
        spans = make_span_store(settings)
        if isinstance(spans, MongoSpanStore):
            await spans.ensure_indexes()
        async with open_checkpointer(settings) as checkpointer:
            runner = TaskRunner(
                sessionmaker,
                checkpointer,
                deps_factory or default_deps_factory(settings, sessionmaker),
                EventBus(sessionmaker),
                spans,
                settings,
            )
            app.state.task_runner = runner
            yield
            await runner.shutdown()
        await close_mongo()
        await dispose_engine()

    app = FastAPI(title="OpsPilot API", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(health.router, prefix="/api")
    app.include_router(tasks.router, prefix="/api")
    app.include_router(runs.router, prefix="/api")
    app.include_router(documents.router, prefix="/api")
    app.include_router(usage.router, prefix="/api")
    app.include_router(approvals.router, prefix="/api")
    app.include_router(integrations.router, prefix="/api")
    app.include_router(memories.router, prefix="/api")
    app.include_router(models.router, prefix="/api")
    app.include_router(replays.router, prefix="/api")
    app.include_router(evals.router, prefix="/api")
    return app


app = create_app()
