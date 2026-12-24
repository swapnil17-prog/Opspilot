"""Headline numbers for an eval run, and a plain-text report for the CLI."""

import math
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from app.db.models import EvalResult, EvalResultStatus, EvalRun


def percentile(values: Sequence[float], q: float) -> float | None:
    """Linear interpolation between closest ranks (the numpy default); ``q`` in 0-100."""
    if not values:
        return None
    ordered = sorted(values)
    rank = (len(ordered) - 1) * q / 100
    low, high = math.floor(rank), math.ceil(rank)
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def summarize(results: Sequence[EvalResult]) -> dict[str, Any]:
    """Success rate counts every fixture, including those that couldn't be graded."""
    total = len(results)
    passed = sum(1 for r in results if r.passed)
    scores = [r.score for r in results if r.score is not None]
    costs = [r.cost_usd for r in results if r.cost_usd is not None]
    latencies = [float(r.latency_ms) for r in results if r.latency_ms is not None]
    p50, p95 = percentile(latencies, 50), percentile(latencies, 95)
    return {
        "total": total,
        "passed": passed,
        "errors": sum(1 for r in results if r.status == EvalResultStatus.error),
        "success_rate": round(passed / total, 4) if total else None,
        "avg_score": round(sum(scores) / len(scores), 2) if scores else None,
        "avg_cost_usd": sum(costs, Decimal(0)) / len(costs) if costs else None,
        "total_cost_usd": sum(costs, Decimal(0)),
        "judge_cost_usd": sum((r.judge_cost_usd or Decimal(0) for r in results), Decimal(0)),
        "p50_latency_ms": round(p50) if p50 is not None else None,
        "p95_latency_ms": round(p95) if p95 is not None else None,
    }


def result_line(r: EvalResult) -> str:
    mark = "PASS" if r.passed else ("ERR " if r.status == EvalResultStatus.error else "FAIL")
    score = f"{r.score:.2f}" if r.score is not None else "  - "
    cost = f"${r.cost_usd:.5f}" if r.cost_usd is not None else "-"
    seconds = f"{r.latency_ms / 1000:.1f}s" if r.latency_ms is not None else "-"
    return f"{mark}  {r.fixture_id:<28} score {score}  {cost:>9}  {seconds:>6}"


def failure_reasons(r: EvalResult) -> list[str]:
    reasons = [f"{c['name']} ({c['detail']})" for c in r.checks if not c["passed"]]
    if r.judge and not r.judge.get("passed"):
        low = ", ".join(f"{k} {v}" for k, v in r.judge["scores"].items() if v <= 3)
        reasons.append(f"judge: {r.judge['summary']}" + (f" [{low}]" if low else ""))
    if r.error:
        reasons.append(r.error)
    return reasons


def text_report(run: EvalRun, results: Sequence[EvalResult]) -> str:
    lines = [f"{run.label}  ({run.status.value}, id {run.id})", ""]
    for r in results:
        lines.append(result_line(r))
        if not r.passed:
            lines += [f"        - {reason}" for reason in failure_reasons(r)]
    if run.success_rate is not None:
        lines += [
            "",
            f"Success rate  {run.success_rate:.0%} ({run.passed}/{run.total})"
            + (f", {run.errors} not graded" if run.errors else ""),
            f"Judge score   {run.avg_score if run.avg_score is not None else '-'} / 5 on average",
            f"Average cost  ${run.avg_cost_usd or 0:.5f} per task"
            f"  (total ${run.total_cost_usd or 0:.5f}, judge ${run.judge_cost_usd or 0:.5f})",
            f"Latency       p50 {(run.p50_latency_ms or 0) / 1000:.1f}s,"
            f" p95 {(run.p95_latency_ms or 0) / 1000:.1f}s",
        ]
    return "\n".join(lines)
