from datetime import UTC, datetime, timedelta

import pytest

from aceso.identity.application.passwords import (
    ChangePassword,
    RequestPasswordReset,
    ResetPassword,
)
from aceso.identity.domain.entities import User
from aceso.identity.domain.opaque_tokens import GeneratedOpaqueToken
from aceso.identity.domain.password_reset import PasswordResetToken
from aceso.shared.domain.email import EmailMessage
from aceso.shared.domain.errors import InvalidOperationError
from tests.identity.fakes import FakeRefreshTokens
from tests.identity.test_use_cases import FakeHasher, FakeUserRepository

NOW = datetime(2026, 12, 14, 12, 0, 30, 500_000, tzinfo=UTC)
EXPIRES_IN = timedelta(minutes=30)
RESET_URL = "http://frontend.test/reset-password"


class FakeResetTokens:
    def __init__(self) -> None:
        self.tokens: dict[int, PasswordResetToken] = {}
        self._next_id = 1

    async def add(self, token: PasswordResetToken) -> PasswordResetToken:
        token.id = self._next_id
        self._next_id += 1
        self.tokens[token.id] = token
        return token

    async def get_by_hash(self, token_hash: str) -> PasswordResetToken | None:
        return next((t for t in self.tokens.values() if t.token_hash == token_hash), None)

    async def consume(self, token_id: int, used_at: datetime) -> bool:
        token = self.tokens[token_id]
        if token.used_at is not None:
            return False
        token.used_at = used_at
        return True

    async def invalidate_unused(self, user_id: int) -> None:
        self.tokens = {
            k: t for k, t in self.tokens.items() if t.user_id != user_id or t.used_at is not None
        }


class FakeSecrets:
    def __init__(self) -> None:
        self._count = 0

    def generate(self) -> GeneratedOpaqueToken:
        self._count += 1
        plaintext = f"token-{self._count}"
        return GeneratedOpaqueToken(plaintext=plaintext, token_hash=self.digest(plaintext))

    def digest(self, plaintext: str) -> str:
        return f"digest:{plaintext}"


class FakeEmails:
    def __init__(self) -> None:
        self.sent: list[EmailMessage] = []

    async def send(self, message: EmailMessage) -> None:
        self.sent.append(message)


@pytest.fixture
async def users() -> FakeUserRepository:
    repo = FakeUserRepository()
    await repo.add(User(email="a@example.com", password_hash="hashed:old-password"))
    return repo


def request_reset(
    users: FakeUserRepository, tokens: FakeResetTokens, emails: FakeEmails
) -> RequestPasswordReset:
    return RequestPasswordReset(
        users, tokens, FakeSecrets(), emails, RESET_URL, EXPIRES_IN, clock=lambda: NOW
    )


def reset(users: FakeUserRepository, tokens: FakeResetTokens, now: datetime) -> ResetPassword:
    return ResetPassword(
        users, FakeHasher(), tokens, FakeSecrets(), FakeRefreshTokens(), clock=lambda: now
    )


async def test_change_password_updates_hash_and_change_time(users: FakeUserRepository) -> None:
    tokens = FakeResetTokens()
    await tokens.add(PasswordResetToken(1, "digest:pending", NOW + EXPIRES_IN))
    await ChangePassword(
        users, FakeHasher(), tokens, FakeRefreshTokens(), clock=lambda: NOW
    ).execute(1, "old-password", "new-password")
    assert users.users[1].password_hash == "hashed:new-password"
    assert users.users[1].password_changed_at == NOW
    assert tokens.tokens == {}


async def test_change_password_rejects_wrong_current_password(users: FakeUserRepository) -> None:
    with pytest.raises(InvalidOperationError, match="Current password is incorrect"):
        await ChangePassword(users, FakeHasher(), FakeResetTokens(), FakeRefreshTokens()).execute(
            1, "wrong", "new-password"
        )
    assert users.users[1].password_hash == "hashed:old-password"


async def test_change_password_rejects_same_password(users: FakeUserRepository) -> None:
    with pytest.raises(InvalidOperationError, match="must differ"):
        await ChangePassword(users, FakeHasher(), FakeResetTokens(), FakeRefreshTokens()).execute(
            1, "old-password", "old-password"
        )


async def test_request_reset_creates_token_and_emails_link(users: FakeUserRepository) -> None:
    tokens, emails = FakeResetTokens(), FakeEmails()
    await request_reset(users, tokens, emails).execute("  A@Example.com ")

    [token] = tokens.tokens.values()
    assert token.user_id == 1
    assert token.token_hash == "digest:token-1"
    assert token.expires_at == NOW + EXPIRES_IN
    [message] = emails.sent
    assert message.to == "a@example.com"
    assert f"{RESET_URL}?token=token-1" in message.text
    assert f"{RESET_URL}?token=token-1" in message.html
    assert "30 minutes" in message.text


async def test_request_reset_for_unknown_email_does_nothing(users: FakeUserRepository) -> None:
    tokens, emails = FakeResetTokens(), FakeEmails()
    await request_reset(users, tokens, emails).execute("nobody@example.com")
    assert tokens.tokens == {}
    assert emails.sent == []


async def test_new_reset_request_invalidates_previous_token(users: FakeUserRepository) -> None:
    tokens, emails = FakeResetTokens(), FakeEmails()
    use_case = request_reset(users, tokens, emails)
    await use_case.execute("a@example.com")
    await use_case.execute("a@example.com")

    assert [t.token_hash for t in tokens.tokens.values()] == ["digest:token-2"]
    with pytest.raises(InvalidOperationError):
        await reset(users, tokens, NOW).execute("token-1", "new-password")


async def test_reset_password_sets_hash_and_consumes_token(users: FakeUserRepository) -> None:
    tokens = FakeResetTokens()
    await request_reset(users, tokens, FakeEmails()).execute("a@example.com")
    later = NOW + timedelta(minutes=5)

    await reset(users, tokens, later).execute("token-1", "new-password")

    assert users.users[1].password_hash == "hashed:new-password"
    assert users.users[1].password_changed_at == later
    [token] = tokens.tokens.values()
    assert token.used_at == later


async def test_reset_password_invalidates_other_tokens(users: FakeUserRepository) -> None:
    tokens = FakeResetTokens()
    used = await tokens.add(PasswordResetToken(1, "digest:a", NOW + EXPIRES_IN))
    await tokens.add(PasswordResetToken(1, "digest:b", NOW + EXPIRES_IN))
    await tokens.add(PasswordResetToken(2, "digest:other-user", NOW + EXPIRES_IN))

    await reset(users, tokens, NOW).execute("a", "new-password")

    assert {t.token_hash for t in tokens.tokens.values()} == {"digest:a", "digest:other-user"}
    assert used.used_at == NOW


@pytest.mark.parametrize(
    ("token", "now"),
    [
        ("unknown", NOW),
        ("token-1", NOW + EXPIRES_IN),  # expired
    ],
)
async def test_reset_password_rejects_unknown_or_expired_token(
    users: FakeUserRepository, token: str, now: datetime
) -> None:
    tokens = FakeResetTokens()
    await request_reset(users, tokens, FakeEmails()).execute("a@example.com")
    with pytest.raises(InvalidOperationError, match="Invalid or expired reset token"):
        await reset(users, tokens, now).execute(token, "new-password")
    assert users.users[1].password_hash == "hashed:old-password"


async def test_reset_password_rejects_used_token(users: FakeUserRepository) -> None:
    tokens = FakeResetTokens()
    await request_reset(users, tokens, FakeEmails()).execute("a@example.com")
    await reset(users, tokens, NOW).execute("token-1", "new-password")
    with pytest.raises(InvalidOperationError, match="Invalid or expired reset token"):
        await reset(users, tokens, NOW).execute("token-1", "another-password")
    assert users.users[1].password_hash == "hashed:new-password"


def test_user_accepts_tokens_issued_in_the_second_of_the_change() -> None:
    user = User(email="a@example.com", password_hash="h", password_changed_at=NOW)
    assert user.accepts_token_issued_at(NOW.replace(microsecond=0))
    assert user.accepts_token_issued_at(NOW + timedelta(seconds=1))
    assert not user.accepts_token_issued_at(NOW - timedelta(seconds=1))
    assert User(email="a@example.com", password_hash="h").accepts_token_issued_at(NOW)
