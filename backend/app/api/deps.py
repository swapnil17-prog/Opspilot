from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.db.models import User
from app.db.session import get_session
from app.services.task_runner import TaskRunner

DbSession = Annotated[AsyncSession, Depends(get_session)]


async def ensure_demo_user(db: AsyncSession) -> User:
    email = get_settings().demo_user_email
    user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if user is None:
        user = User(email=email, name="Demo User")
        db.add(user)
        await db.commit()
    return user


async def get_current_user(db: DbSession) -> User:
    """No auth yet (see CLAUDE.md): every request acts as the demo user."""
    return await ensure_demo_user(db)


def get_task_runner(request: Request) -> TaskRunner:
    runner: TaskRunner = request.app.state.task_runner
    return runner


CurrentUser = Annotated[User, Depends(get_current_user)]
Runner = Annotated[TaskRunner, Depends(get_task_runner)]
