"""Turn the LLM's proposed plan into a valid one (deterministic guard rails)."""

from app.agents.supervisor.schemas import TaskPlan, Worker
from app.agents.supervisor.state import PlanStep, StepState

ORDER: list[Worker] = ["researcher", "inbox_analyst", "doc_analyst", "writer", "critic", "emailer"]
DEFAULT_TITLES: dict[Worker, str] = {
    "researcher": "Research the company",
    "inbox_analyst": "Check your inbox for open threads",
    "doc_analyst": "Analyze attached documents",
    "writer": "Draft the proposal",
    "critic": "Review the draft against the rubric",
    "emailer": "Draft the follow-up email (needs your approval)",
}


def normalize_plan(
    raw: TaskPlan,
    *,
    has_documents: bool,
    gmail_connected: bool = False,
    can_email: bool = False,
) -> list[PlanStep]:
    """Rules: each worker at most once, in canonical order; doc_analyst iff documents are attached;
    inbox_analyst iff Gmail is connected and the plan writes something (or asked for it);
    critic iff writer; emailer only if planned, possible and there is a writer to follow up on;
    never empty (falls back to research)."""
    titles: dict[Worker, str] = {}
    for step in raw.steps:
        titles.setdefault(step.worker, step.title.strip() or DEFAULT_TITLES[step.worker])

    if has_documents:
        titles.setdefault("doc_analyst", DEFAULT_TITLES["doc_analyst"])
    else:
        titles.pop("doc_analyst", None)
    if gmail_connected and "writer" in titles:
        titles.setdefault("inbox_analyst", DEFAULT_TITLES["inbox_analyst"])
    elif not gmail_connected:
        titles.pop("inbox_analyst", None)
    if "writer" in titles:
        titles.setdefault("critic", DEFAULT_TITLES["critic"])
    else:
        titles.pop("critic", None)
    if not can_email or "writer" not in titles:
        titles.pop("emailer", None)
    if not titles:
        titles["researcher"] = DEFAULT_TITLES["researcher"]

    return [
        new_step(f"s{i}", titles[w], w) for i, w in enumerate((w for w in ORDER if w in titles), 1)
    ]


def new_step(step_id: str, title: str, worker: Worker) -> PlanStep:
    return {
        "id": step_id,
        "title": title,
        "worker": worker,
        "status": "pending",
        "summary": None,
        "attempts": 0,
    }


def update_step(
    plan: list[PlanStep],
    worker: str,
    status: StepState,
    summary: str | None = None,
    *,
    attempt: bool = False,
) -> list[PlanStep]:
    """Return a new plan with the step for ``worker`` updated (state is never mutated in place)."""
    out: list[PlanStep] = []
    for step in plan:
        if step["worker"] == worker:
            step = {
                **step,
                "status": status,
                "summary": summary if summary is not None else step["summary"],
                "attempts": step["attempts"] + (1 if attempt else 0),
            }
        out.append(step)
    return out


def find_step(plan: list[PlanStep], worker: str) -> PlanStep | None:
    return next((s for s in plan if s["worker"] == worker), None)
