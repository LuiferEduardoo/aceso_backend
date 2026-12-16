from datetime import datetime
from typing import Protocol

from aceso.identity.domain.api_keys import ApiKey, GeneratedApiKey
from aceso.identity.domain.entities import User
from aceso.identity.domain.opaque_tokens import GeneratedOpaqueToken
from aceso.identity.domain.password_reset import PasswordResetToken
from aceso.identity.domain.refresh_tokens import RefreshToken


class UserRepository(Protocol):
    async def get_by_id(self, user_id: int) -> User | None: ...

    async def get_by_email(self, email: str) -> User | None: ...

    async def add(self, user: User) -> User: ...

    async def update_password(self, user_id: int, password_hash: str, changed_at: datetime) -> None:
        """Store a new password hash and record when it changed (revokes older sessions)."""
        ...


class PasswordHasher(Protocol):
    def hash(self, password: str) -> str: ...

    def verify(self, password: str, password_hash: str) -> bool: ...


class AccessTokenIssuer(Protocol):
    def issue(self, user_id: int) -> str: ...


class ApiKeyRepository(Protocol):
    async def add(self, api_key: ApiKey) -> ApiKey: ...

    async def get(self, user_id: int, api_key_id: int) -> ApiKey | None: ...

    async def get_by_prefix(self, prefix: str) -> ApiKey | None: ...

    async def list_for_user(self, user_id: int) -> list[ApiKey]:
        """Newest first."""
        ...

    async def update(self, api_key: ApiKey) -> ApiKey: ...

    async def delete(self, user_id: int, api_key_id: int) -> bool: ...

    async def mark_used(self, api_key_id: int, used_at: datetime) -> None: ...


class ApiKeySecrets(Protocol):
    """Generates API keys and checks presented ones against stored hashes."""

    def generate(self) -> GeneratedApiKey: ...

    def prefix_of(self, plaintext: str) -> str | None:
        """Lookup prefix of a presented key, or None when it is malformed."""
        ...

    def matches(self, plaintext: str, key_hash: str) -> bool: ...


class PasswordResetTokenRepository(Protocol):
    async def add(self, token: PasswordResetToken) -> PasswordResetToken: ...

    async def get_by_hash(self, token_hash: str) -> PasswordResetToken | None: ...

    async def consume(self, token_id: int, used_at: datetime) -> bool:
        """Mark the token as used. False when it was already used (lost a concurrent race)."""
        ...

    async def invalidate_unused(self, user_id: int) -> None:
        """Drop every unused token of the user."""
        ...


class OpaqueTokenSecrets(Protocol):
    """Generates opaque tokens (reset links, refresh tokens) and hashes presented ones."""

    def generate(self) -> GeneratedOpaqueToken: ...

    def digest(self, plaintext: str) -> str: ...


class RefreshTokenRepository(Protocol):
    async def add(self, token: RefreshToken) -> RefreshToken: ...

    async def get_by_hash(self, token_hash: str) -> RefreshToken | None: ...

    async def mark_rotated(self, token_id: int, rotated_at: datetime) -> bool:
        """Mark a live token as rotated. False when it was already rotated or revoked."""
        ...

    async def revoke_family(self, family_id: str, revoked_at: datetime) -> None:
        """Revoke every not yet revoked token of the family."""
        ...

    async def revoke_all_for_user(self, user_id: int, revoked_at: datetime) -> None:
        """Revoke every not yet revoked token of the user (all sessions)."""
        ...
