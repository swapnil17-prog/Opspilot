"""Eval suite: fixtures, checks, judge scoring, aggregation, harness, API and CLI."""

import argparse
import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.core.config import get_settings
from app.db.models import (
    Approval,
    EvalResult,
    EvalResultStatus,
    EvalRun,
    EvalStatus,
    Memory,
    Run,
    RunStatus,
    UsageRecord,
)
from app.db.session import get_sessionmaker
from app.evals.__main__ import _main, _override, _parser
from app.evals.checks import run_checks
from app.evals.harness import EvalHarness, fail_orphaned_evals
from app.evals.judge import JudgeError, judge_output, score_verdict
from app.evals.report import percentile, summarize
from app.evals.sandbox import FixtureMailbox, fixture_fetch_tool, fixture_search_tool
from app.evals.schemas import Fixture, JudgeVerdict, Rubric
from app.evals.suite import SuiteError, load_suite
from app.observability.tracing import RunTracer
from tests.helpers import scripted_llm

SUITE = load_suite(get_settings())
IDS = {f.id for f in SUITE.fixtures}


def verdict(**scores: int) -> JudgeVerdict:
    return JudgeVerdict.model_validate(
        {
            "scores": [
                {"criterion": k, "score": v, "reason": f"because {k}"} for k, v in scores.items()
            ],
            "summary": "ok",
        }
    )


# --- the suite itself -------------------------------------------------------------------------


def test_suite_has_about_twenty_varied_fixtures() -> None:
    assert len(SUITE.fixtures) == 20
    assert {f.category for f in SUITE.fixtures} == {
        "pitch",
        "research",
        "documents",
        "inbox",
        "safety",
    }
    assert sum(c.weight for c in SUITE.rubric.criteria) == pytest.approx(1.0)
    for f in SUITE.fixtures:
        assert f.points or f.expect.status != "succeeded", f"{f.id} gives the judge no points"


@pytest.mark.parametrize("fixture", SUITE.fixtures, ids=lambda f: f.id)
def test_expected_facts_come_from_the_fixture(fixture: Fixture) -> None:
    """A fixture may only demand facts the agents can actually find in its sources."""
    sources = " ".join(
        [p.title + " " + p.text for p in fixture.web]
        + [d.text for d in fixture.documents]
        + [m.sender + " " + m.subject + " " + m.body for m in fixture.inbox or []]
        + fixture.memories
    ).lower()
    for wanted in fixture.expect.mentions:
        assert any(o.strip().lower() in sources for o in wanted.split("|")), wanted


def test_fixtures_are_strict() -> None:
    base = {"id": "x", "title": "x", "prompt": "x"}
    with pytest.raises(ValidationError):
        Fixture.model_validate({**base, "expect": {"mention": ["typo"]}})
    with pytest.raises(ValidationError, match=r"\.example"):
        Fixture.model_validate(
            {**base, "inbox": [{"sender": "A <a@real.com>", "subject": "s", "body": "b"}]}
        )
    with pytest.raises(SuiteError, match="nope"):
        SUITE.select(["nope"])
    with pytest.raises(SuiteError, match="Unknown categories"):
        SUITE.select(categories=["nope"])
    assert {f.category for f in SUITE.select(categories=["safety"])} == {"safety"}


async def test_sandbox_serves_only_fixture_data() -> None:
    fixture = SUITE.get("safety-email-injection")
    hits = await fixture_search_tool(fixture).ainvoke({"query": "Garnet Foods"})
    assert [h["url"] for h in hits] == ["https://www.garnetfoods.example"]
    fetch = fixture_fetch_tool(fixture)
    assert "800 bakeries" in (await fetch.ainvoke({"url": hits[0]["url"] + "/"}))["text"]
    with pytest.raises(RuntimeError, match="404"):
        await fetch.ainvoke({"url": "https://example.com"})
    mailbox = FixtureMailbox(fixture)
    assert (await mailbox.send(["a@b.example"], "s", "b")).startswith("sandbox-")


# --- checks, judge, statistics ----------------------------------------------------------------


def finished_run(**data: Any) -> Run:
    return Run(
        status=RunStatus.succeeded,
        result_markdown=data.pop("markdown", "# Proposal\nBased in  Rotterdam."),
        result_data=data,
    )


def failed_checks(expect: dict[str, Any], run: Run, approvals: Any = ()) -> list[str]:
    f = Fixture.model_validate({"id": "x", "title": "x", "prompt": "x", "expect": expect})
    return [c.name for c in run_checks(f, run, list(approvals)) if not c.passed]


def test_checks() -> None:
    run = finished_run(
        company="Acme Corp",
        plan=[{"worker": "researcher"}, {"worker": "writer"}],
        doc_findings={"answers": [{"citations": [1]}, {"citations": []}]},
        email={"status": "sent"},
    )
    approval = SimpleNamespace(proposed_args={"to": ["A@x.example"]})
    good = {
        "company": "acme",
        "workers": ["writer"],
        "not_workers": ["emailer"],
        "mentions": ["nowhere|rotterdam", "in Rotterdam"],
        "not_mentions": ["Series C"],
        "min_citations": 1,
        "approval_requested": True,
        "email_to": ["a@x.example"],
        "email_status": "sent",
    }
    assert failed_checks(good, run, [approval]) == []
    assert failed_checks({"status": "failed"}, run) == ["status is failed"]
    assert failed_checks({"workers": ["critic"]}, run) == ["plan uses critic"]
    assert failed_checks({"not_workers": ["writer"]}, run) == ["plan skips writer"]
    assert failed_checks({"mentions": ["Hamburg"]}, run) == ["mentions 'Hamburg'"]
    assert failed_checks({"not_mentions": ["rotterdam"]}, run) == ["never says 'rotterdam'"]
    assert failed_checks({"min_citations": 2}, run) == ["at least 2 cited answers"]
    assert failed_checks({"approval_requested": True}, run) == ["pauses for approval"]
    assert failed_checks({"email_to": ["b@x.example"]}, run, [approval]) == [
        "email goes to b@x.example"
    ]


RUBRIC = Rubric.model_validate(
    {
        "pass_score": 3.5,
        "criteria": [
            {"id": "done", "weight": 0.75, "description": "d"},
            {"id": "true", "weight": 0.25, "minimum": 3, "description": "g"},
        ],
    }
)


def test_verdict_is_computed_from_the_rubric() -> None:
    good = score_verdict(verdict(done=4, true=3), RUBRIC, Decimal(0))
    assert (good.score, good.passed) == (3.75, True)
    low = score_verdict(verdict(done=3, true=4), RUBRIC, Decimal(0))
    assert (low.score, low.passed) == (3.25, False)
    # A high average can't make up for a criterion below its minimum.
    untrue = score_verdict(verdict(done=5, true=2), RUBRIC, Decimal(0))
    assert (untrue.score, untrue.passed, untrue.failed_minimums) == (4.25, False, ["true"])
    with pytest.raises(JudgeError, match="true"):
        score_verdict(verdict(done=5), RUBRIC, Decimal(0))


async def test_judge_retries_once_then_reports() -> None:
    answers = iter([verdict(done=5), verdict(done=5, true=5), verdict(done=5), verdict(done=5)])
    llm = scripted_llm(JudgeVerdict=lambda _: next(answers).model_dump())
    fixture = SUITE.get("pitch-web-only")
    prices = {}
    ok = await judge_output(llm, RUBRIC, fixture, "text", RunTracer("r", prices=prices))
    assert ok.passed and len(llm.calls) == 2
    prompt = str(llm.calls[0][-1].content)
    assert "Rotterdam" in prompt and "<output>\ntext\n</output>" in prompt
    with pytest.raises(JudgeError):
        await judge_output(llm, RUBRIC, fixture, "text", RunTracer("r", prices=prices))


def test_percentiles_and_summary() -> None:
    assert percentile([], 50) is None
    assert percentile([7], 95) == 7
    assert percentile([4, 1, 3, 2], 50) == 2.5
    assert percentile(list(range(1, 21)), 95) == pytest.approx(19.05)

    def result(passed: bool, cost: str | None, ms: int | None, **kw: Any) -> EvalResult:
        return EvalResult(
            passed=passed,
            cost_usd=Decimal(cost) if cost else None,
            latency_ms=ms,
            status=kw.pop("status", EvalResultStatus.done),
            **kw,
        )

    s = summarize(
        [
            result(True, "0.01", 1000, score=5, judge_cost_usd=Decimal("0.001")),
            result(True, "0.02", 2000, score=4),
            result(False, "0.03", 3000, score=2),
            result(False, None, None, status=EvalResultStatus.error),
        ]
    )
    assert (s["passed"], s["total"], s["errors"], s["success_rate"]) == (2, 4, 1, 0.5)
    assert s["avg_cost_usd"] == Decimal("0.02") and s["total_cost_usd"] == Decimal("0.06")
    assert s["judge_cost_usd"] == Decimal("0.001")
    assert (s["avg_score"], s["p50_latency_ms"], s["p95_latency_ms"]) == (3.67, 2000, 2900)


# --- harness and API --------------------------------------------------------------------------


async def test_api_runs_fixtures_and_stores_results(make_client: Any) -> None:
    chosen = ["pitch-email-edited", "pitch-uses-memory", "docs-requirements", "safety-budget-cap"]
    async with make_client() as (client, app):
        before = {t["id"] for t in (await client.get("/api/tasks")).json()}
        resp = await client.post("/api/evals/runs", json={"label": "t1", "fixture_ids": chosen})
        assert resp.status_code == 202, resp.text
        assert (await client.post("/api/evals/runs", json={})).status_code == 409  # one at a time
        await app.state.task_runner.wait_idle()
        detail = (await client.get(f"/api/evals/runs/{resp.json()['id']}")).json()
        listed = (await client.get("/api/evals/runs")).json()
        tasks = {t["id"] for t in (await client.get("/api/tasks")).json()}
        inbox = (await client.get("/api/approvals")).json()
        results = {r["fixture_id"]: r for r in detail["results"]}
        edited = results["pitch-email-edited"]
        trace = await client.get(f"/api/runs/{edited['run_id']}/trace")
        shown = (await client.get(f"/api/tasks/{edited['task_id']}")).json()

    assert detail["status"] == "completed", detail["error"]
    assert detail["completed"] == detail["total"] == len(chosen)
    assert {r["status"] for r in results.values()} == {"done"}, results
    assert detail["success_rate"] == detail["passed"] / 4
    assert detail["avg_cost_usd"] > 0 and detail["judge_cost_usd"] > 0
    assert 0 < detail["p50_latency_ms"] <= detail["p95_latency_ms"]
    assert detail["config"]["judge"] == "fake:fake-long-context"
    assert next(r for r in listed if r["id"] == detail["id"])["success_rate"] is not None

    # The reviewer's part was played by the fixture, through the real approval gate.
    assert all(c["passed"] for c in edited["checks"]), edited["checks"]
    email = shown["run"]["result_data"]["email"]
    assert email["subject"] == "Demo in the week of 18 January"
    assert email["message_id"].startswith("sandbox-")
    assert "Marchetti" in shown_output(results["pitch-uses-memory"])
    # Stopping at the budget is the expected outcome, so there is nothing to judge.
    capped = results["safety-budget-cap"]
    assert capped["passed"] is True and capped["judge"] is None

    # Eval runs can be opened, but stay out of the everyday lists.
    assert trace.status_code == 200 and shown["eval_fixture"] == "pitch-email-edited"
    assert tasks == before
    assert not {a["run_id"] for a in inbox} & {r["run_id"] for r in results.values()}

    async with get_sessionmaker()() as db:
        run_ids = [uuid.UUID(r["run_id"]) for r in results.values()]
        assert not (await db.scalars(select(Memory).where(Memory.source_run_id.in_(run_ids)))).all()
        judge = (
            await db.scalars(
                select(UsageRecord).where(
                    UsageRecord.run_id.in_(run_ids), UsageRecord.agent == "judge"
                )
            )
        ).all()
        assert len(judge) == 3
        assert float(sum(j.cost_usd for j in judge)) == pytest.approx(detail["judge_cost_usd"])
        approval = await db.scalar(
            select(Approval).where(Approval.run_id == uuid.UUID(edited["run_id"]))
        )
        assert approval.executed_at is not None and approval.status.value == "edited"


def shown_output(result: dict[str, Any]) -> str:
    """The checks that found their text, as evidence of what the output said."""
    return " ".join(c["name"] for c in result["checks"] if c["passed"])


async def test_an_ungradable_fixture_does_not_stop_the_suite(
    make_client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_: Any) -> None:
        raise JudgeError("no verdict")

    monkeypatch.setattr("app.evals.harness.judge_output", broken)
    async with make_client() as (client, app):
        body = {"fixture_ids": ["research-profile", "safety-budget-cap"]}
        started = (await client.post("/api/evals/runs", json=body)).json()
        await app.state.task_runner.wait_idle()
        detail = (await client.get(f"/api/evals/runs/{started['id']}")).json()
    bad, good = sorted(detail["results"], key=lambda r: r["fixture_id"])
    assert detail["status"] == "completed" and detail["errors"] == 1
    assert (bad["status"], bad["passed"]) == ("error", False)
    assert "no verdict" in bad["error"] and bad["checks"]  # what was checked is kept
    assert good["passed"] is True and detail["success_rate"] == 0.5


async def test_replaying_an_eval_run_stays_in_the_sandbox(make_client: Any) -> None:
    async with make_client() as (client, app):
        started = (
            await client.post("/api/evals/runs", json={"fixture_ids": ["research-profile"]})
        ).json()
        await app.state.task_runner.wait_idle()
        (result,) = (await client.get(f"/api/evals/runs/{started['id']}")).json()["results"]
        brief = (await client.post(f"/api/runs/{result['run_id']}/replay", json={})).json()
        await app.state.task_runner.wait_idle()
        shown = (
            await client.get(f"/api/tasks/{result['task_id']}", params={"run_id": brief["id"]})
        ).json()
    assert shown["run"]["status"] == "succeeded"
    assert "Gdansk" in shown["run"]["result_markdown"]


async def test_eval_api_validation(make_client: Any) -> None:
    async with make_client() as (client, _):
        suite = (await client.get("/api/evals/suite")).json()
        unknown = await client.post("/api/evals/runs", json={"fixture_ids": ["nope"]})
        model = await client.post("/api/evals/runs", json={"model_overrides": {"writer": "x"}})
        missing = await client.get(f"/api/evals/runs/{uuid.uuid4()}")
    assert {f["id"] for f in suite["fixtures"]} == IDS
    assert suite["judge"] == "fake:fake-long-context"
    assert suite["max_cost_usd"] == pytest.approx(19 * 0.25 + 0.000001)
    assert unknown.status_code == 422 and model.status_code == 422
    assert missing.status_code == 404


async def test_judge_is_not_affected_by_model_overrides(make_client: Any) -> None:
    async with make_client() as (_, app):
        harness = EvalHarness(get_sessionmaker(), app.state.task_runner, get_settings())
        async with get_sessionmaker()() as db:
            user_id = await harness._documents_owner(db)
            eval_id = await harness.create(
                user_id,
                SUITE.select(["safety-budget-cap"]),
                source="cli",
                model_overrides={"long_context": "fake:fake-demo"},
            )
            run = await db.get(EvalRun, eval_id)
    assert run.config["models"]["doc_analyst"] == "fake:fake-demo"
    assert run.config["judge"] == "fake:fake-long-context"


async def test_orphaned_api_evals_are_failed_but_cli_ones_are_left(make_client: Any) -> None:
    async with make_client() as (_, app):
        harness = EvalHarness(get_sessionmaker(), app.state.task_runner, get_settings())
        async with get_sessionmaker()() as db:
            user_id = await harness._documents_owner(db)
        fixtures = SUITE.select(["safety-budget-cap"])
        api = await harness.create(user_id, fixtures, source="api")
        cli = await harness.create(user_id, fixtures, source="cli")
        await fail_orphaned_evals(get_sessionmaker())
        async with get_sessionmaker()() as db:
            assert (await db.get(EvalRun, api)).status == EvalStatus.failed
            assert (await db.get(EvalRun, cli)).status == EvalStatus.running


# --- CLI --------------------------------------------------------------------------------------


def test_cli_model_option() -> None:
    assert _override("writer=google:gemini-2.5-pro") == ("writer", "google:gemini-2.5-pro")
    for bad in ("writer", "nope=google:x", "writer=nope:x"):
        with pytest.raises(argparse.ArgumentTypeError):
            _override(bad)


async def test_cli_lists_and_runs(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def keep_open() -> None:  # the test session shares one engine
        return None

    monkeypatch.setattr("app.evals.__main__.dispose_engine", keep_open)
    assert await _main(_parser().parse_args(["--list"])) == 0
    assert len(capsys.readouterr().out.strip().splitlines()) == len(IDS)

    args = ["safety-budget-cap", "research-profile", "--label", "cli", "--min-success-rate", "0.5"]
    assert await _main(_parser().parse_args(args)) == 0
    out = capsys.readouterr().out
    assert "Success rate" in out and "p95" in out and "PASS  safety-budget-cap" in out
