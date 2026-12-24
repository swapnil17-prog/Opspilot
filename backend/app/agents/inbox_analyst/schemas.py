from pydantic import BaseModel, Field


class ActionItem(BaseModel):
    task: str = Field(description="What the seller needs to do, as an imperative")
    owner: str | None = Field(default=None, description="Who asked for it or who owns it")
    due: str | None = Field(default=None, description="Deadline as written in the email, if any")
    thread_subject: str | None = Field(default=None, description="Subject of the source thread")


class Contact(BaseModel):
    name: str
    email: str
    role: str | None = None


class InboxFindings(BaseModel):
    """What the seller's inbox says about this account."""

    summary: str = Field(description="2-4 sentences: where the conversation with them stands")
    action_items: list[ActionItem] = Field(default_factory=list)
    contacts: list[Contact] = Field(default_factory=list, description="People at the customer")
