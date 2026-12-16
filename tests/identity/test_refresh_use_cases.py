from datetime import UTC, datetime, timedelta

import pytest

from aceso.identity.application.passwords import ChangePassword, ResetPassword
from aceso.identity.application.refresh_tokens import (
    Logout,
    RefreshSession,
    StartRefreshSession,
)
from aceso.identity.application.use_cases import LoginUser, RegisterUser
from aceso.identity.domain.password_reset import PasswordResetToken
from aceso.identity.domain.refresh_tokens import RefreshPolicy
from aceso.shared.domain.errors import AuthenticationError
from tests.identity.fakes import FakeOpaqueSecrets, FakeRefreshTokens
from tests.identity.test_password_use_cases import FakeResetTokens
from tests.identity.test_use_cases import FakeHasher, FakeTokens, FakeUserRepository

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
POLICY = RefreshPolicy(
    token_lifetime=timedelta(days=30),
    session_max=timedelta(days=180),
    reuse_grace=timedelta(seconds=10),
)


class FakeAccessTokens:
    def issue(self, user_id: int) -> str:
        return f"access-{user_id}"


class Clock:
    def __init__(self, now: datetime = NOW) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, delta: timedelta) -> None:
        self.now += delta


class Sessions:
    """Shared fakes plus the use cases under test, all on one controllable clock."""

    def __init__(self) -> None:
        self.tokens = FakeRefreshTokens()
        self.secrets = FakeOpaqueSecrets("refresh")
        self.clock = Clock()

    def start(self) -> StartRefreshSession:
        return StartRefreshSession(self.tokens, self.secrets, POLICY, clock=self.clock)

    def refresh(self) -> RefreshSession:
        return RefreshSession(
            self.tokens, self.secrets, FakeAccessTokens(), POLICY, clock=self.clock
        )

    def logout(self) -> Logout:
        return Logout(self.tokens, self.secrets, clock=self.clock)


@pytest.fixture
def sessions() -> Sessions:
    return Sessions()


async def test_login_issues_access_token_and_new_family(sessions: Sessions) -> None:
    users = FakeUserRepository()
    await RegisterUser(users, FakeHasher()).execute("a@example.com", "password1")
    login = LoginUser(users, FakeHasher(), FakeTokens(), sessions.start())

    first = await login.execute("a@example.com", "password1")
    await login.execute("a@example.com", "password1")

    assert first.access_token == "token-1"
    assert first.refresh_token.plaintext == "refresh-1"
    assert first.refresh_token.expires_at == NOW + POLICY.token_lifetime
    assert first.refresh_token.lifetime == POLICY.token_lifetime
    one, two = sessions.tokens.tokens.values()
    assert one.user_id == 1
    assert one.token_hash == "digest:refresh-1"
    assert one.family_expires_at == NOW + POLICY.session_max
    assert len(one.family_id) == 32
    assert one.family_id != two.family_id  # every login is its own family


async def test_refresh_rotates_the_token_and_slides_expiry(sessions: Sessions) -> None:
    issued = await sessions.start().execute(1)
    sessions.clock.advance(timedelta(days=10))

    result = await sessions.refresh().execute(issued.plaintext)

    assert result.access_token == "access-1"
    assert result.refresh_token.plaintext == "refresh-2"
    assert result.refresh_token.expires_at == sessions.clock.now + POLICY.token_lifetime
    old, new = sessions.tokens.tokens.values()
    assert old.rotated_at == sessions.clock.now
    assert old.revoked_at is None
    assert new.family_id == old.family_id
    assert new.family_expires_at == old.family_expires_at
    assert sessions.tokens.live() == [new]


@pytest.mark.parametrize("plaintext", [None, "", "unknown"])
async def test_refresh_rejects_missing_or_unknown_token(
    sessions: Sessions, plaintext: str | None
) -> None:
    with pytest.raises(AuthenticationError):
        await sessions.refresh().execute(plaintext)


async def test_refresh_rejects_expired_token(sessions: Sessions) -> None:
    issued = await sessions.start().execute(1)
    sessions.clock.advance(POLICY.token_lifetime)

    with pytest.raises(AuthenticationError):
        await sessions.refresh().execute(issued.plaintext)
    [token] = sessions.tokens.tokens.values()
    assert token.rotated_at is None


async def test_refresh_enforces_the_absolute_family_lifetime(sessions: Sessions) -> None:
    plaintext = (await sessions.start().execute(1)).plaintext
    family_end = NOW + POLICY.session_max
    # Keep refreshing well within the idle lifetime until the family is about to end.
    while sessions.clock.now + timedelta(days=25) < family_end:
        sessions.clock.advance(timedelta(days=25))
        issued = (await sessions.refresh().execute(plaintext)).refresh_token
        plaintext = issued.plaintext
        assert issued.expires_at <= family_end

    # The last token is capped at the family end, not a full idle lifetime away.
    assert issued.expires_at == family_end
    assert issued.lifetime < POLICY.token_lifetime
    sessions.clock.now = family_end
    with pytest.raises(AuthenticationError):
        await sessions.refresh().execute(plaintext)


async def test_reuse_within_grace_issues_a_token_without_revoking(sessions: Sessions) -> None:
    issued = await sessions.start().execute(1)
    first = await sessions.refresh().execute(issued.plaintext)
    sessions.clock.advance(POLICY.reuse_grace)

    second = await sessions.refresh().execute(issued.plaintext)

    assert second.refresh_token.plaintext != first.refresh_token.plaintext
    assert all(t.revoked_at is None for t in sessions.tokens.tokens.values())
    assert {t.token_hash for t in sessions.tokens.live()} == {
        "digest:refresh-2",
        "digest:refresh-3",
    }


async def test_reuse_after_grace_revokes_the_whole_family(sessions: Sessions) -> None:
    issued = await sessions.start().execute(1)
    other_login = await sessions.start().execute(1)
    rotated = await sessions.refresh().execute(issued.plaintext)
    sessions.clock.advance(POLICY.reuse_grace + timedelta(seconds=1))

    with pytest.raises(AuthenticationError):
        await sessions.refresh().execute(issued.plaintext)
    with pytest.raises(AuthenticationError):
        await sessions.refresh().execute(rotated.refresh_token.plaintext)

    family = {t.family_id for t in sessions.tokens.tokens.values() if t.revoked_at is not None}
    assert len(family) == 1
    # Another login of the same user is untouched.
    await sessions.refresh().execute(other_login.plaintext)


async def test_logout_revokes_the_family(sessions: Sessions) -> None:
    issued = await sessions.start().execute(1)
    other_login = await sessions.start().execute(1)
    rotated = await sessions.refresh().execute(issued.plaintext)

    await sessions.logout().execute(rotated.refresh_token.plaintext)

    with pytest.raises(AuthenticationError):
        await sessions.refresh().execute(rotated.refresh_token.plaintext)
    with pytest.raises(AuthenticationError):  # even within the grace period
        await sessions.refresh().execute(issued.plaintext)
    await sessions.refresh().execute(other_login.plaintext)


@pytest.mark.parametrize("plaintext", [None, "", "unknown"])
async def test_logout_ignores_missing_or_unknown_token(
    sessions: Sessions, plaintext: str | None
) -> None:
    await sessions.start().execute(1)
    await sessions.logout().execute(plaintext)
    assert len(sessions.tokens.live()) == 1


async def _user_with_sessions(sessions: Sessions) -> FakeUserRepository:
    """User 1 with two logins and user 2 with one."""
    users = FakeUserRepository()
    await RegisterUser(users, FakeHasher()).execute("a@example.com", "old-password")
    await RegisterUser(users, FakeHasher()).execute("b@example.com", "password")
    await sessions.start().execute(1)
    await sessions.start().execute(1)
    await sessions.start().execute(2)
    return users


async def test_change_password_revokes_all_refresh_tokens_of_the_user(
    sessions: Sessions,
) -> None:
    users = await _user_with_sessions(sessions)
    await ChangePassword(
        users, FakeHasher(), FakeResetTokens(), sessions.tokens, clock=sessions.clock
    ).execute(1, "old-password", "new-password")

    assert [t.user_id for t in sessions.tokens.live()] == [2]
    revoked = [t for t in sessions.tokens.tokens.values() if t.user_id == 1]
    assert all(t.revoked_at == NOW for t in revoked)


async def test_reset_password_revokes_all_refresh_tokens_of_the_user(
    sessions: Sessions,
) -> None:
    users = await _user_with_sessions(sessions)
    reset_tokens = FakeResetTokens()
    await reset_tokens.add(PasswordResetToken(1, "digest:reset", NOW + timedelta(minutes=30)))
    await ResetPassword(
        users,
        FakeHasher(),
        reset_tokens,
        FakeOpaqueSecrets(),
        sessions.tokens,
        clock=sessions.clock,
    ).execute("reset", "new-password")

    assert [t.user_id for t in sessions.tokens.live()] == [2]
