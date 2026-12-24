"""Gmail access, split by privilege.

* ``GmailReader`` only ever issues GET requests and refuses to run unless its credential carries
  exactly the ``gmail.readonly`` scope. The inbox analyst gets nothing else.
* ``GmailSender`` uses a *separate* ``gmail.send`` grant and is only reachable through the
  ``send_email`` tool, which requires an approval record (see ``app/tools/gmail.py``).
* ``FakeGmail`` is a canned inbox plus an outbox that never delivers (tests and the demo).
"""

import base64
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from email.message import EmailMessage as MimeMessage
from email.utils import parseaddr
from typing import Any, Protocol

import httpx
from bs4 import BeautifulSoup
from pydantic import BaseModel

READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
API = "https://gmail.googleapis.com/gmail/v1/users/me"
BODY_CHARS = 3000  # per message: enough for action items, keeps prompts small


class GmailError(RuntimeError):
    pass


class GmailNotConnectedError(GmailError):
    pass


class GmailScopeError(GmailError):
    """The credential has the wrong scopes for this operation."""


class EmailMessage(BaseModel):
    id: str
    thread_id: str
    sender: str
    to: str
    date: str
    subject: str
    snippet: str
    body: str


class EmailThread(BaseModel):
    id: str
    subject: str
    messages: list[EmailMessage]


@dataclass(frozen=True)
class AccessToken:
    token: str
    scopes: frozenset[str]


TokenSource = Callable[[], Awaitable[AccessToken]]


class GmailReader(Protocol):
    async def search_threads(self, query: str, max_threads: int) -> list[EmailThread]: ...


class GmailSender(Protocol):
    async def is_ready(self) -> bool: ...
    async def send(self, to: list[str], subject: str, body: str) -> str: ...


# --- parsing --------------------------------------------------------------------------------


def _b64decode(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")


def _find_body(part: dict[str, Any], mime: str) -> str | None:
    if part.get("mimeType") == mime and part.get("body", {}).get("data"):
        return _b64decode(part["body"]["data"])
    for child in part.get("parts", []) or []:
        if (found := _find_body(child, mime)) is not None:
            return found
    return None


def parse_message(msg: dict[str, Any]) -> EmailMessage:
    """Gmail API ``format=full`` message → plain-text EmailMessage."""
    payload = msg.get("payload", {})
    headers = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}
    text = _find_body(payload, "text/plain")
    if text is None and (html := _find_body(payload, "text/html")) is not None:
        text = BeautifulSoup(html, "html.parser").get_text("\n")
    body = re.sub(r"\n{3,}", "\n\n", (text or msg.get("snippet", "")).strip())
    return EmailMessage(
        id=msg["id"],
        thread_id=msg.get("threadId", msg["id"]),
        sender=headers.get("from", ""),
        to=headers.get("to", ""),
        date=headers.get("date", ""),
        subject=headers.get("subject", "(no subject)"),
        snippet=msg.get("snippet", ""),
        body=body[:BODY_CHARS],
    )


def build_raw_message(to: list[str], subject: str, body: str) -> str:
    mime = MimeMessage()
    mime["To"] = ", ".join(to)
    mime["Subject"] = subject
    mime.set_content(body)
    return base64.urlsafe_b64encode(mime.as_bytes()).decode()


# --- Google ---------------------------------------------------------------------------------


class GoogleGmailReader:
    """Read-only Gmail client. GET requests only; refuses tokens with any other scope."""

    def __init__(self, tokens: TokenSource, transport: httpx.AsyncBaseTransport | None = None):
        self._tokens = tokens
        self._transport = transport

    async def _client(self) -> httpx.AsyncClient:
        access = await self._tokens()
        if access.scopes != {READONLY_SCOPE}:
            raise GmailScopeError(
                f"Gmail reading needs a credential with only {READONLY_SCOPE}; "
                f"got {sorted(access.scopes)}"
            )
        return httpx.AsyncClient(
            base_url=API,
            headers={"Authorization": f"Bearer {access.token}"},
            timeout=20,
            transport=self._transport,
        )

    async def search_threads(self, query: str, max_threads: int) -> list[EmailThread]:
        async with await self._client() as http:
            listing = await http.get("/threads", params={"q": query, "maxResults": max_threads})
            listing.raise_for_status()
            threads = []
            for ref in listing.json().get("threads", [])[:max_threads]:
                resp = await http.get(f"/threads/{ref['id']}", params={"format": "full"})
                resp.raise_for_status()
                messages = [parse_message(m) for m in resp.json().get("messages", [])]
                if messages:
                    threads.append(
                        EmailThread(id=ref["id"], subject=messages[0].subject, messages=messages)
                    )
            return threads


class GoogleGmailSender:
    """Sends with the separate ``gmail.send`` grant. Only the gated send_email tool uses it."""

    def __init__(
        self,
        tokens: TokenSource,
        ready: Callable[[], Awaitable[bool]],
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self._tokens = tokens
        self._ready = ready
        self._transport = transport

    async def is_ready(self) -> bool:
        return await self._ready()

    async def send(self, to: list[str], subject: str, body: str) -> str:
        access = await self._tokens()
        if SEND_SCOPE not in access.scopes:
            raise GmailScopeError("Sending needs the gmail.send grant (enable it in Settings)")
        async with httpx.AsyncClient(
            base_url=API,
            headers={"Authorization": f"Bearer {access.token}"},
            timeout=20,
            transport=self._transport,
        ) as http:
            resp = await http.post(
                "/messages/send", json={"raw": build_raw_message(to, subject, body)}
            )
            resp.raise_for_status()
            return str(resp.json()["id"])


# --- fake -----------------------------------------------------------------------------------


def _slug(company: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", company.lower()).strip("-") or "example"


@dataclass
class SentEmail:
    id: str
    to: list[str]
    subject: str
    body: str


@dataclass
class FakeGmail:
    """Canned inbox for whatever company the query names, and an outbox that never delivers.
    Addresses use the reserved ``.example`` domain, so nothing could ever reach a real person."""

    send_enabled: bool = True
    outbox: list[SentEmail] = field(default_factory=list)
    queries: list[str] = field(default_factory=list)

    async def search_threads(self, query: str, max_threads: int) -> list[EmailThread]:
        self.queries.append(query)
        m = re.search(r'"([^"]+)"', query)
        if not m:
            return []
        company = m.group(1)
        domain = f"{_slug(company)}.example"
        threads = [
            (
                f"Re: Pilot scope for {company}",
                f"Jordan Lee <jordan.lee@{domain}>",
                "Thanks for the call. Before we move forward we need: (1) a pilot scope with "
                "success metrics, (2) confirmation you integrate with SAP, and (3) pricing for "
                "three plants. Can you send these by Friday? Our ops lead Priya will join the "
                "next call.",
            ),
            (
                f"{company} security questionnaire",
                f"Priya Shah <priya.shah@{domain}>",
                "Hi, please complete the attached security questionnaire before the pilot. "
                "We also need your SSO (SAML) details. Happy to set up a call next week.",
            ),
        ]
        out = []
        for i, (subject, sender, body) in enumerate(threads[:max_threads], 1):
            tid = f"thread-{_slug(company)}-{i}"
            msg = EmailMessage(
                id=f"msg-{_slug(company)}-{i}",
                thread_id=tid,
                sender=sender,
                to="you@seller.example",
                date=f"Mon, {i} Dec 2026 09:00:00 +0000",
                subject=subject,
                snippet=body[:100],
                body=body,
            )
            out.append(EmailThread(id=tid, subject=subject, messages=[msg]))
        return out

    async def is_ready(self) -> bool:
        return self.send_enabled

    async def send(self, to: list[str], subject: str, body: str) -> str:
        if not self.send_enabled:
            raise GmailNotConnectedError("Sending is not enabled")
        message_id = f"fake-{uuid.uuid4().hex[:12]}"
        self.outbox.append(SentEmail(id=message_id, to=list(to), subject=subject, body=body))
        return message_id


def sender_address(raw: str) -> tuple[str, str]:
    """'Jordan Lee <jordan@x.com>' → ('Jordan Lee', 'jordan@x.com')."""
    name, addr = parseaddr(raw)
    return name, addr.lower()
