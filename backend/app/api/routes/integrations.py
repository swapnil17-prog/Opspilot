"""Google (Gmail) connection: status, OAuth start/callback, disconnect.

Reading and sending are two separate grants; sending is only requested when the user enables it.
"""

import logging
from typing import Literal
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, HTTPException, Query, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from app.api.deps import CurrentUser
from app.core.config import get_settings
from app.core.crypto import CryptoConfigError, InvalidStateError, TokenCipher
from app.db.session import get_sessionmaker
from app.integrations.gmail import READONLY_SCOPE, SEND_SCOPE, GmailError
from app.integrations.google_oauth import (
    GoogleCredentialStore,
    OAuthConfigError,
    authorize_url,
    read_state,
)

log = logging.getLogger(__name__)
router = APIRouter(prefix="/integrations/google", tags=["integrations"])
Purpose = Literal["gmail_read", "gmail_send"]


class GrantOut(BaseModel):
    connected: bool
    account_email: str | None = None
    scopes: list[str] = []


class GoogleStatus(BaseModel):
    provider: Literal["google", "fake", "disabled"]
    configured: bool  # OAuth client + encryption key present
    read: GrantOut
    send: GrantOut


def _store() -> GoogleCredentialStore:
    settings = get_settings()
    cipher = TokenCipher.from_settings(settings) if settings.token_encryption_key else None
    return GoogleCredentialStore(settings, get_sessionmaker(), cipher)


@router.get("", response_model=GoogleStatus)
async def google_status(user: CurrentUser) -> GoogleStatus:
    s = get_settings()
    if s.gmail_provider == "fake":
        return GoogleStatus(
            provider="fake",
            configured=True,
            read=GrantOut(
                connected=True, account_email="demo inbox (fake)", scopes=[READONLY_SCOPE]
            ),
            send=GrantOut(connected=True, account_email="fake outbox", scopes=[SEND_SCOPE]),
        )
    configured = bool(
        s.google_oauth_client_id and s.google_oauth_client_secret and s.token_encryption_key
    )
    if s.gmail_provider == "disabled" or not configured:
        return GoogleStatus(
            provider=s.gmail_provider,
            configured=configured,
            read=GrantOut(connected=False),
            send=GrantOut(connected=False),
        )
    grants = await _store().status(user.id)
    return GoogleStatus(
        provider="google",
        configured=True,
        read=GrantOut(**grants["gmail_read"]),
        send=GrantOut(**grants["gmail_send"]),
    )


class AuthorizeOut(BaseModel):
    url: str


@router.get("/authorize", response_model=AuthorizeOut)
async def authorize(user: CurrentUser, purpose: Purpose = Query(...)) -> AuthorizeOut:
    """URL of Google's consent screen for one grant (gmail.readonly *or* gmail.send)."""
    settings = get_settings()
    if settings.gmail_provider != "google":
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"GMAIL_PROVIDER is {settings.gmail_provider}"
        )
    try:
        cipher = TokenCipher.from_settings(settings)
        return AuthorizeOut(url=authorize_url(settings, cipher, user.id, purpose))
    except (OAuthConfigError, CryptoConfigError) as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc


def _back(params: dict[str, str]) -> RedirectResponse:
    return RedirectResponse(f"{get_settings().app_base_url}/settings?{urlencode(params)}", 303)


@router.get("/callback", include_in_schema=False)
async def callback(
    state: str, code: str | None = None, error: str | None = None
) -> RedirectResponse:
    """Google redirects here. ``state`` is encrypted + expiring and names the user and grant."""
    settings = get_settings()
    try:
        cipher = TokenCipher.from_settings(settings)
        user_id, purpose = read_state(cipher, state)
    except (CryptoConfigError, InvalidStateError, ValueError, KeyError):
        return _back({"gmail_error": "Invalid or expired sign-in attempt; please try again"})
    if error or not code:
        return _back({"gmail_error": error or "Google did not return a code"})
    try:
        await _store().exchange_code(user_id, purpose, code)
    except (GmailError, httpx.HTTPError) as exc:
        log.warning("Google OAuth exchange failed: %s", exc)
        return _back({"gmail_error": str(exc)[:200]})
    return _back({"gmail_connected": purpose})


@router.delete("/{purpose}", status_code=204)
async def disconnect(purpose: Purpose, user: CurrentUser) -> Response:
    if get_settings().gmail_provider == "google":
        await _store().disconnect(user.id, purpose)
    return Response(status_code=204)
