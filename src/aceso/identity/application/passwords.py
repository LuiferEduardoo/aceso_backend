from datetime import UTC, datetime, timedelta
from html import escape

from aceso.identity.application.api_keys import Clock
from aceso.identity.domain.entities import normalize_email
from aceso.identity.domain.password_reset import PasswordResetToken
from aceso.identity.domain.ports import (
    OpaqueTokenSecrets,
    PasswordHasher,
    PasswordResetTokenRepository,
    RefreshTokenRepository,
    UserRepository,
)
from aceso.shared.domain.email import EmailMessage, EmailSender
from aceso.shared.domain.errors import InvalidOperationError, NotFoundError

INVALID_RESET_TOKEN = "Invalid or expired reset token"


def _utcnow() -> datetime:
    return datetime.now(UTC)


def password_reset_email(to: str, link: str, expires_in: timedelta) -> EmailMessage:
    minutes = int(expires_in.total_seconds() // 60)
    validity = f"This link expires in {minutes} minutes and can only be used once."
    ignore = (
        "If you did not request a password reset, you can ignore this email; "
        "your password will not change."
    )
    text = (
        "Hi,\n\n"
        "We received a request to reset the password of your Aceso account. "
        "Open the link below to choose a new password:\n\n"
        f"{link}\n\n"
        f"{validity}\n\n"
        f"{ignore}\n"
    )
    safe_link = escape(link, quote=True)
    html = (
        "<p>Hi,</p>"
        "<p>We received a request to reset the password of your Aceso account. "
        "Click the link below to choose a new password:</p>"
        f'<p><a href="{safe_link}">Reset your password</a></p>'
        f"<p>{validity}</p>"
        f"<p>{ignore}</p>"
    )
    return EmailMessage(to=to, subject="Reset your Aceso password", text=text, html=html)


class ChangePassword:
    def __init__(
        self,
        users: UserRepository,
        hasher: PasswordHasher,
        reset_tokens: PasswordResetTokenRepository,
        refresh_tokens: RefreshTokenRepository,
        clock: Clock = _utcnow,
    ) -> None:
        self._users = users
        self._hasher = hasher
        self._reset_tokens = reset_tokens
        self._refresh_tokens = refresh_tokens
        self._clock = clock

    async def execute(self, user_id: int, current_password: str, new_password: str) -> None:
        """Replace the password and end every session (access and refresh tokens) of the user."""
        user = await self._users.get_by_id(user_id)
        if user is None:
            raise NotFoundError("User not found")
        if not self._hasher.verify(current_password, user.password_hash):
            raise InvalidOperationError("Current password is incorrect")
        if self._hasher.verify(new_password, user.password_hash):
            raise InvalidOperationError("New password must differ from the current password")
        now = self._clock()
        await self._users.update_password(user_id, self._hasher.hash(new_password), now)
        await self._reset_tokens.invalidate_unused(user_id)
        await self._refresh_tokens.revoke_all_for_user(user_id, now)


class RequestPasswordReset:
    """Email a single-use reset link. Unknown emails are ignored silently (no enumeration)."""

    def __init__(
        self,
        users: UserRepository,
        reset_tokens: PasswordResetTokenRepository,
        secrets: OpaqueTokenSecrets,
        emails: EmailSender,
        reset_url: str,
        expires_in: timedelta,
        clock: Clock = _utcnow,
    ) -> None:
        self._users = users
        self._reset_tokens = reset_tokens
        self._secrets = secrets
        self._emails = emails
        self._reset_url = reset_url
        self._expires_in = expires_in
        self._clock = clock

    async def execute(self, email: str) -> None:
        user = await self._users.get_by_email(normalize_email(email))
        if user is None:
            return
        assert user.id is not None
        await self._reset_tokens.invalidate_unused(user.id)
        generated = self._secrets.generate()
        await self._reset_tokens.add(
            PasswordResetToken(
                user_id=user.id,
                token_hash=generated.token_hash,
                expires_at=self._clock() + self._expires_in,
            )
        )
        link = f"{self._reset_url}?token={generated.plaintext}"
        await self._emails.send(password_reset_email(user.email, link, self._expires_in))


class ResetPassword:
    def __init__(
        self,
        users: UserRepository,
        hasher: PasswordHasher,
        reset_tokens: PasswordResetTokenRepository,
        secrets: OpaqueTokenSecrets,
        refresh_tokens: RefreshTokenRepository,
        clock: Clock = _utcnow,
    ) -> None:
        self._users = users
        self._hasher = hasher
        self._reset_tokens = reset_tokens
        self._secrets = secrets
        self._refresh_tokens = refresh_tokens
        self._clock = clock

    async def execute(self, token: str, new_password: str) -> None:
        """Set a new password from a reset token and end every session of the user."""
        now = self._clock()
        stored = await self._reset_tokens.get_by_hash(self._secrets.digest(token))
        if stored is None or not stored.is_usable(now):
            raise InvalidOperationError(INVALID_RESET_TOKEN)
        assert stored.id is not None
        if not await self._reset_tokens.consume(stored.id, now):
            raise InvalidOperationError(INVALID_RESET_TOKEN)
        await self._users.update_password(stored.user_id, self._hasher.hash(new_password), now)
        await self._reset_tokens.invalidate_unused(stored.user_id)
        await self._refresh_tokens.revoke_all_for_user(stored.user_id, now)
