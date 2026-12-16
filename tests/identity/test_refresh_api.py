from datetime import timedelta

import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response

from aceso.identity.api.deps import get_refresh_policy
from aceso.identity.domain.refresh_tokens import RefreshPolicy
from aceso.shared.config import get_settings, parse_cors_origins

EMAIL = "athlete@example.com"
PASSWORD = "s3cret-password"
COOKIE = get_settings().refresh_cookie_name
THIRTY_DAYS = 30 * 24 * 60 * 60


async def register_and_login(client: AsyncClient) -> Response:
    response = await client.post("/auth/register", json={"email": EMAIL, "password": PASSWORD})
    assert response.status_code == 201, response.text
    response = await client.post("/auth/login", data={"username": EMAIL, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return response


def set_cookie_header(response: Response) -> str:
    [header] = [v for k, v in response.headers.multi_items() if k == "set-cookie"]
    return header


def cookie_attributes(header: str) -> dict[str, str]:
    """`{name: value}` for every `;`-separated part of a Set-Cookie header (lowercase keys)."""
    parts = [part.strip() for part in header.split(";")]
    return {k.lower(): v for k, _, v in (part.partition("=") for part in parts)}


async def refresh_with(client: AsyncClient, value: str) -> Response:
    """Refresh presenting exactly `value`, bypassing the client's cookie jar."""
    client.cookies.clear()
    return await client.post("/auth/refresh", headers={"Cookie": f"{COOKIE}={value}"})


def assert_cookie_cleared(response: Response) -> None:
    attributes = cookie_attributes(set_cookie_header(response))
    assert attributes[COOKIE.lower()] in ('""', "")
    assert attributes["max-age"] == "0"


async def test_login_sets_httponly_refresh_cookie(client: AsyncClient) -> None:
    response = await register_and_login(client)

    assert response.json()["token_type"] == "bearer"
    attributes = cookie_attributes(set_cookie_header(response))
    assert len(attributes[COOKIE.lower()]) >= 43
    assert "httponly" in attributes
    assert attributes["max-age"] == str(THIRTY_DAYS)
    assert attributes["path"] == "/"
    assert attributes["samesite"] == "lax"
    assert "domain" not in attributes  # host-only
    assert "secure" not in attributes  # disabled in conftest for http://test


async def test_login_cookie_uses_configured_attributes(app: FastAPI, client: AsyncClient) -> None:
    settings = get_settings().model_copy(
        update={
            "refresh_cookie_secure": True,
            "refresh_cookie_samesite": "strict",
            "refresh_cookie_path": "/api",
            "refresh_cookie_domain": "aceso.example.com",
        }
    )
    app.dependency_overrides[get_settings] = lambda: settings

    attributes = cookie_attributes(set_cookie_header(await register_and_login(client)))

    assert "secure" in attributes
    assert "httponly" in attributes
    assert attributes["samesite"] == "strict"
    assert attributes["path"] == "/api"
    assert attributes["domain"] == "aceso.example.com"


async def test_refresh_returns_working_access_token_and_rotates_cookie(
    client: AsyncClient,
) -> None:
    login = await register_and_login(client)
    old_cookie = login.cookies[COOKIE]

    response = await client.post("/auth/refresh")

    assert response.status_code == 200, response.text
    new_cookie = response.cookies[COOKIE]
    assert new_cookie != old_cookie
    assert "httponly" in cookie_attributes(set_cookie_header(response))
    token = response.json()["access_token"]
    me = await client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["email"] == EMAIL


async def test_replaying_a_rotated_cookie_after_grace_kills_the_session(
    app: FastAPI, client: AsyncClient
) -> None:
    policy = RefreshPolicy(timedelta(days=30), timedelta(days=180), reuse_grace=timedelta(0))
    app.dependency_overrides[get_refresh_policy] = lambda: policy
    old_cookie = (await register_and_login(client)).cookies[COOKIE]
    new_cookie = (await client.post("/auth/refresh")).cookies[COOKIE]

    replay = await refresh_with(client, old_cookie)

    assert replay.status_code == 401
    assert_cookie_cleared(replay)
    assert (await refresh_with(client, new_cookie)).status_code == 401


async def test_replaying_a_rotated_cookie_within_grace_is_tolerated(client: AsyncClient) -> None:
    old_cookie = (await register_and_login(client)).cookies[COOKIE]
    new_cookie = (await client.post("/auth/refresh")).cookies[COOKIE]

    replay = await refresh_with(client, old_cookie)

    assert replay.status_code == 200, replay.text
    assert (await refresh_with(client, new_cookie)).status_code == 200


async def test_logout_clears_cookie_and_revokes_the_session(client: AsyncClient) -> None:
    cookie = (await register_and_login(client)).cookies[COOKIE]

    response = await client.post("/auth/logout")

    assert response.status_code == 204
    assert_cookie_cleared(response)
    assert COOKIE not in client.cookies
    assert (await refresh_with(client, cookie)).status_code == 401


@pytest.mark.parametrize("cookie", [None, "not-a-real-token"])
async def test_logout_without_valid_cookie_still_succeeds(
    client: AsyncClient, cookie: str | None
) -> None:
    headers = {"Cookie": f"{COOKIE}={cookie}"} if cookie else None
    response = await client.post("/auth/logout", headers=headers)
    assert response.status_code == 204
    assert_cookie_cleared(response)


async def test_refresh_without_cookie_is_unauthorized(client: AsyncClient) -> None:
    response = await client.post("/auth/refresh")
    assert response.status_code == 401
    assert_cookie_cleared(response)


async def test_refresh_with_unknown_cookie_is_unauthorized(client: AsyncClient) -> None:
    response = await refresh_with(client, "not-a-real-token")
    assert response.status_code == 401
    assert_cookie_cleared(response)


async def test_password_change_revokes_refresh_tokens(client: AsyncClient) -> None:
    login = await register_and_login(client)
    token = login.json()["access_token"]
    cookie = login.cookies[COOKIE]

    response = await client.post(
        "/auth/password/change",
        json={"current_password": PASSWORD, "new_password": "brand-new-password"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 204, response.text

    assert (await refresh_with(client, cookie)).status_code == 401


async def test_cors_preflight_for_refresh_allows_credentials(client: AsyncClient) -> None:
    origins = parse_cors_origins(get_settings().cors_origins)
    origin = next((o for o in origins if o != "*"), "http://localhost:5173")
    response = await client.options(
        "/auth/refresh",
        headers={"Origin": origin, "Access-Control-Request-Method": "POST"},
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
    assert response.headers["access-control-allow-credentials"] == "true"
