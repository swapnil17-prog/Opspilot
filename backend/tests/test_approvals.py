"""Human-in-the-loop through the API: pause at interrupt(), approve / edit / reject, resume, and
survive an API restart while paused (durable checkpointer)."""

import os
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, select

from app.core.config import Settings, get_settings
from app.db.models import Approval, RunEvent, UsageRecord
from app.db.session import get_sessionmaker
from app.integrations.gmail import FakeGmail
from app.services.task_runner import DepsFactory, RunContext, default_deps_factory
from tests.helpers import scripted_llm
from tests.test_events import parse_sse

PROMPT = "Prepare me for a pitch to Acme Corp and send a follow-up email to their team"
JORDAN = "jordan.lee@acme-corp.example"


def fake_gmail_factory(gmail: FakeGmail, settings: Settings | None = None) -> DepsFactory:
    settings = (settings or get_settings()).model_copy(update={"gmail_provider": "fake"})
    return default_deps_factory(settings, get_sessionmaker(), fake_gmail=gmail)


async def start_paused(client: Any, app: Any, prompt: str = PROMPT) -> tuple[dict, dict]:
    resp = await client.post("/api/tasks", json={"prompt": prompt})
    assert resp.status_code == 202, resp.text
    await app.state.task_runner.wait_idle()
    task = (await client.get(f"/api/tasks/{resp.json()['id']}")).json()
    assert task["run"]["status"] == "awaiting_approval", task["run"]["error"]
    pending = (await client.get("/api/approvals", params={"status": "pending"})).json()
    (approval,) = [a for a in pending if a["run_id"] == task["run"]["id"]]
    return task, approval


async def finish(client: Any, app: Any, task: dict) -> dict:
    await app.state.task_runner.wait_idle()
    return (await client.get(f"/api/tasks/{task['id']}")).json()


@pytest.fixture
def gmail() -> FakeGmail:
    return FakeGmail()


# --- pausing ----------------------------------------------------------------------------------


async def test_run_pauses_before_sending(make_client: Any, gmail: FakeGmail) -> None:
    async with make_client(fake_gmail_factory(gmail)) as (client, app):
        task, approval = await start_paused(client, app)

    run = task["run"]
    assert gmail.outbox == []  # nothing sent while waiting
    assert approval["tool"] == "send_email" and approval["status"] == "pending"
    assert approval["proposed_args"]["to"] == [JORDAN]  # recipient from the inbox analyst
    assert approval["company"] == "Acme Corp"
    assert approval["context"]["sender_ready"] is True
    plan = {s["worker"]: s["status"] for s in run["result_data"]["plan"]}
    assert plan == {
        "researcher": "done",
        "inbox_analyst": "done",
        "writer": "done",
        "critic": "done",
        "emailer": "running",
    }
    # The inbox was read (read-only search), and its findings fed the draft.
    assert gmail.queries == ['"Acme Corp" newer_than:180d']
    inbox = run["result_data"]["inbox"]
    assert inbox["thread_count"] == 2 and inbox["findings"]["action_items"]
    assert {s["name"]: s["status"] for s in run["steps"]}["emailer"] == "waiting"
    assert run["finished_at"] is None


async def test_paused_run_streams_an_approval_event(make_client: Any, gmail: FakeGmail) -> None:
    async with make_client(fake_gmail_factory(gmail)) as (client, app):
        task, approval = await start_paused(client, app)
        # A paused run's SSE stream stays open (the run isn't finished), and the in-process test
        # client buffers whole responses, so read the persisted events the stream replays.
        async with get_sessionmaker()() as db:
            rows = (
                await db.scalars(
                    select(RunEvent)
                    .where(RunEvent.run_id == uuid.UUID(task["run"]["id"]))
                    .order_by(RunEvent.seq)
                )
            ).all()
        # After the decision the same stream carries the rest of the run and ends.
        await client.post(f"/api/approvals/{approval['id']}/approve", json={})
        await app.state.task_runner.wait_idle()
        events = parse_sse((await client.get(f"/api/runs/{task['run']['id']}/events")).text)

    (event,) = [r.data for r in rows if r.type == "approval"]
    assert event["id"] == approval["id"] and event["args"]["to"] == [JORDAN]
    assert (rows[-1].type, rows[-1].data["status"]) == ("run_status", "awaiting_approval")
    types = [e["event"] for e in events]
    assert types.index("approval") < types.index("approval_decision") < types.index("email")
    assert types[-1] == "end" and events[-1]["data"]["status"] == "succeeded"


# --- decisions --------------------------------------------------------------------------------


async def test_approve_sends_the_proposed_email(make_client: Any, gmail: FakeGmail) -> None:
    async with make_client(fake_gmail_factory(gmail)) as (client, app):
        task, approval = await start_paused(client, app)
        resp = await client.post(f"/api/approvals/{approval['id']}/approve", json={})
        assert resp.status_code == 202 and resp.json()["status"] == "approved"
        task = await finish(client, app, task)
        decided = (await client.get(f"/api/approvals/{approval['id']}")).json()

    run = task["run"]
    assert run["status"] == "succeeded"
    (sent,) = gmail.outbox
    assert sent.to == [JORDAN]
    assert (sent.subject, sent.body) == (
        approval["proposed_args"]["subject"],
        approval["proposed_args"]["body"],
    )
    email = run["result_data"]["email"]
    assert email["status"] == "sent" and email["message_id"] == sent.id
    # The human decision is part of graph state.
    (decision,) = run["result_data"]["approvals"]
    assert decision == {
        "approval_id": approval["id"],
        "action": "approve",
        "args": approval["proposed_args"],
        "comment": None,
    }
    assert decided["executed_at"] and decided["result"]["message_id"] == sent.id
    plan = {s["worker"]: s for s in run["result_data"]["plan"]}
    assert plan["emailer"]["status"] == "done" and JORDAN in plan["emailer"]["summary"]
    assert {s["name"]: s["status"] for s in run["steps"]}["emailer"] == "succeeded"


async def test_edit_sends_the_edited_text(make_client: Any, gmail: FakeGmail) -> None:
    edited = {"subject": "Pilot proposal for Acme", "body": "Hi Jordan,\n\nEdited by a human."}
    async with make_client(fake_gmail_factory(gmail)) as (client, app):
        task, approval = await start_paused(client, app)
        resp = await client.post(
            f"/api/approvals/{approval['id']}/edit",
            json={"args": edited, "comment": "shorter"},
        )
        assert resp.status_code == 202, resp.text
        assert resp.json()["final_args"] == {"to": [JORDAN], **edited}
        task = await finish(client, app, task)

    (sent,) = gmail.outbox
    assert (sent.to, sent.subject, sent.body) == ([JORDAN], edited["subject"], edited["body"])
    run = task["run"]
    assert run["status"] == "succeeded"
    assert run["result_data"]["email"]["action"] == "edit"
    assert run["result_data"]["approvals"][0]["comment"] == "shorter"
    assert (
        "edited by you"
        in {s["worker"]: s for s in run["result_data"]["plan"]}["emailer"]["summary"]
    )


async def test_reject_skips_sending_and_the_run_completes(
    make_client: Any, gmail: FakeGmail
) -> None:
    async with make_client(fake_gmail_factory(gmail)) as (client, app):
        task, approval = await start_paused(client, app)
        resp = await client.post(
            f"/api/approvals/{approval['id']}/reject", json={"comment": "Not yet"}
        )
        assert resp.status_code == 202 and resp.json()["status"] == "rejected"
        task = await finish(client, app, task)
        decided = (await client.get(f"/api/approvals/{approval['id']}")).json()

    assert gmail.outbox == []
    run = task["run"]
    assert run["status"] == "succeeded"
    assert run["result_markdown"].startswith("# Proposal for Acme Corp")
    assert run["result_data"]["email"]["status"] == "rejected"
    assert run["result_data"]["approvals"][0]["action"] == "reject"
    assert decided["executed_at"] is None and decided["comment"] == "Not yet"


async def test_a_decision_can_only_be_made_once(make_client: Any, gmail: FakeGmail) -> None:
    async with make_client(fake_gmail_factory(gmail)) as (client, app):
        task, approval = await start_paused(client, app)
        first = await client.post(f"/api/approvals/{approval['id']}/approve", json={})
        again = await client.post(f"/api/approvals/{approval['id']}/approve", json={})
        other = await client.post(f"/api/approvals/{approval['id']}/reject", json={})
        await finish(client, app, task)
    assert first.status_code == 202
    assert again.status_code == 409 and other.status_code == 409
    assert len(gmail.outbox) == 1


async def test_invalid_edits_are_rejected_and_leave_it_pending(
    make_client: Any, gmail: FakeGmail
) -> None:
    async with make_client(fake_gmail_factory(gmail)) as (client, app):
        task, approval = await start_paused(client, app)
        url = f"/api/approvals/{approval['id']}/edit"
        bad_to = await client.post(url, json={"args": {"to": ["nope"]}})
        unknown = await client.post(url, json={"args": {"bcc": ["x@y.example"]}})
        empty = await client.post(url, json={"args": {"body": ""}})
        still = (await client.get(f"/api/approvals/{approval['id']}")).json()
        listed = (await client.get(f"/api/tasks/{task['id']}")).json()
    assert bad_to.status_code == 422 and "invalid email" in bad_to.json()["detail"]
    assert unknown.status_code == 422 and "bcc" in unknown.json()["detail"]
    assert empty.status_code == 422
    assert still["status"] == "pending"
    assert listed["run"]["status"] == "awaiting_approval"
    assert gmail.outbox == []


async def test_draft_without_recipient_must_be_edited(make_client: Any, gmail: FakeGmail) -> None:
    def no_recipient(_: Any) -> dict[str, Any]:
        return {"to": ["invented@made-up.example"], "subject": "Hello", "body": "Hi"}

    base = fake_gmail_factory(gmail)

    def factory(ctx: RunContext) -> Any:
        deps = base(ctx)
        assert deps.emailer is not None
        deps.emailer.llm = scripted_llm(EmailDraft=no_recipient)
        return deps

    async with make_client(factory) as (client, app):
        task, approval = await start_paused(client, app)
        # The made-up address was dropped: only known contacts may be proposed.
        assert approval["proposed_args"]["to"] == []
        approve = await client.post(f"/api/approvals/{approval['id']}/approve", json={})
        edit = await client.post(
            f"/api/approvals/{approval['id']}/edit", json={"args": {"to": [JORDAN]}}
        )
        task = await finish(client, app, task)
    assert approve.status_code == 422 and "recipient" in approve.json()["detail"]
    assert edit.status_code == 202
    assert [m.to for m in gmail.outbox] == [[JORDAN]]
    assert task["run"]["status"] == "succeeded"


async def test_unknown_approval_is_404(make_client: Any) -> None:
    async with make_client() as (client, _):
        resp = await client.post(f"/api/approvals/{uuid.uuid4()}/approve", json={})
    assert resp.status_code == 404


async def test_no_email_step_unless_asked(make_client: Any, gmail: FakeGmail) -> None:
    async with make_client(fake_gmail_factory(gmail)) as (client, app):
        resp = await client.post("/api/tasks", json={"prompt": "Prepare me for a pitch to Globex"})
        await app.state.task_runner.wait_idle()
        task = (await client.get(f"/api/tasks/{resp.json()['id']}")).json()
    assert task["run"]["status"] == "succeeded"
    workers = [s["worker"] for s in task["run"]["result_data"]["plan"]]
    assert workers == ["researcher", "inbox_analyst", "writer", "critic"]
    assert gmail.outbox == []


# --- surviving a restart ----------------------------------------------------------------------

BACKENDS = ["sqlite"] + (["postgres"] if os.environ.get("TEST_POSTGRES_URL") else [])


@pytest.fixture(params=BACKENDS)
def durable_settings(request: pytest.FixtureRequest, tmp_path: Path) -> Settings:
    """A durable LangGraph checkpointer: Postgres (as in production) when TEST_POSTGRES_URL is
    set, otherwise SQLite so the restart test also runs without Docker."""
    base = get_settings()
    if request.param == "postgres":
        return base.model_copy(
            update={"checkpointer": "postgres", "database_url": os.environ["TEST_POSTGRES_URL"]}
        )
    return base.model_copy(
        update={"checkpointer": "sqlite", "checkpoint_sqlite_path": str(tmp_path / "cp.db")}
    )


@pytest.mark.parametrize("action", ["approve", "edit", "reject"])
async def test_paused_run_survives_api_restart(
    make_client: Callable[..., Any], gmail: FakeGmail, durable_settings: Settings, action: str
) -> None:
    # 1) Start a run; it pauses for approval. Then shut the whole app down.
    async with make_client(fake_gmail_factory(gmail, durable_settings), durable_settings) as (
        client,
        app,
    ):
        task, approval = await start_paused(client, app)
        assert not app.state.task_runner._tasks  # nothing is held in memory while waiting

    # 2) A brand-new app (new runner, new checkpointer connection) picks it up.
    async with make_client(fake_gmail_factory(gmail, durable_settings), durable_settings) as (
        client,
        app,
    ):
        after_restart = (await client.get(f"/api/tasks/{task['id']}")).json()
        assert after_restart["run"]["status"] == "awaiting_approval"  # not marked failed
        body: dict[str, Any] = {"comment": "after restart"}
        if action == "edit":
            body["args"] = {"body": "Edited after the restart."}
        resp = await client.post(f"/api/approvals/{approval['id']}/{action}", json=body)
        assert resp.status_code == 202, resp.text
        task = await finish(client, app, task)

    run = task["run"]
    assert run["status"] == "succeeded", run["error"]
    assert run["result_data"]["approvals"][0]["action"] == action
    assert run["result_data"]["approvals"][0]["comment"] == "after restart"
    if action == "reject":
        assert gmail.outbox == []
        assert run["result_data"]["email"]["status"] == "rejected"
    else:
        (sent,) = gmail.outbox
        assert sent.to == [JORDAN]
        expected = (
            "Edited after the restart." if action == "edit" else approval["proposed_args"]["body"]
        )
        assert sent.body == expected
    # Resumed from the checkpoint: work done before the pause was not redone.
    async with get_sessionmaker()() as db:
        calls = dict(
            (
                await db.execute(
                    select(UsageRecord.agent, func.count())
                    .where(UsageRecord.run_id == uuid.UUID(run["id"]))
                    .group_by(UsageRecord.agent)
                )
            ).all()
        )
        decided = await db.get(Approval, uuid.UUID(approval["id"]))
        total = await db.scalar(
            select(func.sum(UsageRecord.cost_usd)).where(UsageRecord.run_id == uuid.UUID(run["id"]))
        )
    assert calls["emailer"] == 1  # the draft was written once, before the restart
    assert calls["researcher"] == 2 and calls["inbox_analyst"] == 1
    assert decided is not None and decided.decided_at is not None
    # One cost total across the pause: the resumed tracer continued from the stored total.
    assert run["cost_usd"] == pytest.approx(float(total), abs=1e-8)
