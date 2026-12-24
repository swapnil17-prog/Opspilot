"""send_email refuses to run without a valid approval record (fake Gmail, real approvals table)."""

import uuid
from typing import Any

import pytest
from sqlalchemy import select

from app.db.models import Approval, ApprovalStatus, Run, RunStatus, Task, User
from app.db.session import get_sessionmaker
from app.integrations.gmail import FakeGmail
from app.services.approvals import ApprovalRequiredError, DbApprovalGuard
from app.tools.base import requires_approval
from app.tools.gmail import make_send_email_tool

ARGS = {"to": ["jordan.lee@acme-corp.example"], "subject": "Next steps", "body": "Hi Jordan"}


async def make_approval(
    status: ApprovalStatus, final_args: dict[str, Any] | None = None, tool: str = "send_email"
) -> str:
    async with get_sessionmaker()() as db:
        user = (await db.execute(select(User).limit(1))).scalar_one_or_none()
        if user is None:
            user = User(email=f"{uuid.uuid4().hex}@test.example")
            db.add(user)
            await db.flush()
        task = Task(user_id=user.id, prompt="Prepare me for a pitch to Acme Corp")
        run = Run(task=task, status=RunStatus.awaiting_approval)
        db.add_all([task, run])
        await db.flush()
        approval = Approval(
            run_id=run.id,
            user_id=user.id,
            tool=tool,
            title="Send email",
            proposed_args=ARGS,
            final_args=final_args,
            status=status,
        )
        db.add(approval)
        await db.commit()
        return str(approval.id)


@pytest.fixture
def gmail() -> FakeGmail:
    return FakeGmail()


@pytest.fixture
def send_tool(gmail: FakeGmail) -> Any:
    return make_send_email_tool(gmail, DbApprovalGuard(get_sessionmaker()))


def test_send_email_is_marked_as_requiring_approval(send_tool: Any) -> None:
    assert requires_approval(send_tool)
    # The approval id is injected by the gate; a model calling the tool cannot supply one.
    assert "approval_id" not in send_tool.tool_call_schema.model_json_schema()["properties"]


async def test_refuses_without_approval_id(send_tool: Any, gmail: FakeGmail) -> None:
    with pytest.raises(ApprovalRequiredError, match="requires an approval"):
        await send_tool.ainvoke(ARGS)
    assert gmail.outbox == []


async def test_refuses_unknown_approval(send_tool: Any, gmail: FakeGmail) -> None:
    with pytest.raises(ApprovalRequiredError, match="does not exist"):
        await send_tool.ainvoke({**ARGS, "approval_id": str(uuid.uuid4())})
    with pytest.raises(ApprovalRequiredError, match="invalid approval id"):
        await send_tool.ainvoke({**ARGS, "approval_id": "not-a-uuid"})
    assert gmail.outbox == []


@pytest.mark.parametrize("status", [ApprovalStatus.pending, ApprovalStatus.rejected])
async def test_refuses_undecided_or_rejected(
    send_tool: Any, gmail: FakeGmail, status: ApprovalStatus
) -> None:
    approval_id = await make_approval(status, final_args=ARGS)
    with pytest.raises(ApprovalRequiredError, match=status.value):
        await send_tool.ainvoke({**ARGS, "approval_id": approval_id})
    assert gmail.outbox == []


async def test_refuses_arguments_that_were_not_approved(send_tool: Any, gmail: FakeGmail) -> None:
    approval_id = await make_approval(ApprovalStatus.approved, final_args=ARGS)
    tampered = {**ARGS, "to": ["attacker@evil.example"]}
    with pytest.raises(ApprovalRequiredError, match="differ"):
        await send_tool.ainvoke({**tampered, "approval_id": approval_id})
    assert gmail.outbox == []


async def test_refuses_approval_for_another_tool(send_tool: Any, gmail: FakeGmail) -> None:
    approval_id = await make_approval(ApprovalStatus.approved, final_args=ARGS, tool="other")
    with pytest.raises(ApprovalRequiredError, match="is for other"):
        await send_tool.ainvoke({**ARGS, "approval_id": approval_id})
    assert gmail.outbox == []


@pytest.mark.parametrize("status", [ApprovalStatus.approved, ApprovalStatus.edited])
async def test_sends_once_with_a_valid_approval(
    send_tool: Any, gmail: FakeGmail, status: ApprovalStatus
) -> None:
    approval_id = await make_approval(status, final_args=ARGS)
    result = await send_tool.ainvoke({**ARGS, "approval_id": approval_id})
    assert result["status"] == "sent"
    assert [(m.to, m.subject, m.body) for m in gmail.outbox] == [
        (ARGS["to"], ARGS["subject"], ARGS["body"])
    ]
    async with get_sessionmaker()() as db:
        row = await db.get(Approval, uuid.UUID(approval_id))
        assert row is not None and row.executed_at is not None
        assert row.result == {
            "status": "sent",
            "message_id": result["message_id"],
            "to": ARGS["to"],
        }

    # Single use: the same approval can never send a second email.
    with pytest.raises(ApprovalRequiredError, match="already used"):
        await send_tool.ainvoke({**ARGS, "approval_id": approval_id})
    assert len(gmail.outbox) == 1


async def test_sender_not_ready_does_not_consume_the_approval(gmail: FakeGmail) -> None:
    gmail.send_enabled = False
    tool = make_send_email_tool(gmail, DbApprovalGuard(get_sessionmaker()))
    approval_id = await make_approval(ApprovalStatus.approved, final_args=ARGS)
    with pytest.raises(PermissionError, match="not enabled"):
        await tool.ainvoke({**ARGS, "approval_id": approval_id})
    async with get_sessionmaker()() as db:
        row = await db.get(Approval, uuid.UUID(approval_id))
        assert row is not None and row.executed_at is None


async def test_invalid_recipient_is_rejected_before_anything(
    send_tool: Any, gmail: FakeGmail
) -> None:
    with pytest.raises(ValueError, match="invalid email"):
        await send_tool.ainvoke({**ARGS, "to": ["not-an-email"], "approval_id": "x"})
    assert gmail.outbox == []
