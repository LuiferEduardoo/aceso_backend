from datetime import datetime, timedelta

import pytest

from aceso.identity.application.refresh_tokens import StartRefreshSession
from aceso.identity.application.use_cases import GetUser, LoginUser, RegisterUser
from aceso.identity.domain.entities import User
from aceso.identity.domain.refresh_tokens import RefreshPolicy
from aceso.shared.domain.errors import AuthenticationError, ConflictError, NotFoundError
from tests.identity.fakes import FakeOpaqueSecrets, FakeRefreshTokens


class FakeUserRepository:
    def __init__(self) -> None:
        self.users: dict[int, User] = {}

    async def get_by_id(self, user_id: int) -> User | None:
        return self.users.get(user_id)

    async def get_by_email(self, email: str) -> User | None:
        return next((u for u in self.users.values() if u.email == email), None)

    async def add(self, user: User) -> User:
        user.id = len(self.users) + 1
        self.users[user.id] = user
        return user

    async def update_password(self, user_id: int, password_hash: str, changed_at: datetime) -> None:
        user = self.users[user_id]
        user.password_hash = password_hash
        user.password_changed_at = changed_at


class FakeHasher:
    def hash(self, password: str) -> str:
        return f"hashed:{password}"

    def verify(self, password: str, password_hash: str) -> bool:
        return password_hash == f"hashed:{password}"


class FakeTokens:
    def issue(self, user_id: int) -> str:
        return f"token-{user_id}"


def login_user(users: FakeUserRepository) -> LoginUser:
    policy = RefreshPolicy(timedelta(days=30), timedelta(days=180), timedelta(seconds=10))
    sessions = StartRefreshSession(FakeRefreshTokens(), FakeOpaqueSecrets(), policy)
    return LoginUser(users, FakeHasher(), FakeTokens(), sessions)


async def test_register_normalizes_email_and_hashes_password() -> None:
    users = FakeUserRepository()
    user = await RegisterUser(users, FakeHasher()).execute("  Runner@Example.COM ", "password1")
    assert user.email == "runner@example.com"
    assert user.password_hash == "hashed:password1"


async def test_register_rejects_duplicate_email() -> None:
    users = FakeUserRepository()
    await RegisterUser(users, FakeHasher()).execute("a@example.com", "password1")
    with pytest.raises(ConflictError):
        await RegisterUser(users, FakeHasher()).execute("A@example.com", "password2")


async def test_login_returns_token_for_valid_credentials() -> None:
    users = FakeUserRepository()
    await RegisterUser(users, FakeHasher()).execute("a@example.com", "password1")
    tokens = await login_user(users).execute("A@example.com", "password1")
    assert tokens.access_token == "token-1"


@pytest.mark.parametrize(("email", "password"), [("a@example.com", "bad"), ("x@example.com", "p")])
async def test_login_rejects_invalid_credentials(email: str, password: str) -> None:
    users = FakeUserRepository()
    await RegisterUser(users, FakeHasher()).execute("a@example.com", "password1")
    with pytest.raises(AuthenticationError):
        await login_user(users).execute(email, password)


async def test_get_user_raises_when_missing() -> None:
    with pytest.raises(NotFoundError):
        await GetUser(FakeUserRepository()).execute(99)
