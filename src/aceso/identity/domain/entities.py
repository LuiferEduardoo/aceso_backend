from dataclasses import dataclass
from datetime import datetime


@dataclass(slots=True)
class User:
    email: str
    password_hash: str
    id: int | None = None
    created_at: datetime | None = None
    password_changed_at: datetime | None = None

    def accepts_token_issued_at(self, issued_at: datetime) -> bool:
        """Whether an access token issued at `issued_at` is still valid.

        Changing the password revokes earlier tokens. JWT `iat` has second precision, so the
        change time is truncated to the second: a token issued right after the change (in the
        same second) stays valid.
        """
        if self.password_changed_at is None:
            return True
        return issued_at >= self.password_changed_at.replace(microsecond=0)


def normalize_email(email: str) -> str:
    return email.strip().lower()
