import uuid

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.deps import CurrentUser, DbSession, Runner
from app.core.config import get_settings
from app.db.models import Document, DocumentStatus, Run, Task
from app.schemas.documents import DocumentOut
from app.schemas.tasks import RunBrief, RunOut, TaskCreate, TaskOut, TaskSummary

router = APIRouter(prefix="/tasks", tags=["tasks"])


def _main_run(task: Task) -> Run | None:
    """The task's own run. Replays are side experiments, shown only when asked for."""
    own = [r for r in task.runs if r.replay_from is None]
    return own[-1] if own else (task.runs[-1] if task.runs else None)


def _to_out(task: Task, run_id: uuid.UUID | None = None) -> TaskOut:
    if run_id is None:
        run = _main_run(task)
    else:
        run = next((r for r in task.runs if r.id == run_id), None)
        if run is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Run not found for this task")
    return TaskOut(
        id=task.id,
        prompt=task.prompt,
        company=task.company,
        created_at=task.created_at,
        documents=[DocumentOut.model_validate(d) for d in task.documents],
        run=RunOut.model_validate(run) if run else None,
        runs=[RunBrief.model_validate(r) for r in task.runs],
        eval_fixture=task.eval_fixture,
    )


async def _load_task(db: DbSession, task_id: uuid.UUID, user_id: uuid.UUID) -> Task:
    task = (
        await db.execute(
            select(Task)
            .where(Task.id == task_id, Task.user_id == user_id)
            .options(selectinload(Task.runs).selectinload(Run.steps), selectinload(Task.documents))
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    return task


@router.post("", status_code=status.HTTP_202_ACCEPTED, response_model=TaskOut)
async def create_task(
    body: TaskCreate, db: DbSession, user: CurrentUser, runner: Runner
) -> TaskOut:
    documents: list[Document] = []
    if body.document_ids:
        ids = list(dict.fromkeys(body.document_ids))
        documents = list(
            (
                await db.execute(
                    select(Document).where(
                        Document.id.in_(ids),
                        Document.user_id == user.id,
                        Document.status == DocumentStatus.ready,
                    )
                )
            ).scalars()
        )
        if len(documents) != len(ids):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown document id(s)")
    task = Task(
        user_id=user.id,
        prompt=body.prompt.strip(),
        documents=documents,
        budget_usd=body.budget_usd,
        model_overrides=body.model_overrides or None,
    )
    run = Run(
        task=task,
        agent="supervisor",
        budget_usd=body.budget_usd or get_settings().default_budget_usd,
        model_overrides=body.model_overrides or None,
    )
    db.add_all([task, run])
    await db.commit()
    runner.submit(run.id)
    return _to_out(await _load_task(db, task.id, user.id))


@router.get("", response_model=list[TaskSummary])
async def list_tasks(
    db: DbSession, user: CurrentUser, limit: int = Query(20, ge=1, le=100)
) -> list[TaskSummary]:
    tasks = (
        await db.execute(
            select(Task)
            .where(Task.user_id == user.id, Task.eval_fixture.is_(None))
            .order_by(Task.created_at.desc())
            .limit(limit)
            .options(selectinload(Task.runs))
        )
    ).scalars()
    return [
        TaskSummary(
            id=t.id,
            prompt=t.prompt,
            company=t.company,
            created_at=t.created_at,
            status=run.status if run else None,
            cost_usd=float(run.cost_usd) if run else None,
        )
        for t, run in ((t, _main_run(t)) for t in tasks)
    ]


@router.get("/{task_id}", response_model=TaskOut)
async def get_task(
    task_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    run_id: uuid.UUID | None = Query(None, description="Show this run (e.g. a replay)"),
) -> TaskOut:
    return _to_out(await _load_task(db, task_id, user.id), run_id)
