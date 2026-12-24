from typing import Literal

from pydantic import BaseModel, Field

Worker = Literal["researcher", "inbox_analyst", "doc_analyst", "writer", "critic", "emailer"]


class PlannedStep(BaseModel):
    title: str = Field(description="Short imperative step title shown to the user")
    worker: Worker


class TaskPlan(BaseModel):
    """The supervisor's plan: which workers to use, in order."""

    company: str | None = Field(default=None, description="Target company, if the task names one")
    steps: list[PlannedStep] = Field(min_length=1, max_length=8)


class RubricScores(BaseModel):
    relevance: int = Field(ge=1, le=5, description="Addresses this customer and the user's ask")
    evidence: int = Field(ge=1, le=5, description="Claims grounded in the research/documents")
    specificity: int = Field(
        ge=1, le=5, description="Concrete scope, pricing, timeline, next steps"
    )
    structure: int = Field(ge=1, le=5, description="Clear sections, exec summary, easy to scan")
    tone: int = Field(ge=1, le=5, description="Professional, persuasive, concise")


class Critique(BaseModel):
    scores: RubricScores
    strengths: list[str] = Field(default_factory=list)
    revisions: list[str] = Field(
        default_factory=list, description="Specific, actionable changes for the next draft"
    )
