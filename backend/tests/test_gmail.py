"""Gmail is read with the gmail.readonly scope only; OAuth grants are separate and encrypted.
All Google endpoints are mocked with httpx.MockTransport: no network."""

import base64
import uuid
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select

from app.agents.supervisor.plan import normalize_plan
from app.agents.supervisor.schemas import PlannedStep, TaskPlan
from app.core.config import get_settings
from app.core.crypto import InvalidStateError, TokenCipher
from app.db.base import utcnow
from app.db.models import OAuthCredential, User
from app.db.session import get_sessionmaker
from app.integrations.gmail import (
    READONLY_SCOPE,
    SEND_SCOPE,
    AccessToken,
    GmailScopeError,
    GoogleGmailReader,
    parse_message,
)
from app.integrations.google_oauth import GoogleCredentialStore, authorize_url, read_state
from app.tools.base import requires_approval
from app.tools.gmail import make_search_gmail_tool

KEY = Fernet.generate_key()


def b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def gmail_message(mid: str, body: str, html: bool = False) -> dict[str, Any]:
    mime = "text/html" if html else "text/plain"
    return {
        "id": mid,
        "threadId": "t1",
        "snippet": body[:20],
        "payload": {
            "mimeType": "multipart/alternative",
            "headers": [
                {"name": "From", "value": "Jordan Lee <jordan@acme.example>"},
                {"name": "To", "value": "me@seller.example"},
                {"name": "Subject", "value": "Pilot scope"},
                {"name": "Date", "value": "Mon, 1 Dec 2026 09:00:00 +0000"},
            ],
            "parts": [{"mimeType": mime, "body": {"data": b64(body)}}],
        },
    }


class FakeGoogle:
    """Records every request; answers like Gmail / Google OAuth."""

    def __init__(self, granted_scope: str = READONLY_SCOPE) -> None:
        self.requests: list[httpx.Request] = []
        self.granted_scope = granted_scope

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if request.url.host == "oauth2.googleapis.com" and path == "/token":
            form = parse_qs(request.content.decode())
            refreshed = form["grant_type"] == ["refresh_token"]
            return httpx.Response(
                200,
                json={
                    "access_token": "access-2" if refreshed else "access-1",
                    "refresh_token": None if refreshed else "refresh-1",
                    "expires_in": 3600,
                    "scope": self.granted_scope,
                    "token_type": "Bearer",
                },
            )
        if path.endswith("/profile"):
            return httpx.Response(200, json={"emailAddress": "me@seller.example"})
        if path.endswith("/threads"):
            return httpx.Response(200, json={"threads": [{"id": "t1"}]})
        if path.endswith("/threads/t1"):
            return httpx.Response(200, json={"messages": [gmail_message("m1", "Send pricing")]})
        return httpx.Response(404)


# --- reading is read-only ------------------------------------------------------------------


async def test_reader_uses_only_get_requests_with_the_readonly_token() -> None:
    google = FakeGoogle()

    async def token() -> AccessToken:
        return AccessToken("tok", frozenset({READONLY_SCOPE}))

    reader = GoogleGmailReader(token, transport=httpx.MockTransport(google))
    threads = await reader.search_threads('"Acme" newer_than:30d', 5)

    assert [t.messages[0].body for t in threads] == ["Send pricing"]
    assert {r.method for r in google.requests} == {"GET"}
    assert all(r.headers["Authorization"] == "Bearer tok" for r in google.requests)
    assert all(r.url.host == "gmail.googleapis.com" for r in google.requests)
    assert google.requests[0].url.params["q"] == '"Acme" newer_than:30d'


@pytest.mark.parametrize(
    "scopes",
    [{SEND_SCOPE}, {READONLY_SCOPE, SEND_SCOPE}, {"https://mail.google.com/"}, set()],
)
async def test_reader_refuses_any_token_that_is_not_readonly_only(scopes: set[str]) -> None:
    google = FakeGoogle()

    async def token() -> AccessToken:
        return AccessToken("tok", frozenset(scopes))

    reader = GoogleGmailReader(token, transport=httpx.MockTransport(google))
    with pytest.raises(GmailScopeError):
        await reader.search_threads("x", 5)
    assert google.requests == []  # refused before any request


def test_search_tool_is_read_only_and_needs_no_approval() -> None:
    from app.integrations.gmail import FakeGmail

    t = make_search_gmail_tool(FakeGmail())
    assert t.name == "search_gmail" and not requires_approval(t)
    assert t.metadata["scope"] == "gmail.readonly"


def test_parse_message_plain_and_html() -> None:
    plain = parse_message(gmail_message("m1", "Hello\n\n\n\nWorld"))
    assert plain.sender == "Jordan Lee <jordan@acme.example>" and plain.body == "Hello\n\nWorld"
    html = parse_message(gmail_message("m2", "<p>Need <b>SSO</b></p>", html=True))
    assert html.body.replace("\n", "") == "Need SSO"


# --- OAuth: one scope per grant, state protected, tokens encrypted ---------------------------


def oauth_settings() -> Any:
    return get_settings().model_copy(
        update={
            "gmail_provider": "google",
            "google_oauth_client_id": "client-id",
            "google_oauth_client_secret": "client-secret",
            "token_encryption_key": KEY.decode(),
        }
    )


@pytest.mark.parametrize(
    ("purpose", "scope"), [("gmail_read", READONLY_SCOPE), ("gmail_send", SEND_SCOPE)]
)
def test_authorize_url_requests_exactly_one_scope(purpose: Any, scope: str) -> None:
    cipher = TokenCipher(KEY)
    user_id = uuid.uuid4()
    url = urlparse(authorize_url(oauth_settings(), cipher, user_id, purpose))
    params = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert url.netloc == "accounts.google.com"
    assert params["scope"] == scope  # read never asks for send, and vice versa
    assert "include_granted_scopes" not in params
    assert params["access_type"] == "offline"
    assert read_state(cipher, params["state"]) == (user_id, purpose)


def test_state_cannot_be_forged_or_reused_later() -> None:
    cipher = TokenCipher(KEY)
    forged = TokenCipher(Fernet.generate_key()).seal({"u": str(uuid.uuid4()), "p": "gmail_read"})
    with pytest.raises(InvalidStateError):
        read_state(cipher, forged)
    with pytest.raises(InvalidStateError):
        cipher.unseal(cipher.seal({"u": "x", "p": "gmail_read"}), max_age_seconds=-1)


async def demo_user_id() -> uuid.UUID:
    async with get_sessionmaker()() as db:
        user = User(email=f"{uuid.uuid4().hex}@test.example")
        db.add(user)
        await db.commit()
        return user.id


async def test_exchange_stores_encrypted_tokens_and_refreshes() -> None:
    google = FakeGoogle(granted_scope=READONLY_SCOPE)
    store = GoogleCredentialStore(
        oauth_settings(), get_sessionmaker(), TokenCipher(KEY), httpx.MockTransport(google)
    )
    user_id = await demo_user_id()
    cred = await store.exchange_code(user_id, "gmail_read", "code-123")

    assert cred.scopes == [READONLY_SCOPE] and cred.account_email == "me@seller.example"
    assert "access-1" not in (cred.access_token_enc or "")  # encrypted at rest
    assert "refresh-1" not in (cred.refresh_token_enc or "")
    token = await store.access_token(user_id, "gmail_read")
    assert token == AccessToken("access-1", frozenset({READONLY_SCOPE}))

    # Expired → refreshed with the refresh token, still read-only.
    async with get_sessionmaker()() as db:
        row = (
            await db.execute(select(OAuthCredential).where(OAuthCredential.user_id == user_id))
        ).scalar_one()
        row.expires_at = utcnow() - timedelta(minutes=5)
        await db.commit()
    assert await store.access_token(user_id, "gmail_read") == AccessToken(
        "access-2", frozenset({READONLY_SCOPE})
    )
    token_requests = [r for r in google.requests if r.url.path == "/token"]
    assert parse_qs(token_requests[-1].content.decode())["grant_type"] == ["refresh_token"]

    status = await store.status(user_id)
    assert status["gmail_read"]["connected"] and not status["gmail_send"]["connected"]


async def test_read_grant_with_extra_scopes_is_refused() -> None:
    google = FakeGoogle(granted_scope=f"{READONLY_SCOPE} {SEND_SCOPE}")
    store = GoogleCredentialStore(
        oauth_settings(), get_sessionmaker(), TokenCipher(KEY), httpx.MockTransport(google)
    )
    user_id = await demo_user_id()
    with pytest.raises(GmailScopeError):
        await store.exchange_code(user_id, "gmail_read", "code")
    assert not await store.is_connected(user_id, "gmail_read")


async def test_disconnect_deletes_and_revokes() -> None:
    google = FakeGoogle()
    store = GoogleCredentialStore(
        oauth_settings(), get_sessionmaker(), TokenCipher(KEY), httpx.MockTransport(google)
    )
    user_id = await demo_user_id()
    await store.exchange_code(user_id, "gmail_read", "code")
    assert await store.disconnect(user_id, "gmail_read")
    assert not await store.is_connected(user_id, "gmail_read")
    assert google.requests[-1].url.path == "/revoke"


# --- planning and the API -------------------------------------------------------------------


def plan(*workers: str) -> TaskPlan:
    return TaskPlan(steps=[PlannedStep(title=w, worker=w) for w in workers])  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("raw", "gmail", "can_email", "expected"),
    [
        (("researcher", "writer"), True, True, ["researcher", "inbox_analyst", "writer", "critic"]),
        (
            ("researcher", "inbox_analyst", "writer"),
            False,
            True,
            ["researcher", "writer", "critic"],
        ),
        (
            ("researcher", "writer", "emailer"),
            True,
            True,
            ["researcher", "inbox_analyst", "writer", "critic", "emailer"],
        ),
        (("researcher", "writer", "emailer"), False, False, ["researcher", "writer", "critic"]),
        (("researcher", "emailer"), True, True, ["researcher"]),  # nothing to follow up on
        (("researcher",), True, True, ["researcher"]),
    ],
)
def test_plan_rules_for_inbox_and_email(
    raw: tuple[str, ...], gmail: bool, can_email: bool, expected: list[str]
) -> None:
    steps = normalize_plan(
        plan(*raw), has_documents=False, gmail_connected=gmail, can_email=can_email
    )
    assert [s["worker"] for s in steps] == expected


async def test_integration_status_and_oauth_start(make_client: Any) -> None:
    async with make_client() as (client, _):
        disabled = (await client.get("/api/integrations/google")).json()
        start = await client.get("/api/integrations/google/authorize?purpose=gmail_read")
        bad_state = await client.get(
            "/api/integrations/google/callback", params={"state": "forged", "code": "x"}
        )
    assert disabled["provider"] == "disabled" and not disabled["read"]["connected"]
    assert start.status_code == 400
    assert bad_state.status_code == 303
    assert "gmail_error" in bad_state.headers["location"]


async def test_authorize_endpoint_returns_readonly_consent_url(
    make_client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.api.routes.integrations as routes

    monkeypatch.setattr(routes, "get_settings", oauth_settings)
    async with make_client() as (client, _):
        resp = await client.get("/api/integrations/google/authorize?purpose=gmail_read")
        status = (await client.get("/api/integrations/google")).json()
    params = parse_qs(urlparse(resp.json()["url"]).query)
    assert params["scope"] == [READONLY_SCOPE]
    assert status == {
        "provider": "google",
        "configured": True,
        "read": {"connected": False, "account_email": None, "scopes": []},
        "send": {"connected": False, "account_email": None, "scopes": []},
    }
