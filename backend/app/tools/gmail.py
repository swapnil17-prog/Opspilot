"""Gmail tools: a read-only search tool and the gated ``send_email`` tool."""

import re
from typing import Annotated, Any

from langchain_core.tools import BaseTool, InjectedToolArg, tool
from pydantic import BaseModel, Field, field_validator

from app.integrations.gmail import GmailReader, GmailSender
from app.services.approvals import ApprovalGuard
from app.tools.base import tag_tool

EMAIL_RE = re.compile(r"^[^@\s<>]+@[^@\s<>]+\.[A-Za-z]{2,}$")


class SendEmailArgs(BaseModel):
    """What a human approves (or edits) before ``send_email`` may run."""

    to: list[str] = Field(max_length=20)  # emptiness gets a clearer message below
    subject: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=1, max_length=20_000)

    @field_validator("to")
    @classmethod
    def _valid_addresses(cls, value: list[str]) -> list[str]:
        cleaned = [v.strip() for v in value if v.strip()]
        bad = [v for v in cleaned if not EMAIL_RE.match(v)]
        if bad:
            raise ValueError(f"invalid email address: {', '.join(bad)}")
        if not cleaned:
            raise ValueError("at least one recipient is required")
        return cleaned


def make_search_gmail_tool(reader: GmailReader, max_threads: int = 8) -> BaseTool:
    @tool("search_gmail")
    async def search_gmail(query: str) -> list[dict[str, Any]]:
        """Search the user's Gmail (read-only) and return matching threads with message text."""
        threads = await reader.search_threads(query, max_threads)
        return [t.model_dump() for t in threads]

    return tag_tool(search_gmail, requires_approval=False, scope="gmail.readonly")


def make_send_email_tool(sender: GmailSender, guard: ApprovalGuard) -> BaseTool:
    """``send_email`` refuses to run unless ``guard`` confirms a decided, unused approval for
    exactly these arguments. The approval id is injected by the approval gate, never by a model."""

    @tool("send_email")
    async def send_email(
        to: list[str],
        subject: str,
        body: str,
        approval_id: Annotated[str | None, InjectedToolArg] = None,
    ) -> dict[str, Any]:
        """Send an email from the user's Gmail. Requires a human approval."""
        args = SendEmailArgs(to=to, subject=subject, body=body).model_dump()
        if not await sender.is_ready():
            raise PermissionError("Gmail sending is not enabled; connect it in Settings")
        await guard.claim(approval_id, "send_email", args)  # raises ApprovalRequiredError
        assert approval_id is not None
        try:
            message_id = await sender.send(args["to"], args["subject"], args["body"])
        except Exception as exc:
            await guard.record_result(approval_id, {"status": "failed", "error": str(exc)})
            raise
        result = {"status": "sent", "message_id": message_id, "to": args["to"]}
        await guard.record_result(approval_id, result)
        return result

    return tag_tool(send_email, requires_approval=True, scope="gmail.send")


# Argument schemas of gated tools: used to validate what reviewers approve or edit.
GATED_TOOL_ARGS: dict[str, type[BaseModel]] = {"send_email": SendEmailArgs}
