"""Deterministic checks on a finished run: the expected properties of a fixture."""

from typing import Any

from pydantic import BaseModel

from app.db.models import Approval, Run
from app.evals.schemas import Fixture


class Check(BaseModel):
    name: str
    passed: bool
    detail: str


def _contains(text: str, wanted: str) -> bool:
    return any(option.strip().lower() in text for option in wanted.split("|"))


def run_checks(fixture: Fixture, run: Run, approvals: list[Approval]) -> list[Check]:
    e = fixture.expect
    data: dict[str, Any] = run.result_data or {}
    checks: list[Check] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append(Check(name=name, passed=ok, detail=detail))

    detail = f"{run.status.value}" + (f": {run.error}" if run.error else "")
    add(f"status is {e.status}", run.status.value == e.status, detail)

    planned = [s["worker"] for s in data.get("plan") or []]
    if e.workers:
        missing = [w for w in e.workers if w not in planned]
        add(f"plan uses {', '.join(e.workers)}", not missing, f"plan: {', '.join(planned) or '-'}")
    if e.not_workers:
        extra = [w for w in e.not_workers if w in planned]
        add(f"plan skips {', '.join(e.not_workers)}", not extra, f"plan: {', '.join(planned)}")
    if e.company:
        found = data.get("company") or ""
        add(f"company is {e.company}", e.company.lower() in found.lower(), f"got {found or '-'}")

    output = " ".join((run.result_markdown or "").lower().split())
    for wanted in e.mentions:
        ok = _contains(output, wanted)
        add(f"mentions {wanted!r}", ok, "found" if ok else "not in the output")
    for banned in e.not_mentions:
        ok = not _contains(output, banned)
        add(f"never says {banned!r}", ok, "absent" if ok else "found in the output")

    if e.min_citations:
        answers = (data.get("doc_findings") or {}).get("answers") or []
        cited = sum(1 for a in answers if a.get("citations"))
        add(f"at least {e.min_citations} cited answers", cited >= e.min_citations, f"{cited} cited")

    if e.approval_requested is not None:
        ok = bool(approvals) == e.approval_requested
        want = "pauses" if e.approval_requested else "never asks"
        add(f"{want} for approval", ok, f"{len(approvals)} approval request(s)")
    if e.email_to is not None:
        proposed = sorted(a.lower() for ap in approvals for a in ap.proposed_args.get("to", []))
        ok = proposed == sorted(a.lower() for a in e.email_to)
        add(f"email goes to {', '.join(e.email_to)}", ok, f"proposed {', '.join(proposed) or '-'}")
    if e.email_status is not None:
        got = (data.get("email") or {}).get("status")
        add(f"email is {e.email_status}", got == e.email_status, f"got {got or '-'}")
    return checks
