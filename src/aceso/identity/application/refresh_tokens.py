from datetime import UTC, datetime
from uuid import uuid4

from aceso.identity.application.api_keys import Clock
from aceso.identity.domain.ports import (
    AccessTokenIssuer,
    OpaqueTokenSecrets,
    RefreshTokenRepository,
)
from aceso.identity.domain.refresh_tokens import (
    AuthTokens,
    IssuedRefreshToken,
    RefreshPolicy,
    RefreshToken,
)
from aceso.shared.domain.errors import AuthenticationError

INVALID_REFRESH_TOKEN = "Invalid or expired refresh token"


def _utcnow() -> datetime:
    return datetime.now(UTC)


async def _issue(
    tokens: RefreshTokenRepository,
    secrets: OpaqueTokenSecrets,
    policy: RefreshPolicy,
    *,
    user_id: int,
    family_id: str,
    family_expires_at: datetime,
    now: datetime,
) -> IssuedRefreshToken:
    """Store a new token of the family; its sliding expiry never outlives the family."""
    generated = secrets.generate()
    expires_at = min(now + policy.token_lifetime, family_expires_at)
    await tokens.add(
        RefreshToken(
            user_id=user_id,
            family_id=family_id,
            token_hash=generated.token_hash,
            expires_at=expires_at,
            family_expires_at=family_expires_at,
        )
    )
    return IssuedRefreshToken(
        plaintext=generated.plaintext, expires_at=expires_at, lifetime=expires_at - now
    )


class StartRefreshSession:
    """Start a new refresh token family (one per login)."""

    def __init__(
        self,
        tokens: RefreshTokenRepository,
        secrets: OpaqueTokenSecrets,
        policy: RefreshPolicy,
        clock: Clock = _utcnow,
    ) -> None:
        self._tokens = tokens
        self._secrets = secrets
        self._policy = policy
        self._clock = clock

    async def execute(self, user_id: int) -> IssuedRefreshToken:
        now = self._clock()
        return await _issue(
            self._tokens,
            self._secrets,
            self._policy,
            user_id=user_id,
            family_id=uuid4().hex,
            family_expires_at=now + self._policy.session_max,
            now=now,
        )


class RefreshSession:
    """Exchange a refresh token for a new access token and a rotated refresh token.

    Every refresh token is single use. Presenting a live token atomically marks it rotated
    (a conditional update, so two concurrent requests cannot both rotate it) and issues a new
    token in the same family. Its idle lifetime slides on every rotation, but no token ever
    outlives the family's absolute lifetime, counted from the login that started it.

    Presenting a token that was already rotated:

    - within `policy.reuse_grace` of its rotation, it is treated as a benign race (e.g. two
      browser tabs refreshing at once): a fresh token of the same family is issued and
      nothing is revoked;
    - after the grace period, it is treated as theft: the whole family is revoked, so both
      the attacker and the legitimate client must log in again.

    Missing, unknown, expired and revoked tokens are rejected with AuthenticationError.
    The family revocation is a side effect that must be persisted even though the call
    fails, so callers must not roll back the transaction on that error.
    """

    def __init__(
        self,
        tokens: RefreshTokenRepository,
        secrets: OpaqueTokenSecrets,
        access_tokens: AccessTokenIssuer,
        policy: RefreshPolicy,
        clock: Clock = _utcnow,
    ) -> None:
        self._tokens = tokens
        self._secrets = secrets
        self._access_tokens = access_tokens
        self._policy = policy
        self._clock = clock

    async def execute(self, plaintext: str | None) -> AuthTokens:
        now = self._clock()
        stored = await self._find(plaintext)
        if stored is not None and stored.rotated_at is None and not stored.is_expired(now):
            assert stored.id is not None
            if await self._tokens.mark_rotated(stored.id, now):
                return await self._issue_successor(stored, now)
            # Lost a concurrent rotation (or revocation): re-read and judge it as a reuse.
            stored = await self._find(plaintext)
        if stored is None or stored.revoked_at is not None:
            raise AuthenticationError(INVALID_REFRESH_TOKEN)
        if stored.rotated_at is None:  # live but expired
            raise AuthenticationError(INVALID_REFRESH_TOKEN)
        if stored.reused_within_grace(now, self._policy.reuse_grace) and not stored.is_expired(now):
            return await self._issue_successor(stored, now)
        await self._tokens.revoke_family(stored.family_id, now)
        raise AuthenticationError(INVALID_REFRESH_TOKEN)

    async def _find(self, plaintext: str | None) -> RefreshToken | None:
        if not plaintext:
            return None
        return await self._tokens.get_by_hash(self._secrets.digest(plaintext))

    async def _issue_successor(self, previous: RefreshToken, now: datetime) -> AuthTokens:
        refresh_token = await _issue(
            self._tokens,
            self._secrets,
            self._policy,
            user_id=previous.user_id,
            family_id=previous.family_id,
            family_expires_at=previous.family_expires_at,
            now=now,
        )
        return AuthTokens(
            access_token=self._access_tokens.issue(previous.user_id),
            refresh_token=refresh_token,
        )


class Logout:
    """Revoke the whole family of the presented refresh token. Unknown tokens are ignored."""

    def __init__(
        self,
        tokens: RefreshTokenRepository,
        secrets: OpaqueTokenSecrets,
        clock: Clock = _utcnow,
    ) -> None:
        self._tokens = tokens
        self._secrets = secrets
        self._clock = clock

    async def execute(self, plaintext: str | None) -> None:
        if not plaintext:
            return
        stored = await self._tokens.get_by_hash(self._secrets.digest(plaintext))
        if stored is not None:
            await self._tokens.revoke_family(stored.family_id, self._clock())
