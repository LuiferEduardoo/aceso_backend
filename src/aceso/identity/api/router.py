from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from fastapi.responses import JSONResponse
from fastapi.security import OAuth2PasswordRequestForm

from aceso.identity.api.deps import (
    CurrentPrincipalDep,
    CurrentUserDep,
    OpaqueTokenSecretsDep,
    PasswordHasherDep,
    RefreshPolicyDep,
    RefreshTokenRepositoryDep,
    TokenIssuerDep,
    UserRepositoryDep,
)
from aceso.identity.api.refresh_cookie import (
    REFRESH_COOKIE_NAME,
    RefreshCookie,
    clear_refresh_cookie,
    set_refresh_cookie,
)
from aceso.identity.api.schemas import Token, UserCreate, UserRead
from aceso.identity.application.refresh_tokens import (
    Logout,
    RefreshSession,
    StartRefreshSession,
)
from aceso.identity.application.use_cases import LoginUser, RegisterUser
from aceso.identity.domain.api_keys import Scope
from aceso.shared.api.deps import SettingsDep
from aceso.shared.domain.errors import AuthenticationError

router = APIRouter(prefix="/auth", tags=["auth"])

_COOKIE_DOC = (
    f"Reads the `{REFRESH_COOKIE_NAME}` httpOnly cookie set by `POST /auth/login`; browsers "
    "must send the request with credentials (`credentials: 'include'`)."
)


@router.post("/register", status_code=status.HTTP_201_CREATED)
async def register(
    payload: UserCreate, users: UserRepositoryDep, hasher: PasswordHasherDep
) -> UserRead:
    user = await RegisterUser(users, hasher).execute(payload.email, payload.password)
    return UserRead.model_validate(user)


@router.post("/login")
async def login(
    form: Annotated[OAuth2PasswordRequestForm, Depends()],
    response: Response,
    users: UserRepositoryDep,
    hasher: PasswordHasherDep,
    tokens: TokenIssuerDep,
    refresh_tokens: RefreshTokenRepositoryDep,
    secrets: OpaqueTokenSecretsDep,
    policy: RefreshPolicyDep,
    settings: SettingsDep,
) -> Token:
    """Return an access token and set the refresh token cookie (a new session)."""
    sessions = StartRefreshSession(refresh_tokens, secrets, policy)
    issued = await LoginUser(users, hasher, tokens, sessions).execute(form.username, form.password)
    set_refresh_cookie(response, settings, issued.refresh_token)
    return Token(access_token=issued.access_token)


@router.post(
    "/refresh",
    response_model=Token,
    description=(
        "Exchange the refresh cookie for a new access token and rotate the cookie. "
        + _COOKIE_DOC
        + " A missing, unknown, expired or revoked cookie returns 401 and clears it; "
        "replaying an already rotated cookie revokes the whole session."
    ),
    responses={status.HTTP_401_UNAUTHORIZED: {"description": "Invalid refresh token"}},
)
async def refresh(
    response: Response,
    refresh_tokens: RefreshTokenRepositoryDep,
    secrets: OpaqueTokenSecretsDep,
    tokens: TokenIssuerDep,
    policy: RefreshPolicyDep,
    settings: SettingsDep,
    refresh_token: RefreshCookie = None,
) -> Token | JSONResponse:
    try:
        issued = await RefreshSession(refresh_tokens, secrets, tokens, policy).execute(
            refresh_token
        )
    except AuthenticationError as exc:
        # Returned instead of raised: an exception would roll back the request transaction,
        # losing the family revocation done when a stolen token is replayed.
        failure = JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={"detail": exc.message},
            headers={"WWW-Authenticate": "Bearer"},
        )
        clear_refresh_cookie(failure, settings)
        return failure
    set_refresh_cookie(response, settings, issued.refresh_token)
    return Token(access_token=issued.access_token)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    description=(
        "End the session of the refresh cookie (revokes every token rotated from the same "
        "login) and clear the cookie. Always 204, even without a valid cookie; no access "
        "token needed. Access tokens already issued stay valid until they expire. " + _COOKIE_DOC
    ),
)
async def logout(
    response: Response,
    refresh_tokens: RefreshTokenRepositoryDep,
    secrets: OpaqueTokenSecretsDep,
    settings: SettingsDep,
    refresh_token: RefreshCookie = None,
) -> None:
    await Logout(refresh_tokens, secrets).execute(refresh_token)
    clear_refresh_cookie(response, settings)


@router.get("/me")
async def read_me(user: CurrentUserDep) -> UserRead:
    return UserRead.model_validate(user)


@router.get("/scopes", summary="Scopes that can be granted to an API key")
async def list_scopes(_: CurrentPrincipalDep) -> list[Scope]:
    return list(Scope)
