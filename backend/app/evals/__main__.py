"""CLI: run the eval suite and store the results.

python -m app.evals                         # everything, models from config/llm.toml
python -m app.evals --list
python -m app.evals --category safety --model writer=google:gemini-2.5-pro --label "gemini"
python -m app.evals --min-success-rate 0.8  # exit code 1 below 80%, for CI
"""

import argparse
import asyncio
import json
import logging
import sys

from sqlalchemy import select

from app.agents.checkpointer import open_checkpointer
from app.api.deps import ensure_demo_user
from app.core.config import get_settings
from app.db.models import EvalResult, EvalRun, EvalStatus
from app.db.session import dispose_engine, get_sessionmaker
from app.evals.harness import EvalHarness
from app.evals.report import result_line, text_report
from app.evals.suite import SuiteError, load_suite
from app.llm.router import ROLES, LLMConfigError, ModelSpec
from app.mongo import close_mongo
from app.observability.spans import make_span_store
from app.services.events import EventBus
from app.services.task_runner import TaskRunner, default_deps_factory


def _override(value: str) -> tuple[str, str]:
    role, sep, spec = value.partition("=")
    if not sep or role not in ROLES:
        raise argparse.ArgumentTypeError(
            f"expected role=provider:model with role in {', '.join(ROLES)}"
        )
    try:
        return role, str(ModelSpec.parse(spec))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m app.evals", description="Run the OpsPilot evals.")
    p.add_argument("fixtures", nargs="*", help="fixture ids (default: all)")
    p.add_argument("--category", action="append", help="only this category (repeatable)")
    p.add_argument("--label", help="name shown on the Evals page")
    p.add_argument(
        "--model",
        action="append",
        type=_override,
        default=[],
        metavar="ROLE=PROVIDER:MODEL",
        help="override the model for a role (repeatable)",
    )
    p.add_argument("--concurrency", type=int, choices=range(1, 11), metavar="1-10")
    p.add_argument("--min-success-rate", type=float, help="exit with 1 below this (0-1)")
    p.add_argument("--list", action="store_true", help="list fixtures and exit")
    p.add_argument("--json", action="store_true", help="print the summary as JSON")
    return p


async def _main(args: argparse.Namespace) -> int:
    settings = get_settings()
    selected = load_suite(settings).select(args.fixtures, args.category)
    if args.list:
        for f in selected:
            print(f"{f.id:<28} {f.category:<10} {f.title}")
        return 0

    sessionmaker = get_sessionmaker()

    async def show(r: EvalResult) -> None:
        print(result_line(r), file=sys.stderr, flush=True)

    try:
        async with sessionmaker() as db:
            user_id = (await ensure_demo_user(db)).id
        async with open_checkpointer(settings) as checkpointer:
            runner = TaskRunner(
                sessionmaker,
                checkpointer,
                default_deps_factory(settings, sessionmaker),
                EventBus(sessionmaker),
                make_span_store(settings),
                settings,
            )
            harness = EvalHarness(sessionmaker, runner, settings, on_result=show)
            eval_run_id = await harness.create(
                user_id,
                selected,
                source="cli",
                label=args.label,
                model_overrides=dict(args.model),
                concurrency=args.concurrency,
            )
            print(f"Running {len(selected)} fixture(s), eval run {eval_run_id}", file=sys.stderr)
            await harness.execute(eval_run_id)
        async with sessionmaker() as db:
            run = await db.get(EvalRun, eval_run_id)
            assert run is not None
            results = list(
                await db.scalars(
                    select(EvalResult)
                    .where(EvalResult.eval_run_id == eval_run_id)
                    .order_by(EvalResult.position)
                )
            )
    finally:
        await close_mongo()
        await dispose_engine()

    if args.json:
        summary = {
            "id": str(run.id),
            "label": run.label,
            "status": run.status.value,
            "success_rate": run.success_rate,
            "passed": run.passed,
            "total": run.total,
            "errors": run.errors,
            "avg_score": run.avg_score,
            "avg_cost_usd": float(run.avg_cost_usd or 0),
            "judge_cost_usd": float(run.judge_cost_usd or 0),
            "p50_latency_ms": run.p50_latency_ms,
            "p95_latency_ms": run.p95_latency_ms,
            "failed": [r.fixture_id for r in results if not r.passed],
        }
        print(json.dumps(summary, indent=2))
    else:
        print("\n" + text_report(run, results))
    if run.status != EvalStatus.completed:
        return 2
    if args.min_success_rate is not None and (run.success_rate or 0) < args.min_success_rate:
        return 1
    return 0


def main() -> None:
    args = _parser().parse_args()
    logging.basicConfig(level=logging.ERROR, format="%(levelname)s %(name)s: %(message)s")
    try:
        code = asyncio.run(_main(args))
    except (SuiteError, LLMConfigError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        code = 2
    sys.exit(code)


if __name__ == "__main__":
    main()
