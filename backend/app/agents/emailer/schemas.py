from pydantic import BaseModel, Field


class EmailDraft(BaseModel):
    """A follow-up email for the seller to send (after human approval)."""

    to: list[str] = Field(default_factory=list, description="Recipient addresses from the contacts")
    subject: str
    body: str = Field(description="Plain-text email body, signed by the seller")
