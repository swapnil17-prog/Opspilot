from typing import Literal

from pydantic import BaseModel, Field

FactCategory = Literal["profile", "people", "news", "needs", "relationship", "commercial", "other"]


class MemoryFact(BaseModel):
    fact: str = Field(
        description="One self-contained statement about the company, true beyond this task",
        max_length=300,
    )
    category: FactCategory = "other"


class ExtractedFacts(BaseModel):
    facts: list[MemoryFact] = Field(default_factory=list, max_length=30)
