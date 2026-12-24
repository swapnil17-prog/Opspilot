from pydantic import BaseModel, Field


class DocQuestions(BaseModel):
    """Questions to answer from the user's documents to support the task."""

    questions: list[str] = Field(
        description="2-5 specific questions, e.g. requirements, budget/pricing, deadlines, "
        "evaluation criteria, stakeholders",
        min_length=1,
        max_length=6,
    )


class DocAnswer(BaseModel):
    question: str
    answer: str = Field(description="Answer using only the excerpts; say 'Not found' if absent")
    citations: list[str] = Field(
        default_factory=list, description="Excerpt labels supporting the answer, e.g. ['C1','C3']"
    )


class DocAnswers(BaseModel):
    answers: list[DocAnswer]
