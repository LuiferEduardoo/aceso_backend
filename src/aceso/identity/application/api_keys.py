from collections.abc import Callable, Iterable
from datetime import UTC, datetime

from aceso.identity.domain.api_keys import (
    API_KEY_NAME_MAX_LENGTH,
    ApiKey,
    CreatedApiKey,
    Scope,
)
from aceso.identity.domain.ports import ApiKeyRepository, ApiKeySecrets
from aceso.shared.domain.errors import (
    AuthenticationError,
    InvalidOperationError,
    NotFoundError,
)

Clock = Callable[[], datetime]


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _validated_name(name: str) -> str:
    name = name.strip()
    if not 1 <= len(name) <= API_KEY_NAME_MAX_LENGTH:
        raise InvalidOperationError(
            f"API key name must be between 1 and {API_KEY_NAME_MAX_LENGTH} characters"
        )
    return name


def _validated_scopes(scopes: Iterable[Scope]) -> frozenset[Scope]:
    result = frozenset(scopes)
    if not result:
        raise InvalidOperationError("An API key needs at least one scope")
    return result


class CreateApiKey:
    def __init__(
        self, keys: ApiKeyRepository, secrets: ApiKeySecrets, clock: Clock = _utcnow
    ) -> None:
        self._keys = keys
        self._secrets = secrets
        self._clock = clock

    async def execute(
        self,
        user_id: int,
        name: str,
        scopes: Iterable[Scope],
        expires_at: datetime | None = None,
    ) -> CreatedApiKey:
        if expires_at is not None and expires_at <= self._clock():
            raise InvalidOperationError("expires_at must be in the future")
        generated = self._secrets.generate()
        api_key = await self._keys.add(
            ApiKey(
                user_id=user_id,
                name=_validated_name(name),
                prefix=generated.prefix,
                key_hash=generated.key_hash,
                scopes=_validated_scopes(scopes),
                expires_at=expires_at,
            )
        )
        return CreatedApiKey(api_key=api_key, plaintext=generated.plaintext)


class ListApiKeys:
    def __init__(self, keys: ApiKeyRepository) -> None:
        self._keys = keys

    async def execute(self, user_id: int) -> list[ApiKey]:
        return await self._keys.list_for_user(user_id)


class UpdateApiKey:
    def __init__(self, keys: ApiKeyRepository) -> None:
        self._keys = keys

    async def execute(
        self,
        user_id: int,
        api_key_id: int,
        name: str | None = None,
        scopes: Iterable[Scope] | None = None,
    ) -> ApiKey:
        api_key = await self._keys.get(user_id, api_key_id)
        if api_key is None:
            raise NotFoundError("API key not found")
        if name is not None:
            api_key.name = _validated_name(name)
        if scopes is not None:
            api_key.scopes = _validated_scopes(scopes)
        return await self._keys.update(api_key)


class DeleteApiKey:
    def __init__(self, keys: ApiKeyRepository) -> None:
        self._keys = keys

    async def execute(self, user_id: int, api_key_id: int) -> None:
        if not await self._keys.delete(user_id, api_key_id):
            raise NotFoundError("API key not found")


class AuthenticateApiKey:
    """Resolve a presented key to its stored ApiKey and record the usage."""

    def __init__(
        self, keys: ApiKeyRepository, secrets: ApiKeySecrets, clock: Clock = _utcnow
    ) -> None:
        self._keys = keys
        self._secrets = secrets
        self._clock = clock

    async def execute(self, plaintext: str) -> ApiKey:
        prefix = self._secrets.prefix_of(plaintext)
        api_key = await self._keys.get_by_prefix(prefix) if prefix else None
        if api_key is None or not self._secrets.matches(plaintext, api_key.key_hash):
            raise AuthenticationError("Invalid API key")
        now = self._clock()
        if api_key.is_expired(now):
            raise AuthenticationError("API key has expired")
        assert api_key.id is not None
        await self._keys.mark_used(api_key.id, now)
        api_key.last_used_at = now
        return api_key
