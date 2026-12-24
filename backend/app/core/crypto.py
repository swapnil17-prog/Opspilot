"""Symmetric encryption for secrets at rest (OAuth tokens) and tamper-proof OAuth ``state``."""

import json
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import Settings


class CryptoConfigError(RuntimeError):
    """TOKEN_ENCRYPTION_KEY is missing or invalid."""


class InvalidStateError(ValueError):
    """OAuth state is forged, corrupted or expired."""


class TokenCipher:
    def __init__(self, key: str | bytes) -> None:
        try:
            self._fernet = Fernet(key)
        except (ValueError, TypeError) as exc:
            raise CryptoConfigError(
                "TOKEN_ENCRYPTION_KEY must be a Fernet key (32 url-safe base64 bytes)"
            ) from exc

    @classmethod
    def from_settings(cls, settings: Settings) -> "TokenCipher":
        if not settings.token_encryption_key:
            raise CryptoConfigError("Set TOKEN_ENCRYPTION_KEY to store Google tokens")
        return cls(settings.token_encryption_key)

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode()).decode()

    def decrypt(self, token: str) -> str:
        return self._fernet.decrypt(token.encode()).decode()

    def seal(self, payload: dict[str, Any]) -> str:
        """Encrypted, authenticated, timestamped blob (used as OAuth ``state``)."""
        return self.encrypt(json.dumps(payload, separators=(",", ":")))

    def unseal(self, token: str, *, max_age_seconds: int) -> dict[str, Any]:
        try:
            data = self._fernet.decrypt(token.encode(), ttl=max_age_seconds)
        except InvalidToken as exc:
            raise InvalidStateError("OAuth state is invalid or expired") from exc
        payload: dict[str, Any] = json.loads(data)
        return payload
