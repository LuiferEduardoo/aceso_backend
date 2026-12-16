from datetime import timedelta
from typing import Annotated

from fastapi import Depends, Request, params
from fastapi.security import APIKeyHeader, OAuth2PasswordBearer

from aceso.identity.application.api_keys import AuthenticateApiKey
from aceso.identity.application.use_cases import GetUser
from aceso.identity.domain.api_keys import Principal, Scope, ScopeModule
from aceso.identity.domain.entities import User
from aceso.identity.domain.refresh_tokens import RefreshPolicy
from aceso.identity.infrastructure.api_key_repository import SqlAlchemyApiKeyRepository
from aceso.identity.infrastructure.api_key_secrets import Sha256ApiKeySecrets
from aceso.identity.infrastructure.opaque_token_secrets import Sha256OpaqueTokenSecrets
from aceso.identity.infrastructure.password_reset_repository import (
    SqlAlchemyPasswordResetTokenRepository,
)
from aceso.identity.infrastructure.refresh_token_repository import (
    SqlAlchemyRefreshTokenRepository,
)
from aceso.identity.infrastructure.repository import SqlAlchemyUserRepository
from aceso.identity.infrastructure.tokens import JwtAccessTokenIssuer
from aceso.shared.api.deps import SessionDep, SettingsDep
from aceso.shared.domain.errors import AuthenticationError, NotFoundError
from aceso.shared.infrastructure.security import Argon2PasswordHasher, JwtService

API_KEY_HEADER = "X-API-Key"
READ_METHODS = frozenset({"GET", "HEAD"})

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login", auto_error=False)
api_key_scheme = APIKeyHeader(
    name=API_KEY_HEADER,
    auto_error=False,
    description="User-owned API key (`aceso_...`), limited to the scopes granted to it.",
)


def get_jwt_service(settings: SettingsDep) -> JwtService:
    return JwtService(settings.jwt_secret, settings.jwt_algorithm)


JwtServiceDep = Annotated[JwtService, Depends(get_jwt_service)]


def get_user_repository(session: SessionDep) -> SqlAlchemyUserRepository:
    return SqlAlchemyUserRepository(session)


UserRepositoryDep = Annotated[SqlAlchemyUserRepository, Depends(get_user_repository)]


def get_token_issuer(jwt_service: JwtServiceDep, settings: SettingsDep) -> JwtAccessTokenIssuer:
    return JwtAccessTokenIssuer(jwt_service, settings.access_token_expire_minutes)


TokenIssuerDep = Annotated[JwtAccessTokenIssuer, Depends(get_token_issuer)]


def get_password_hasher() -> Argon2PasswordHasher:
    return Argon2PasswordHasher()


PasswordHasherDep = Annotated[Argon2PasswordHasher, Depends(get_password_hasher)]


def get_api_key_repository(session: SessionDep) -> SqlAlchemyApiKeyRepository:
    return SqlAlchemyApiKeyRepository(session)


ApiKeyRepositoryDep = Annotated[SqlAlchemyApiKeyRepository, Depends(get_api_key_repository)]


def get_api_key_secrets() -> Sha256ApiKeySecrets:
    return Sha256ApiKeySecrets()


ApiKeySecretsDep = Annotated[Sha256ApiKeySecrets, Depends(get_api_key_secrets)]


def get_reset_token_repository(session: SessionDep) -> SqlAlchemyPasswordResetTokenRepository:
    return SqlAlchemyPasswordResetTokenRepository(session)


ResetTokenRepositoryDep = Annotated[
    SqlAlchemyPasswordResetTokenRepository, Depends(get_reset_token_repository)
]


def get_opaque_token_secrets() -> Sha256OpaqueTokenSecrets:
    return Sha256OpaqueTokenSecrets()


OpaqueTokenSecretsDep = Annotated[Sha256OpaqueTokenSecrets, Depends(get_opaque_token_secrets)]


def get_refresh_token_repository(session: SessionDep) -> SqlAlchemyRefreshTokenRepository:
    return SqlAlchemyRefreshTokenRepository(session)


RefreshTokenRepositoryDep = Annotated[
    SqlAlchemyRefreshTokenRepository, Depends(get_refresh_token_repository)
]


def get_refresh_policy(settings: SettingsDep) -> RefreshPolicy:
    return RefreshPolicy(
        token_lifetime=timedelta(days=settings.refresh_token_expire_days),
        session_max=timedelta(days=settings.refresh_session_max_days),
        reuse_grace=timedelta(seconds=settings.refresh_token_reuse_grace_seconds),
    )


RefreshPolicyDep = Annotated[RefreshPolicy, Depends(get_refresh_policy)]


async def _load_user(users: UserRepositoryDep, user_id: int) -> User:
    try:
        return await GetUser(users).execute(user_id)
    except NotFoundError as exc:
        raise AuthenticationError("Could not validate credentials") from exc


async def get_current_principal(
    token: Annotated[str | None, Depends(oauth2_scheme)],
    api_key: Annotated[str | None, Depends(api_key_scheme)],
    tokens: TokenIssuerDep,
    users: UserRepositoryDep,
    api_keys: ApiKeyRepositoryDep,
    api_key_secrets: ApiKeySecretsDep,
) -> Principal:
    """Authenticate with a bearer JWT (full access) or an API key (its scopes only).

    When both are sent, the bearer token wins.
    """
    if token:
        claims = tokens.verify(token)
        user = await _load_user(users, claims.subject)
        if not user.accepts_token_issued_at(claims.issued_at):
            raise AuthenticationError("Session expired after a password change")
        return Principal(user=user)
    if api_key:
        key = await AuthenticateApiKey(api_keys, api_key_secrets).execute(api_key)
        return Principal(
            user=await _load_user(users, key.user_id), api_key_id=key.id, scopes=key.scopes
        )
    raise AuthenticationError("Not authenticated")


CurrentPrincipalDep = Annotated[Principal, Depends(get_current_principal)]


def get_current_user(principal: CurrentPrincipalDep) -> User:
    return principal.user


CurrentUserDep = Annotated[User, Depends(get_current_user)]


def current_user_id(user: CurrentUserDep) -> int:
    assert user.id is not None
    return user.id


CurrentUserIdDep = Annotated[int, Depends(current_user_id)]


def session_user_id(principal: CurrentPrincipalDep) -> int:
    """Like CurrentUserIdDep, but rejects API keys (e.g. to manage API keys)."""
    principal.ensure_session()
    assert principal.user.id is not None
    return principal.user.id


SessionUserIdDep = Annotated[int, Depends(session_user_id)]


class ModuleScopeGuard:
    """Requires `<module>:read` for GET/HEAD and `<module>:write` otherwise.

    Session (JWT) principals always pass; API keys need the matching scope.
    """

    def __init__(self, module: ScopeModule) -> None:
        self.module = module

    def __call__(self, request: Request, principal: CurrentPrincipalDep) -> None:
        write = request.method.upper() not in READ_METHODS
        principal.ensure_scope(Scope.for_module(self.module, write=write))


def require_module_scope(module: ScopeModule) -> params.Depends:
    """Dependency for `APIRouter(dependencies=[...])` or a path operation's `dependencies`."""
    return Depends(ModuleScopeGuard(module))
