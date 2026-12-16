from dataclasses import dataclass
from datetime import datetime, timedelta


@dataclass(frozen=True, slots=True)
class RefreshPolicy:
    """Lifetimes that govern refresh token rotation.

    - `token_lifetime`: sliding idle lifetime, renewed on every rotation.
    - `session_max`: absolute lifetime of a family, counted from its first token.
    - `reuse_grace`: how long after its rotation an old token may still be presented
      (e.g. two tabs refreshing at once) without being treated as stolen.
    """

    token_lifetime: timedelta
    session_max: timedelta
    reuse_grace: timedelta


@dataclass(slots=True)
class RefreshToken:
    """One link of a rotating refresh token family; only the hash of the secret is stored."""

    user_id: int
    family_id: str
    token_hash: str
    expires_at: datetime
    family_expires_at: datetime
    revoked_at: datetime | None = None
    rotated_at: datetime | None = None
    id: int | None = None
    created_at: datetime | None = None

    def is_expired(self, now: datetime) -> bool:
        return now >= self.expires_at or now >= self.family_expires_at

    def reused_within_grace(self, now: datetime, grace: timedelta) -> bool:
        return self.rotated_at is not None and now - self.rotated_at <= grace


@dataclass(frozen=True, slots=True)
class IssuedRefreshToken:
    """A refresh token handed to the client: `lifetime` is its remaining validity."""

    plaintext: str
    expires_at: datetime
    lifetime: timedelta


@dataclass(frozen=True, slots=True)
class AuthTokens:
    access_token: str
    refresh_token: IssuedRefreshToken
