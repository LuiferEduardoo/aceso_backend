from datetime import UTC, datetime, timedelta

import pytest

from aceso.identity.application.api_keys import (
    AuthenticateApiKey,
    CreateApiKey,
    DeleteApiKey,
    ListApiKeys,
    UpdateApiKey,
)
from aceso.identity.domain.api_keys import ApiKey, GeneratedApiKey, Principal, Scope, ScopeModule
from aceso.identity.domain.entities import User
from aceso.identity.infrastructure.api_key_secrets import Sha256ApiKeySecrets
from aceso.shared.domain.errors import (
    AuthenticationError,
    InvalidOperationError,
    NotFoundError,
    PermissionDeniedError,
)

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)


def clock() -> datetime:
    return NOW


class FakeApiKeyRepository:
    def __init__(self) -> None:
        self.keys: dict[int, ApiKey] = {}
        self.used: list[tuple[int, datetime]] = []

    async def add(self, api_key: ApiKey) -> ApiKey:
        api_key.id = len(self.keys) + 1
        api_key.created_at = NOW
        self.keys[api_key.id] = api_key
        return api_key

    async def get(self, user_id: int, api_key_id: int) -> ApiKey | None:
        key = self.keys.get(api_key_id)
        return key if key is not None and key.user_id == user_id else None

    async def get_by_prefix(self, prefix: str) -> ApiKey | None:
        return next((k for k in self.keys.values() if k.prefix == prefix), None)

    async def list_for_user(self, user_id: int) -> list[ApiKey]:
        keys = [k for k in self.keys.values() if k.user_id == user_id]
        return sorted(keys, key=lambda k: k.id or 0, reverse=True)

    async def update(self, api_key: ApiKey) -> ApiKey:
        assert api_key.id is not None
        self.keys[api_key.id] = api_key
        return api_key

    async def delete(self, user_id: int, api_key_id: int) -> bool:
        if await self.get(user_id, api_key_id) is None:
            return False
        del self.keys[api_key_id]
        return True

    async def mark_used(self, api_key_id: int, used_at: datetime) -> None:
        self.used.append((api_key_id, used_at))


class FakeSecrets:
    def __init__(self) -> None:
        self.counter = 0

    def generate(self) -> GeneratedApiKey:
        self.counter += 1
        prefix = f"prefix{self.counter:02d}"
        plaintext = f"aceso_{prefix}_secret{self.counter}"
        return GeneratedApiKey(plaintext=plaintext, prefix=prefix, key_hash=f"hash:{plaintext}")

    def prefix_of(self, plaintext: str) -> str | None:
        parts = plaintext.split("_", 2)
        return parts[1] if len(parts) == 3 else None

    def matches(self, plaintext: str, key_hash: str) -> bool:
        return key_hash == f"hash:{plaintext}"


async def _create(
    keys: FakeApiKeyRepository,
    secrets: FakeSecrets,
    user_id: int = 1,
    scopes: tuple[Scope, ...] = (Scope.GYM_READ,),
    expires_at: datetime | None = None,
) -> str:
    created = await CreateApiKey(keys, secrets, clock).execute(
        user_id, "My key", scopes, expires_at
    )
    return created.plaintext


async def test_create_returns_plaintext_once_and_stores_only_the_hash() -> None:
    keys, secrets = FakeApiKeyRepository(), FakeSecrets()
    created = await CreateApiKey(keys, secrets, clock).execute(
        1, "  CI bot ", [Scope.GYM_READ, Scope.GYM_READ, Scope.GYM_WRITE]
    )

    stored = keys.keys[created.api_key.id or 0]
    assert created.plaintext.startswith("aceso_")
    assert stored.key_hash == f"hash:{created.plaintext}"
    assert created.plaintext not in (stored.name, stored.prefix, stored.key_hash)
    assert stored.name == "CI bot"
    assert stored.scopes == frozenset({Scope.GYM_READ, Scope.GYM_WRITE})


async def test_create_rejects_past_expiry_and_empty_scopes() -> None:
    keys, secrets = FakeApiKeyRepository(), FakeSecrets()
    with pytest.raises(InvalidOperationError):
        await _create(keys, secrets, expires_at=NOW - timedelta(seconds=1))
    with pytest.raises(InvalidOperationError):
        await _create(keys, secrets, scopes=())
    assert keys.keys == {}


async def test_list_only_returns_own_keys_newest_first() -> None:
    keys, secrets = FakeApiKeyRepository(), FakeSecrets()
    await _create(keys, secrets, user_id=1)
    await _create(keys, secrets, user_id=2)
    await _create(keys, secrets, user_id=1)

    listed = await ListApiKeys(keys).execute(1)
    assert [k.id for k in listed] == [3, 1]


async def test_update_reassigns_scopes_and_name() -> None:
    keys, secrets = FakeApiKeyRepository(), FakeSecrets()
    await _create(keys, secrets)

    updated = await UpdateApiKey(keys).execute(
        1, 1, name="Renamed", scopes=[Scope.PLANNER_READ, Scope.PLANNER_WRITE]
    )
    assert updated.name == "Renamed"
    assert updated.scopes == frozenset({Scope.PLANNER_READ, Scope.PLANNER_WRITE})


async def test_update_foreign_key_is_not_found() -> None:
    keys, secrets = FakeApiKeyRepository(), FakeSecrets()
    await _create(keys, secrets, user_id=1)
    with pytest.raises(NotFoundError):
        await UpdateApiKey(keys).execute(2, 1, scopes=[Scope.GYM_WRITE])


async def test_delete_foreign_key_is_not_found_and_keeps_it() -> None:
    keys, secrets = FakeApiKeyRepository(), FakeSecrets()
    await _create(keys, secrets, user_id=1)
    with pytest.raises(NotFoundError):
        await DeleteApiKey(keys).execute(2, 1)
    assert 1 in keys.keys

    await DeleteApiKey(keys).execute(1, 1)
    assert keys.keys == {}


async def test_authenticate_valid_key_records_usage() -> None:
    keys, secrets = FakeApiKeyRepository(), FakeSecrets()
    plaintext = await _create(keys, secrets)

    api_key = await AuthenticateApiKey(keys, secrets, clock).execute(plaintext)
    assert api_key.id == 1
    assert api_key.last_used_at == NOW
    assert keys.used == [(1, NOW)]


async def test_authenticate_rejects_unknown_tampered_and_malformed_keys() -> None:
    keys, secrets = FakeApiKeyRepository(), FakeSecrets()
    plaintext = await _create(keys, secrets)
    authenticate = AuthenticateApiKey(keys, secrets, clock)

    for presented in ("aceso_unknown1_secret", plaintext + "x", "garbage"):
        with pytest.raises(AuthenticationError):
            await authenticate.execute(presented)
    assert keys.used == []


async def test_authenticate_rejects_expired_key() -> None:
    keys, secrets = FakeApiKeyRepository(), FakeSecrets()
    plaintext = await _create(keys, secrets, expires_at=NOW + timedelta(minutes=5))

    later = AuthenticateApiKey(keys, secrets, lambda: NOW + timedelta(minutes=5))
    with pytest.raises(AuthenticationError):
        await later.execute(plaintext)
    assert keys.used == []


def test_principal_scope_rules() -> None:
    user = User(email="a@example.com", password_hash="x", id=1)
    session = Principal(user=user)
    api_key = Principal(user=user, api_key_id=1, scopes=frozenset({Scope.GYM_WRITE}))

    assert session.allows(Scope.HEALTH_WRITE)
    session.ensure_session()
    assert api_key.allows(Scope.for_module(ScopeModule.GYM, write=True))
    assert not api_key.allows(Scope.for_module(ScopeModule.GYM, write=False))
    with pytest.raises(PermissionDeniedError):
        api_key.ensure_scope(Scope.GYM_READ)
    with pytest.raises(PermissionDeniedError):
        api_key.ensure_session()


def test_sha256_secrets_generate_parse_and_match() -> None:
    secrets = Sha256ApiKeySecrets()
    generated = secrets.generate()

    assert generated.plaintext.startswith(f"aceso_{generated.prefix}_")
    assert secrets.prefix_of(generated.plaintext) == generated.prefix
    assert secrets.matches(generated.plaintext, generated.key_hash)
    assert not secrets.matches(generated.plaintext + "x", generated.key_hash)
    assert len(generated.key_hash) == 64
    for malformed in (
        "",
        "aceso_",
        "other_abcdefgh_secret",
        "aceso_short_secret",
        "aceso_abcdefgh_",
    ):
        assert secrets.prefix_of(malformed) is None
