"""Delivery of the refresh token as an httpOnly cookie.

CSRF: the cookie only authenticates POST /auth/refresh and POST /auth/logout; no other route
accepts it (they all need a bearer access token or an API key). A forged cross-site request
cannot read the refresh response (CORS only exposes it to allowed origins), and logout at
worst signs the victim out. On top of that, SameSite=Lax (the default) keeps browsers from
sending the cookie on cross-site POSTs at all. So no extra CSRF token is needed.
"""

from typing import Annotated

from fastapi import Cookie, Response

from aceso.identity.domain.refresh_tokens import IssuedRefreshToken
from aceso.shared.config import Settings, get_settings

# The cookie name is configurable; it is read once at import so OpenAPI documents it.
REFRESH_COOKIE_NAME = get_settings().refresh_cookie_name

RefreshCookie = Annotated[
    str | None,
    Cookie(
        alias=REFRESH_COOKIE_NAME,
        description="Refresh token set by POST /auth/login (httpOnly, sent by the browser).",
    ),
]


def set_refresh_cookie(response: Response, settings: Settings, token: IssuedRefreshToken) -> None:
    response.set_cookie(
        key=settings.refresh_cookie_name,
        value=token.plaintext,
        max_age=int(token.lifetime.total_seconds()),
        path=settings.refresh_cookie_path,
        domain=settings.refresh_cookie_domain or None,
        secure=settings.refresh_cookie_secure,
        httponly=True,
        samesite=settings.refresh_cookie_samesite,
    )


def clear_refresh_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        key=settings.refresh_cookie_name,
        path=settings.refresh_cookie_path,
        domain=settings.refresh_cookie_domain or None,
        secure=settings.refresh_cookie_secure,
        httponly=True,
        samesite=settings.refresh_cookie_samesite,
    )
