from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from aceso.identity.domain.entities import User
from aceso.shared.domain.errors import PermissionDeniedError

API_KEY_NAME_MAX_LENGTH = 100


class ScopeModule(StrEnum):
    """Feature modules an API key can be granted access to."""

    GYM = "gym"
    HEALTH = "health"
    RUNNING = "running"
    PLANNER = "planner"


class Scope(StrEnum):
    """`<module>:<access>` permission. `write` does not imply `read`."""

    GYM_READ = "gym:read"
    GYM_WRITE = "gym:write"
    HEALTH_READ = "health:read"
    HEALTH_WRITE = "health:write"
    RUNNING_READ = "running:read"
    RUNNING_WRITE = "running:write"
    PLANNER_READ = "planner:read"
    PLANNER_WRITE = "planner:write"

    @classmethod
    def for_module(cls, module: ScopeModule, *, write: bool) -> "Scope":
        return cls(f"{module.value}:{'write' if write else 'read'}")


@dataclass(slots=True)
class ApiKey:
    user_id: int
    name: str
    prefix: str
    key_hash: str
    scopes: frozenset[Scope]
    expires_at: datetime | None = None
    id: int | None = None
    created_at: datetime | None = None
    last_used_at: datetime | None = None

    def is_expired(self, now: datetime) -> bool:
        return self.expires_at is not None and self.expires_at <= now


@dataclass(frozen=True, slots=True)
class GeneratedApiKey:
    """A freshly generated key: the plaintext is shown once, only the hash is stored."""

    plaintext: str
    prefix: str
    key_hash: str


@dataclass(frozen=True, slots=True)
class CreatedApiKey:
    api_key: ApiKey
    plaintext: str


@dataclass(frozen=True, slots=True)
class Principal:
    """Who is calling. A session (JWT) has full access; an API key only its scopes."""

    user: User
    api_key_id: int | None = None
    scopes: frozenset[Scope] = frozenset()

    @property
    def is_session(self) -> bool:
        return self.api_key_id is None

    def allows(self, scope: Scope) -> bool:
        return self.is_session or scope in self.scopes

    def ensure_scope(self, scope: Scope) -> None:
        if not self.allows(scope):
            raise PermissionDeniedError(f"API key lacks the '{scope.value}' scope")

    def ensure_session(self) -> None:
        if not self.is_session:
            raise PermissionDeniedError("This operation requires a user session, not an API key")
