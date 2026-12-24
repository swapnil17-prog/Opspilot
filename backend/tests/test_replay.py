"""Replay from a checkpoint with other models, and the side-by-side comparison."""

import uuid
from typing import Any

from sqlalchemy import select

from app.core.config import get_settings
from app.db.models import Memory, Run, UsageRecord
from app.db.session import get_sessionmaker
from app.integrations.gmail import FakeGmail
from app.services.task_runner import DepsFactory, default_deps_factory


def factory(gmail: FakeGmail | None = None) -> DepsFactory:
    settings = get_settings()
    if gmail is not None:
        settings = settings.model_copy(update={"gmail_provider": "fake"})
    return default_deps_factory(settings, get_sessionmaker(), fake_gmail=gmail)


async def run_task(client: Any, app: Any, prompt: str, **body: Any) -> dict[str, Any]:
    resp = await client.post("/api/tasks", json={"prompt": prompt, **body})
    assert resp.status_code == 202, resp.text
    await app.state.task_runner.wait_idle()
    return (await client.get(f"/api/tasks/{resp.json()['id']}")).json()


async def replay(client: Any, app: Any, run_id: str, **body: Any) -> dict[str, Any]:
    resp = await client.post(f"/api/runs/{run_id}/replay", json=body)
    assert resp.status_code == 202, resp.text
    await app.state.task_runner.wait_idle()
    return resp.json()


async def point(client: Any, run_id: str, label: str) -> str:
    points = (await client.get(f"/api/runs/{run_id}/checkpoints")).json()
    return next(p["checkpoint_id"] for p in points if p["label"] == label)


async def test_checkpoints_list_every_routing_decision(make_client: Any) -> None:
    async with make_client(factory()) as (client, app):
        task = await run_task(client, app, "Prepare me for a pitch to Replay Points Co")
        points = (await client.get(f"/api/runs/{task['run']['id']}/checkpoints")).json()
    assert [p["label"] for p in points] == [
        "From the start",
        "Before researcher",
        "Before writer",
        "Before critic",
        "Before writer (revision 1)",
        "Before critic (revision 1)",
    ]
    assert points[0]["checkpoint_id"] is None
    ids = [p["checkpoint_id"] for p in points[1:]]
    assert all(ids) and len(set(ids)) == len(ids)


async def test_replay_with_another_model_makes_a_linked_run(make_client: Any) -> None:
    async with make_client(factory()) as (client, app):
        task = await run_task(client, app, "Prepare me for a pitch to Replay Linked Co")
        original = task["run"]
        checkpoint = await point(client, original["id"], "Before writer")
        brief = await replay(
            client,
            app,
            original["id"],
            checkpoint_id=checkpoint,
            model_overrides={"writer": "fake:fake-demo"},
        )
        shown = (
            await client.get(f"/api/tasks/{task['id']}", params={"run_id": brief["id"]})
        ).json()
        default = (await client.get(f"/api/tasks/{task['id']}")).json()
        trace = (await client.get(f"/api/runs/{brief['id']}/trace")).json()
        comparison = (
            await client.get(f"/api/runs/{original['id']}/compare", params={"with": brief["id"]})
        ).json()

    new = shown["run"]
    assert new["id"] == brief["id"] != original["id"]
    assert new["status"] == "succeeded", new["error"]
    assert new["parent_run_id"] == original["id"]
    assert new["replay_from"]["label"] == "Before writer"
    # Research was carried over, not redone: only later steps ran.
    assert [s["name"] for s in new["steps"]][:2] == ["writer", "critic"]
    assert "researcher" not in {s["name"] for s in new["steps"]}
    assert new["result_data"]["research"] == original["result_data"]["research"]
    # The override took effect, and is what the run reports.
    assert new["result_data"]["models"]["writer"]["model"] == "fake-demo"
    writer = [s for s in trace["spans"] if s["kind"] == "llm" and s["agent"] == "writer"]
    assert writer and {s["model"] for s in writer} == {"fake-demo"}
    # The original is untouched and stays the task's main run.
    assert default["run"] == original
    assert [r["id"] for r in default["runs"]] == [original["id"], new["id"]]

    # Side by side: both count only what happened after the checkpoint.
    a, b = comparison["a"], comparison["b"]
    assert comparison["since"] == "Before writer" and comparison["comparable"] is True
    assert (a["run"]["id"], b["run"]["id"]) == (original["id"], new["id"])
    assert "researcher" not in {u["agent"] for u in a["by_agent"]}
    assert a["calls"] == b["calls"] and a["cost_usd"] < a["total_cost_usd"]
    assert b["cost_usd"] == b["total_cost_usd"]
    assert {u["agent"]: u["models"] for u in a["by_agent"]}["writer"] == ["fake-writer"]
    assert {u["agent"]: u["models"] for u in b["by_agent"]}["writer"] == ["fake-demo"]


async def test_replay_from_the_start_plans_again(make_client: Any) -> None:
    async with make_client(factory()) as (client, app):
        task = await run_task(client, app, "Prepare me for a pitch to Replay Restart Co")
        brief = await replay(client, app, task["run"]["id"])
        shown = (
            await client.get(f"/api/tasks/{task['id']}", params={"run_id": brief["id"]})
        ).json()
        comparison = (
            await client.get(f"/api/runs/{brief['id']}/compare", params={"with": task["run"]["id"]})
        ).json()
    names = [s["name"] for s in shown["run"]["steps"]]
    assert names[0] == "planner" and "researcher" in names
    assert comparison["since"] is None and comparison["comparable"] is True
    # It doesn't recall facts that the original run itself just saved.
    assert task["run"]["result_data"]["memory_saved"]["saved"]
    assert shown["run"]["result_data"]["memories"] == []


async def test_replays_never_write_memory(make_client: Any) -> None:
    async with make_client(factory()) as (client, app):
        task = await run_task(client, app, "Prepare me for a pitch to Replay Memory Co")
        brief = await replay(client, app, task["run"]["id"])
        async with get_sessionmaker()() as db:
            sources = set(
                await db.scalars(
                    select(Memory.source_run_id).where(Memory.company == "Replay Memory Co")
                )
            )
    assert sources == {uuid.UUID(task["run"]["id"])}
    assert uuid.UUID(brief["id"]) not in sources


async def test_replayed_email_needs_its_own_approval(make_client: Any) -> None:
    gmail = FakeGmail()
    async with make_client(factory(gmail)) as (client, app):
        prompt = "Prepare me for a pitch to Replay Mail Co and send a follow-up email"
        task = await run_task(client, app, prompt)
        run_id = task["run"]["id"]
        (first,) = [a for a in (await client.get("/api/approvals")).json() if a["run_id"] == run_id]
        await client.post(f"/api/approvals/{first['id']}/approve", json={})
        await app.state.task_runner.wait_idle()
        assert len(gmail.outbox) == 1

        checkpoint = await point(client, run_id, "Before emailer")
        brief = await replay(client, app, run_id, checkpoint_id=checkpoint)
        assert len(gmail.outbox) == 1  # paused again: the old approval doesn't carry over
        (second,) = [
            a for a in (await client.get("/api/approvals")).json() if a["run_id"] == brief["id"]
        ]
        assert second["status"] == "pending"
        await client.post(f"/api/approvals/{second['id']}/reject", json={})
        await app.state.task_runner.wait_idle()
        shown = (
            await client.get(f"/api/tasks/{task['id']}", params={"run_id": brief["id"]})
        ).json()
    assert len(gmail.outbox) == 1
    assert shown["run"]["status"] == "succeeded"
    assert shown["run"]["result_data"]["email"]["status"] == "rejected"


async def test_replay_keeps_or_replaces_the_original_models(make_client: Any) -> None:
    chosen = {"fast": "fake:fake-demo", "writer": "fake:fake-demo"}
    async with make_client(factory()) as (client, app):
        task = await run_task(
            client,
            app,
            "Prepare me for a pitch to Replay Inherit Co",
            budget_usd=0.2,
            model_overrides=chosen,
        )
        same = await replay(client, app, task["run"]["id"])
        reset = await replay(client, app, task["run"]["id"], model_overrides={})
        async with get_sessionmaker()() as db:

            async def models(run_id: str) -> set[str]:
                query = select(UsageRecord.model).where(UsageRecord.run_id == uuid.UUID(run_id))
                return set(await db.scalars(query))

            run = await db.get(Run, uuid.UUID(same["id"]))
            used, used_after_reset = await models(same["id"]), await models(reset["id"])
    assert task["runs"][0]["model_overrides"] == same["model_overrides"] == chosen
    assert float(run.budget_usd) == 0.2
    assert used == {"fake-demo"}
    assert reset["model_overrides"] == {}
    assert used_after_reset == {"fake-fast", "fake-writer"}


async def test_replay_and_compare_validation(make_client: Any) -> None:
    async with make_client(factory()) as (client, app):
        one = await run_task(client, app, "Research Replay Valid One")
        two = await run_task(client, app, "Research Replay Valid Two")
        run_id = one["run"]["id"]
        url = f"/api/runs/{run_id}/replay"
        foreign = await point(client, two["run"]["id"], "Before researcher")
        bad_checkpoint = await client.post(url, json={"checkpoint_id": foreign})
        bad_model = await client.post(url, json={"model_overrides": {"writer": "nope"}})
        missing = await client.post(f"/api/runs/{uuid.uuid4()}/replay", json={})
        other_task = await client.get(
            f"/api/runs/{run_id}/compare", params={"with": two["run"]["id"]}
        )
        wrong_run = await client.get(f"/api/tasks/{one['id']}", params={"run_id": two["run"]["id"]})
    assert bad_checkpoint.status_code == 422
    assert bad_model.status_code == 422
    assert missing.status_code == 404
    assert other_task.status_code == 422
    assert wrong_run.status_code == 404
