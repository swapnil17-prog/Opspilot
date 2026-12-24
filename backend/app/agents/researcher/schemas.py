"""Structured outputs the Researcher asks the LLM for."""

from pydantic import BaseModel, Field


class ResearchPlan(BaseModel):
    """Which company to research and how to search for it."""

    company: str = Field(description="Official company name the user wants to research")
    website: str | None = Field(
        default=None, description="Company homepage URL if known with confidence, else null"
    )
    queries: list[str] = Field(
        description="3-5 web search queries covering overview, products, recent news, leadership",
        min_length=1,
        max_length=6,
    )


class NewsItem(BaseModel):
    title: str
    summary: str
    url: str | None = None
    date: str | None = Field(
        default=None, description="Publication date if known, ISO or free text"
    )


class Person(BaseModel):
    name: str
    role: str


class CompanyProfile(BaseModel):
    """Sales-oriented company profile. Only state facts supported by the provided sources."""

    name: str
    website: str | None = None
    one_liner: str = Field(description="One sentence on what the company does")
    industry: str | None = None
    headquarters: str | None = None
    size: str | None = Field(default=None, description="Employee count or revenue range if known")
    products: list[str] = Field(default_factory=list)
    target_customers: list[str] = Field(default_factory=list)
    key_people: list[Person] = Field(default_factory=list)
    recent_news: list[NewsItem] = Field(default_factory=list)
    likely_pain_points: list[str] = Field(
        default_factory=list, description="Problems a B2B seller could help with"
    )
    talking_points: list[str] = Field(
        default_factory=list, description="Concrete angles for a sales pitch"
    )
    open_questions: list[str] = Field(
        default_factory=list, description="Things the seller should verify or ask in the meeting"
    )
    sources: list[str] = Field(default_factory=list, description="URLs the facts came from")
