"""Long-term memory: facts saved at run end, recalled at the start of the next run on the same
company, deduplicated, and gone from recall once deleted."""

import uuid
from typing import Any

import pytest

from app.core.config import EMBEDDING_DIM
from app.db.models import Memory, User
from app.db.session import get_sessionmaker
from app.llm.embeddings import HashingEmbeddings
from app.services.memory import FactIn, MemoryStore, company_key
from tests.helpers import scripted_llm


def store() -> MemoryStore:
    return MemoryStore(get_sessionmaker(), lambda: HashingEmbeddings(EMBEDDING_DIM), 0.92)


async def new_user() -> uuid.UUID:
    async with get_sessionmaker()() as db:
        user = User(email=f"{uuid.uuid4().hex}@test.example")
        db.add(user)
        await db.commit()
        return user.id


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("Acme Corp", "acme"),
        ("ACME Corporation", "acme"),
        ("acme", "acme"),
        ("The Globex Corporation, Inc.", "globex"),
        ("Johnson & Johnson", "johnson and johnson"),
        ("Co", "co"),  # never strips to nothing
    ],
)
def test_company_key(name: str, key: str) -> None:
    assert company_key(name) == key


async def test_save_dedupes_and_recall_is_scoped_to_user_and_company() -> None:
    s, user, other_user = store(), await new_user(), await new_user()
    first = await s.save(
        user,
        "Acme Corp",
        [
            FactIn("Acme Corp is headquartered in Austin, Texas.", "profile"),
            FactIn("Jane Doe is Acme Corp's CEO.", "people"),
            FactIn("Acme needs SAP integration for its three plants.", "needs"),
        ],
        None,
    )
    assert len(first.saved) == 3 and first.duplicates == 0
    again = await s.save(
        user,
        "ACME Corporation",  # same company, other spelling
        [
            FactIn("Acme Corp is headquartered in Austin, Texas"),  # same text
            FactIn("Jane Doe is Acme Corp's CEO!"),  # near-identical meaning
            FactIn("Acme Corp. plans a pilot in 6 weeks.", "commercial"),
            FactIn("ACME plans a pilot in 6 weeks"),  # same fact, company spelled differently
        ],
        None,
    )
    assert len(again.saved) == 1 and again.duplicates == 3
    await s.save(other_user, "Acme Corp", [FactIn("Other user's private note about Acme.")], None)
    await s.save(user, "Globex", [FactIn("Globex raised a Series C.")], None)

    recalled = await s.recall(user, "acme", "SAP integration requirements", k=2)
    assert len(recalled) == 2
    assert recalled[0]["fact"] == "Acme needs SAP integration for its three plants."
    assert all("Globex" not in m["fact"] and "Other user" not in m["fact"] for m in recalled)
    all_acme = await s.recall(user, "Acme Corp", "anything", k=10)
    assert len(all_acme) == 4
    async with get_sessionmaker()() as db:
        top = await db.get(Memory, uuid.UUID(recalled[0]["id"]))
        assert top is not None and top.recall_count == 2 and top.last_recalled_at is not None


# --- through the whole graph and API -----------------------------------------------------------


async def run(client: Any, app: Any, prompt: str) -> dict[str, Any]:
    resp = await client.post("/api/tasks", json={"prompt": prompt})
    assert resp.status_code == 202, resp.text
    await app.state.task_runner.wait_idle()
    return (await client.get(f"/api/tasks/{resp.json()['id']}")).json()


def unique_company() -> str:
    """Tests share one database: a fresh company name keeps each test's memories its own."""
    return f"Zeta{uuid.uuid4().hex[:6].upper()} Corp"


async def test_second_run_recalls_facts_and_deleted_ones_are_forgotten(make_client: Any) -> None:
    acme, globex = unique_company(), unique_company()
    async with make_client() as (client, app):
        first = await run(client, app, f"Prepare me for a pitch to {acme}")
        memories = (await client.get("/api/memories", params={"company": acme})).json()
        companies = (await client.get("/api/memories/companies")).json()

        second = await run(client, app, f"Draft a renewal proposal for {acme}")
        other = await run(client, app, f"Prepare me for a pitch to {globex}")

        # Forget one fact: it must not come back in the next run.
        forgotten = next(m for m in memories if "CEO" in m["fact"])
        deleted = await client.delete(f"/api/memories/{forgotten['id']}")
        missing = await client.delete(f"/api/memories/{forgotten['id']}")
        third = await run(client, app, f"Prepare me for a pitch to {acme}")
        search = (await client.get("/api/memories", params={"q": "austin", "company": acme})).json()

    # Run 1: nothing known yet; facts extracted at the end and saved with their source run.
    r1 = first["run"]["result_data"]
    assert r1["memories"] == []
    assert len(r1["memory_saved"]["saved"]) >= 4
    assert "## From earlier runs" not in first["run"]["result_markdown"]
    assert {m["source_task_id"] for m in memories} == {first["id"]}
    assert all(m["company"] == acme for m in memories)
    key = acme.split()[0].lower()
    (listed,) = [c for c in companies if c["company_key"] == key]
    assert listed["company"] == acme and listed["count"] == len(memories)

    # Run 2, same company: the facts are recalled into state, used, and shown in the report.
    r2 = second["run"]["result_data"]
    recalled = {m["fact"] for m in r2["memories"]}
    assert recalled == {m["fact"] for m in memories}
    report = second["run"]["result_markdown"]
    assert "## From earlier runs" in report and all(f in report for f in recalled)
    # Nothing new was learned the second time (the extractor is told what is already known).
    assert r2["memory_saved"]["saved"] == []

    # Another company recalls nothing about the first one.
    assert other["run"]["result_data"]["memories"] == []

    # Run 3, after deleting a fact: it is not recalled (and, being in the evidence, re-learned).
    assert deleted.status_code == 204 and missing.status_code == 404
    r3 = third["run"]["result_data"]
    assert forgotten["fact"] not in {m["fact"] for m in r3["memories"]}
    assert len(r3["memories"]) == len(memories) - 1
    assert [m["fact"] for m in r3["memory_saved"]["saved"]] == [forgotten["fact"]]
    assert [m["fact"] for m in search] == [m["fact"] for m in memories if "Austin" in m["fact"]]


async def test_recalled_facts_reach_the_writer_prompt(make_client: Any) -> None:
    from app.core.config import get_settings
    from app.services.task_runner import RunContext, default_deps_factory

    prompts: list[str] = []
    base = default_deps_factory(get_settings(), get_sessionmaker())

    def factory(ctx: RunContext) -> Any:
        deps = base(ctx)

        def write(messages: list[Any]) -> str:
            prompts.append(str(messages[-1].content))
            return "# Proposal\n\n## Next steps\n1. Call"

        deps.writer_llm = scripted_llm()
        deps.writer_llm.respond = write  # type: ignore[attr-defined]
        return deps

    async with make_client(factory) as (client, app):
        name = unique_company()
        await run(client, app, f"Prepare me for a pitch to {name}")
        await run(client, app, f"Prepare me for a pitch to {name}")
    assert "(nothing remembered yet)" in prompts[0]
    memory_section = prompts[-1].split("## What we already know from earlier runs")[1]
    assert f"{name} builds workflow software" in memory_section


async def test_delete_all_memories_for_a_company(make_client: Any) -> None:
    async with make_client() as (client, app):
        name = unique_company()  # "ZetaXXXXXX Corp"
        await run(client, app, f"Prepare me for a pitch to {name}")
        resp = await client.delete(
            "/api/memories", params={"company": name.replace("Corp", "Inc.")}
        )
        left = (await client.get("/api/memories", params={"company": name.lower()})).json()
    assert resp.json()["deleted"] >= 4 and left == []


async def test_memory_failure_never_fails_the_run(make_client: Any) -> None:
    from app.core.config import get_settings
    from app.services.task_runner import RunContext, default_deps_factory

    base = default_deps_factory(get_settings(), get_sessionmaker())

    def factory(ctx: RunContext) -> Any:
        deps = base(ctx)
        assert deps.memory is not None

        async def broken(*_: Any) -> Any:
            raise RuntimeError("vector store down")

        deps.memory.recall = broken
        deps.memory.save = broken
        return deps

    async with make_client(factory) as (client, app):
        task = await run(client, app, "Prepare me for a pitch to Umbrella")
    assert task["run"]["status"] == "succeeded"
    assert task["run"]["result_data"]["memories"] == []
    assert task["run"]["result_data"]["memory_saved"]["error"] == "vector store down"
