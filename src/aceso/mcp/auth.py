"""API-key authentication in front of the MCP endpoint.

MCP accepts user-owned API keys only (never JWTs): the key's scopes decide which tools
the caller sees and may call. The key is read from `X-API-Key` or, for clients that can
only set `Authorization`, from `Authorization: Bearer aceso_...`.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from aceso.identity.application.api_keys import AuthenticateApiKey
from aceso.identity.application.use_cases import GetUser
from aceso.identity.domain.api_keys import Principal
from aceso.identity.infrastructure.api_key_repository import SqlAlchemyApiKeyRepository
from aceso.identity.infrastructure.api_key_secrets import KEY_NAMESPACE, Sha256ApiKeySecrets
from aceso.identity.infrastructure.repository import SqlAlchemyUserRepository
from aceso.mcp.runtime import McpRuntime
from aceso.shared.domain.errors import AuthenticationError, NotFoundError

API_KEY_HEADER = "x-api-key"
PRINCIPAL_STATE_KEY = "mcp_principal"

_current_principal: ContextVar[Principal | None] = ContextVar("mcp_principal", default=None)


def api_key_from_headers(headers: Headers) -> str:
    """The presented API key, or AuthenticationError explaining what is wrong."""
    api_key = headers.get(API_KEY_HEADER, "").strip()
    if api_key:
        return api_key
    scheme, _, credentials = headers.get("authorization", "").partition(" ")
    credentials = credentials.strip()
    if scheme.lower() == "bearer" and credentials:
        if credentials.startswith(f"{KEY_NAMESPACE}_"):
            return credentials
        raise AuthenticationError("The MCP endpoint accepts API keys only, not session tokens")
    raise AuthenticationError("Missing API key: send X-API-Key or Authorization: Bearer aceso_...")


async def authenticate_api_key(runtime: McpRuntime, plaintext: str) -> Principal:
    """Resolve the key like the REST API does and record its usage (own transaction)."""
    async with runtime.transaction() as tx:
        key = await AuthenticateApiKey(
            SqlAlchemyApiKeyRepository(tx.session), Sha256ApiKeySecrets()
        ).execute(plaintext)
        try:
            user = await GetUser(SqlAlchemyUserRepository(tx.session)).execute(key.user_id)
        except NotFoundError as exc:
            raise AuthenticationError("Invalid API key") from exc
    return Principal(user=user, api_key_id=key.id, scopes=key.scopes)


class ApiKeyAuthMiddleware:
    """ASGI wrapper: 401 before any MCP handling unless a valid, unexpired API key is sent.

    The authenticated `Principal` is stored in the request scope state, where the MCP
    scope middleware picks it up for each JSON-RPC message.
    """

    def __init__(self, app: ASGIApp, runtime: McpRuntime) -> None:
        self._app = app
        self._runtime = runtime

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        try:
            plaintext = api_key_from_headers(Headers(scope=scope))
            principal = await authenticate_api_key(self._runtime, plaintext)
        except AuthenticationError as exc:
            response = JSONResponse(
                {"detail": exc.message},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )
            await response(scope, receive, send)
            return
        scope.setdefault("state", {})[PRINCIPAL_STATE_KEY] = principal
        await self._app(scope, receive, send)


def principal_from_scope(scope: dict[str, Any]) -> Principal | None:
    principal = scope.get("state", {}).get(PRINCIPAL_STATE_KEY)
    return principal if isinstance(principal, Principal) else None


@contextmanager
def acting_as(principal: Principal | None) -> Iterator[None]:
    token = _current_principal.set(principal)
    try:
        yield
    finally:
        _current_principal.reset(token)


def current_principal() -> Principal:
    """The API key principal of the MCP message being handled (fails closed)."""
    principal = _current_principal.get()
    if principal is None:
        raise AuthenticationError("Not authenticated")
    return principal
