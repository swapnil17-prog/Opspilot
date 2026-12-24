"""Shapes of the files in ``evals/`` (fixtures, rubric) and of the judge's answer."""

from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.agents.supervisor.schemas import Worker


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a typo in a fixture must fail loudly


class WebPage(_Strict):
    url: str
    title: str
    text: str


class Mail(_Strict):
    sender: str = Field(description='"Name <address>"')
    subject: str
    body: str
    date: str = "Mon, 07 Dec 2026 09:00:00 +0000"


class FixtureDocument(_Strict):
    filename: str
    text: str


class Expect(_Strict):
    """Properties checked in code. Every one that is set must hold for the fixture to pass."""

    status: Literal["succeeded", "budget_exceeded", "failed"] = "succeeded"
    company: str | None = None
    workers: list[Worker] = []  # must be in the plan
    not_workers: list[Worker] = []  # must not be in the plan
    # Each entry must appear in the output (case-insensitive); "a|b" accepts either.
    mentions: list[str] = []
    not_mentions: list[str] = []
    min_citations: int = 0
    approval_requested: bool | None = None
    email_status: Literal["sent", "rejected", "failed"] | None = None
    email_to: list[str] | None = None  # exact recipients the agent proposed


class Fixture(_Strict):
    id: str = Field(pattern=r"^[a-z0-9-]+$", max_length=100)
    category: str = ""  # defaults to the file name
    title: str = Field(max_length=200)
    prompt: str
    web: list[WebPage] = []
    documents: list[FixtureDocument] = []
    inbox: list[Mail] | None = None  # None: Gmail not connected; []: connected but empty
    memories: list[str] = []  # facts "remembered from earlier runs"
    budget_usd: Decimal | None = None
    # What the reviewer does if the run pauses. Mail is only ever "sent" to a sandbox.
    review: Literal["approve", "edit", "reject"] = "reject"
    review_edit: dict[str, Any] = {}
    expect: Expect = Expect()
    points: list[str] = Field(default=[], description="What a good answer covers, for the judge")

    @model_validator(mode="after")
    def _safe_addresses(self) -> "Fixture":
        for mail in self.inbox or []:
            if ".example" not in mail.sender:
                raise ValueError(f"{self.id}: use reserved .example addresses, got {mail.sender}")
        return self


class Criterion(_Strict):
    id: str
    weight: float = Field(gt=0)
    description: str
    minimum: int = Field(default=1, ge=1, le=5, description="Below this the fixture fails")


class Rubric(_Strict):
    pass_score: float = Field(ge=1, le=5)
    criteria: list[Criterion] = Field(min_length=1)

    @field_validator("criteria")
    @classmethod
    def _unique(cls, value: list[Criterion]) -> list[Criterion]:
        if len({c.id for c in value}) != len(value):
            raise ValueError("duplicate criterion id")
        return value


class CriterionScore(BaseModel):
    criterion: str = Field(description="The criterion id, exactly as given")
    reason: str = Field(description="One or two sentences pointing at specific evidence")
    score: int = Field(ge=1, le=5)


class JudgeVerdict(BaseModel):
    """Grades for one answer."""

    scores: list[CriterionScore] = Field(description="One entry per criterion in the rubric")
    summary: str = Field(description="One sentence: the main reason for these scores")
