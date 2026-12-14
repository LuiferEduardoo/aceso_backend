from dataclasses import dataclass
from datetime import datetime


@dataclass(slots=True)
class PasswordResetToken:
    """A single-use password reset token; only the hash of the secret is stored."""

    user_id: int
    token_hash: str
    expires_at: datetime
    used_at: datetime | None = None
    id: int | None = None
    created_at: datetime | None = None

    def is_usable(self, now: datetime) -> bool:
        return self.used_at is None and now < self.expires_at


@dataclass(frozen=True, slots=True)
class GeneratedResetToken:
    """A freshly generated token: the plaintext is emailed once, only the hash is stored."""

    plaintext: str
    token_hash: str
