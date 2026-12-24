import uuid
from typing import Any

import pytest

from app.agents.supervisor.graph import SupervisorDeps
from app.llm.models import LLMConfigError
from app.services.task_runner import RunContext
from tests.helpers import RFP_PAGES, make_pdf


async def upload(client: Any, name: str = "rfp.pdf", pages: list[str] = RFP_PAGES) -> dict:
    resp = await client.post(
        "/api/documents", files={"file": (name, make_pdf(pages), "application/pdf")}
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


async def run_task(client: Any, app: Any, prompt: str, document_ids: list[str] = ()) -> dict:
    resp = await client.post(
        "/api/tasks", json={"prompt": prompt, "document_ids": list(document_ids)}
    )
    assert resp.status_code == 202, resp.text
    created = resp.json()
    assert created["run"]["status"] in {"queued", "running", "succeeded"}
    await app.state.task_runner.wait_idle()
    resp = await client.get(f"/api/tasks/{created['id']}")
    assert resp.status_code == 200
    return resp.json()


async def test_hero_prompt_with_pdf_end_to_end(make_client: Any) -> None:
    async with make_client() as (client, app):
        doc = await upload(client)
        task = await run_task(client, app, "Prepare me for a pitch to Acme Corp", [doc["id"]])

    run = task["run"]
    assert run["status"] == "succeeded", run["error"]
    assert run["agent"] == "supervisor"
    assert task["company"] == "Acme Corp"
    assert [d["filename"] for d in task["documents"]] == ["rfp.pdf"]

    data = run["result_data"]
    assert [s["worker"] for s in data["plan"]] == ["researcher", "doc_analyst", "writer", "critic"]
    assert all(s["status"] == "done" for s in data["plan"])
    assert data["route_log"][-1]["to"] == "finalize"
    # Doc answers cite chunks of the uploaded PDF, with page numbers.
    citations = [c for a in data["doc_findings"]["answers"] for c in a["citations"]]
    assert citations and {c["document_id"] for c in citations} == {doc["id"]}
    assert any("250,000" in a["answer"] for a in data["doc_findings"]["answers"])
    # Demo critic asks for one revision, then accepts.
    assert [c["decision"] for c in data["critiques"]] == ["revise", "accept"]
    assert run["result_markdown"].startswith("# Proposal for Acme Corp")
    # Top-level nodes are recorded as steps (the supervisor's routing lives in the plan).
    names = [s["name"] for s in run["steps"]]
    assert names[0] == "planner" and names[-2:] == ["finalize", "memorize"]
    assert names.count("writer") == 2 and "supervisor" not in names


async def test_task_without_documents_skips_doc_analyst(make_client: Any) -> None:
    async with make_client() as (client, app):
        task = await run_task(client, app, "Prepare me for a pitch to Globex")
    plan = task["run"]["result_data"]["plan"]
    assert [s["worker"] for s in plan] == ["researcher", "writer", "critic"]


async def test_list_tasks_returns_latest_first(make_client: Any) -> None:
    async with make_client() as (client, app):
        await run_task(client, app, "Research Globex")
        await run_task(client, app, "Research Initech")
        resp = await client.get("/api/tasks", params={"limit": 2})
    items = resp.json()
    assert [i["company"] for i in items] == ["Initech", "Globex"]
    assert all(i["status"] == "succeeded" for i in items)


async def test_missing_llm_key_fails_run_cleanly(make_client: Any) -> None:
    def broken_factory(ctx: RunContext) -> SupervisorDeps:
        raise LLMConfigError("GROQ_API_KEY is not set")

    async with make_client(broken_factory) as (client, app):
        task = await run_task(client, app, "Prepare me for a pitch to Acme Corp")
        events = await client.get(f"/api/runs/{task['run']['id']}/events")
    assert task["run"]["status"] == "failed"
    assert "GROQ_API_KEY" in task["run"]["error"]
    assert "event: error" in events.text and '"status": "failed"' in events.text


async def test_unknown_document_is_rejected(make_client: Any) -> None:
    async with make_client() as (client, _):
        resp = await client.post(
            "/api/tasks", json={"prompt": "Prepare a pitch", "document_ids": [str(uuid.uuid4())]}
        )
    assert resp.status_code == 422


async def test_unknown_task_is_404(make_client: Any) -> None:
    async with make_client() as (client, _):
        resp = await client.get(f"/api/tasks/{uuid.uuid4()}")
    assert resp.status_code == 404


@pytest.mark.parametrize("prompt", ["", "hi", "x" * 4001])
async def test_prompt_validation(make_client: Any, prompt: str) -> None:
    async with make_client() as (client, _):
        resp = await client.post("/api/tasks", json={"prompt": prompt})
    assert resp.status_code == 422


async def test_health(make_client: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.api.routes import health

    async def ok() -> bool:
        return True

    async def down() -> bool:
        return False

    async with make_client() as (client, _):
        monkeypatch.setattr(health, "mongo_ping", ok)
        resp = await client.get("/api/health")
        assert resp.status_code == 200
        assert resp.json() == {"status": "ok", "postgres": "ok", "mongo": "ok"}

        monkeypatch.setattr(health, "mongo_ping", down)
        resp = await client.get("/api/health")
        assert resp.status_code == 503
        assert resp.json()["mongo"] == "error"
