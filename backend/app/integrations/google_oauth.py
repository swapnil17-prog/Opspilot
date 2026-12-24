"""Google OAuth for Gmail: two independent grants.

``gmail_read`` asks for ``gmail.readonly`` only; ``gmail_send`` asks for ``gmail.send`` only and is
requested only when the user turns sending on. ``include_granted_scopes`` is never set, so each
grant's tokens carry just their own scope. Tokens are Fernet-encrypted in ``oauth_credentials``.
"""

import uuid
from datetime import timedelta
from typing import Any, Literal
from urllib.parse import urlencode

import httpx
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.crypto import TokenCipher
from app.db.base import utcnow
from app.db.models import OAuthCredential
from app.integrations.gmail import (
    API,
    READONLY_SCOPE,
    SEND_SCOPE,
    AccessToken,
    GmailNotConnectedError,
    GmailScopeError,
)

Purpose = Literal["gmail_read", "gmail_send"]
SCOPES: dict[Purpose, str] = {"gmail_read": READONLY_SCOPE, "gmail_send": SEND_SCOPE}
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
STATE_MAX_AGE = 600  # seconds
EXPIRY_SKEW = timedelta(seconds=60)


class OAuthConfigError(RuntimeError):
    """Google OAuth client id/secret not configured."""


def authorize_url(
    settings: Settings, cipher: TokenCipher, user_id: uuid.UUID, purpose: Purpose
) -> str:
    if not (settings.google_oauth_client_id and settings.google_oauth_client_secret):
        raise OAuthConfigError("Set GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET")
    state = cipher.seal({"u": str(user_id), "p": purpose, "n": uuid.uuid4().hex})
    params = {
        "client_id": settings.google_oauth_client_id,
        "redirect_uri": settings.google_oauth_redirect_uri,
        "response_type": "code",
        "scope": SCOPES[purpose],  # exactly one scope per grant
        "access_type": "offline",  # refresh token
        "prompt": "consent",
        "state": state,
    }
    return f"{AUTH_URL}?{urlencode(params)}"


def read_state(cipher: TokenCipher, state: str) -> tuple[uuid.UUID, Purpose]:
    data = cipher.unseal(state, max_age_seconds=STATE_MAX_AGE)
    purpose = data["p"]
    if purpose not in SCOPES:
        raise ValueError("Unknown OAuth purpose")
    return uuid.UUID(data["u"]), purpose


class GoogleCredentialStore:
    def __init__(
        self,
        settings: Settings,
        sessionmaker: async_sessionmaker[AsyncSession],
        cipher: TokenCipher | None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._sessionmaker = sessionmaker
        self._cipher = cipher
        self._transport = transport

    def _http(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=20, transport=self._transport)

    @property
    def cipher(self) -> TokenCipher:
        if self._cipher is None:
            from app.core.crypto import CryptoConfigError

            raise CryptoConfigError("Set TOKEN_ENCRYPTION_KEY to store Google tokens")
        return self._cipher

    # --- connect / disconnect ---------------------------------------------------------------

    async def exchange_code(
        self, user_id: uuid.UUID, purpose: Purpose, code: str
    ) -> OAuthCredential:
        s = self._settings
        async with self._http() as http:
            resp = await http.post(
                TOKEN_URL,
                data={
                    "code": code,
                    "client_id": s.google_oauth_client_id,
                    "client_secret": s.google_oauth_client_secret,
                    "redirect_uri": s.google_oauth_redirect_uri,
                    "grant_type": "authorization_code",
                },
            )
            resp.raise_for_status()
            token: dict[str, Any] = resp.json()
            granted = set(str(token.get("scope", "")).split())
            if granted != {SCOPES[purpose]}:
                # e.g. a read grant that also carries gmail.send: refuse rather than over-privilege.
                raise GmailScopeError(
                    f"Expected only {SCOPES[purpose]} for {purpose}; "
                    f"Google granted {sorted(granted)}"
                )
            email = None
            if purpose == "gmail_read":  # profile is readable with gmail.readonly
                profile = await http.get(
                    f"{API}/profile", headers={"Authorization": f"Bearer {token['access_token']}"}
                )
                if profile.is_success:
                    email = profile.json().get("emailAddress")
        return await self._save(user_id, purpose, token, sorted(granted), email)

    async def _save(
        self,
        user_id: uuid.UUID,
        purpose: Purpose,
        token: dict[str, Any],
        scopes: list[str],
        email: str | None,
    ) -> OAuthCredential:
        async with self._sessionmaker() as db:
            cred = (
                await db.execute(
                    select(OAuthCredential).where(
                        OAuthCredential.user_id == user_id, OAuthCredential.purpose == purpose
                    )
                )
            ).scalar_one_or_none()
            if cred is None:
                cred = OAuthCredential(user_id=user_id, purpose=purpose, provider="google")
                db.add(cred)
            cred.scopes = scopes
            cred.account_email = email or cred.account_email
            cred.access_token_enc = self.cipher.encrypt(token["access_token"])
            if token.get("refresh_token"):  # Google only sends it on (re)consent
                cred.refresh_token_enc = self.cipher.encrypt(token["refresh_token"])
            cred.expires_at = utcnow() + timedelta(seconds=int(token.get("expires_in", 3600)))
            await db.commit()
            await db.refresh(cred)
            return cred

    async def disconnect(self, user_id: uuid.UUID, purpose: Purpose) -> bool:
        async with self._sessionmaker() as db:
            cred = await self._get(db, user_id, purpose)
            if cred is None:
                return False
            token_enc = cred.refresh_token_enc or cred.access_token_enc
            await db.execute(delete(OAuthCredential).where(OAuthCredential.id == cred.id))
            await db.commit()
        if token_enc and self._cipher is not None:
            try:  # best effort: also revoke at Google
                async with self._http() as http:
                    await http.post(REVOKE_URL, params={"token": self.cipher.decrypt(token_enc)})
            except httpx.HTTPError:
                pass
        return True

    # --- use --------------------------------------------------------------------------------

    @staticmethod
    async def _get(db: AsyncSession, user_id: uuid.UUID, purpose: str) -> OAuthCredential | None:
        return (
            await db.execute(
                select(OAuthCredential).where(
                    OAuthCredential.user_id == user_id, OAuthCredential.purpose == purpose
                )
            )
        ).scalar_one_or_none()

    async def status(self, user_id: uuid.UUID) -> dict[str, dict[str, Any]]:
        async with self._sessionmaker() as db:
            out: dict[str, dict[str, Any]] = {}
            for purpose in SCOPES:
                cred = await self._get(db, user_id, purpose)
                out[purpose] = {
                    "connected": cred is not None,
                    "account_email": cred.account_email if cred else None,
                    "scopes": cred.scopes if cred else [],
                }
            return out

    async def is_connected(self, user_id: uuid.UUID, purpose: Purpose) -> bool:
        async with self._sessionmaker() as db:
            return await self._get(db, user_id, purpose) is not None

    async def access_token(self, user_id: uuid.UUID, purpose: Purpose) -> AccessToken:
        """A valid access token for this grant, refreshed if it is about to expire."""
        async with self._sessionmaker() as db:
            cred = await self._get(db, user_id, purpose)
            if cred is None or not cred.access_token_enc:
                raise GmailNotConnectedError(f"Gmail is not connected ({purpose})")
            expires = cred.expires_at
            if expires is not None and expires.tzinfo is None:  # SQLite drops tz info
                expires = expires.replace(tzinfo=utcnow().tzinfo)
            if expires is None or expires - EXPIRY_SKEW > utcnow():
                return AccessToken(
                    self.cipher.decrypt(cred.access_token_enc), frozenset(cred.scopes)
                )
            if not cred.refresh_token_enc:
                raise GmailNotConnectedError(f"Gmail token expired; reconnect ({purpose})")
            s = self._settings
            async with self._http() as http:
                resp = await http.post(
                    TOKEN_URL,
                    data={
                        "client_id": s.google_oauth_client_id,
                        "client_secret": s.google_oauth_client_secret,
                        "refresh_token": self.cipher.decrypt(cred.refresh_token_enc),
                        "grant_type": "refresh_token",
                    },
                )
                resp.raise_for_status()
                token = resp.json()
            cred.access_token_enc = self.cipher.encrypt(token["access_token"])
            cred.expires_at = utcnow() + timedelta(seconds=int(token.get("expires_in", 3600)))
            if token.get("scope"):
                cred.scopes = sorted(set(str(token["scope"]).split()))
            await db.commit()
            return AccessToken(token["access_token"], frozenset(cred.scopes))
