import re
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aceso.shared.api.deps import get_email_sender
from aceso.shared.config import get_settings
from aceso.shared.domain.email import EmailMessage
from tests.conftest import register_and_login

EMAIL = "athlete@example.com"
PASSWORD = "s3cret-password"  # the one used by register_and_login
NEW_PASSWORD = "brand-new-password"
TOKEN_IN_LINK = re.compile(r"http://frontend\.test/reset-password\?token=([\w-]+)")


class Outbox:
    def __init__(self) -> None:
        self.messages: list[EmailMessage] = []
        self.fail = False

    async def send(self, message: EmailMessage) -> None:
        if self.fail:
            raise RuntimeError("provider down")
        self.messages.append(message)


@pytest.fixture
def outbox(app: FastAPI) -> Outbox:
    box = Outbox()
    app.dependency_overrides[get_email_sender] = lambda: box
    return box


async def login(client: AsyncClient, password: str) -> int:
    response = await client.post("/auth/login", data={"username": EMAIL, "password": password})
    return response.status_code


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def token_issued_in_the_past(user_id: int) -> str:
    """An access token issued before the password change (JWT `iat` has second precision)."""
    settings = get_settings()
    issued_at = datetime.now(UTC) - timedelta(seconds=30)
    payload = {
        "sub": str(user_id),
        "purpose": "access",
        "iat": issued_at,
        "exp": issued_at + timedelta(minutes=60),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


async def request_reset_token(client: AsyncClient, outbox: Outbox) -> str:
    response = await client.post("/auth/password/forgot", json={"email": EMAIL})
    assert response.status_code == 202, response.text
    match = TOKEN_IN_LINK.search(outbox.messages[-1].text)
    assert match is not None
    return match.group(1)


async def test_change_password_replaces_the_old_one(auth_client: AsyncClient) -> None:
    response = await auth_client.post(
        "/auth/password/change",
        json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
    )
    assert response.status_code == 204, response.text
    assert await login(auth_client, PASSWORD) == 401
    assert await login(auth_client, NEW_PASSWORD) == 200


async def test_change_password_revokes_earlier_tokens(auth_client: AsyncClient) -> None:
    user_id = (await auth_client.get("/auth/me")).json()["id"]
    old_token = token_issued_in_the_past(user_id)
    assert (await auth_client.get("/auth/me", headers=bearer(old_token))).status_code == 200

    response = await auth_client.post(
        "/auth/password/change",
        json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
    )
    assert response.status_code == 204

    assert (await auth_client.get("/auth/me", headers=bearer(old_token))).status_code == 401
    # Logging in again right away (same second as the change) yields a working token.
    response = await auth_client.post(
        "/auth/login", data={"username": EMAIL, "password": NEW_PASSWORD}
    )
    new_token = response.json()["access_token"]
    assert (await auth_client.get("/auth/me", headers=bearer(new_token))).status_code == 200


@pytest.mark.parametrize(
    ("body", "detail"),
    [
        (
            {"current_password": "wrong-password", "new_password": NEW_PASSWORD},
            "Current password is incorrect",
        ),
        (
            {"current_password": PASSWORD, "new_password": PASSWORD},
            "New password must differ from the current password",
        ),
    ],
)
async def test_change_password_rejects_invalid_requests(
    auth_client: AsyncClient, body: dict[str, str], detail: str
) -> None:
    response = await auth_client.post("/auth/password/change", json=body)
    assert response.status_code == 422
    assert response.json() == {"detail": detail}
    assert await login(auth_client, PASSWORD) == 200


async def test_change_password_validates_body(auth_client: AsyncClient) -> None:
    for body in (
        {"current_password": PASSWORD, "new_password": "short"},
        {"current_password": PASSWORD, "new_password": "x" * 129},
        {"current_password": "", "new_password": NEW_PASSWORD},
        {"new_password": NEW_PASSWORD},
    ):
        response = await auth_client.post("/auth/password/change", json=body)
        assert response.status_code == 422, body


async def test_change_password_requires_a_session(auth_client: AsyncClient) -> None:
    response = await auth_client.post(
        "/auth/api-keys", json={"name": "Key", "scopes": ["gym:read"]}
    )
    key = response.json()["key"]
    auth_client.headers.pop("Authorization")
    body = {"current_password": PASSWORD, "new_password": NEW_PASSWORD}

    response = await auth_client.post(
        "/auth/password/change", json=body, headers={"X-API-Key": key}
    )
    assert response.status_code == 403
    assert (await auth_client.post("/auth/password/change", json=body)).status_code == 401


async def test_forgot_password_does_not_reveal_whether_the_email_exists(
    client: AsyncClient, outbox: Outbox
) -> None:
    await register_and_login(client, EMAIL)

    known = await client.post("/auth/password/forgot", json={"email": EMAIL.upper()})
    unknown = await client.post("/auth/password/forgot", json={"email": "nobody@example.com"})

    assert known.status_code == unknown.status_code == 202
    assert known.json() == unknown.json()
    assert [message.to for message in outbox.messages] == [EMAIL]
    assert outbox.messages[0].subject == "Reset your Aceso password"


async def test_forgot_password_hides_email_delivery_failures(
    client: AsyncClient, outbox: Outbox
) -> None:
    await register_and_login(client, EMAIL)
    outbox.fail = True
    response = await client.post("/auth/password/forgot", json={"email": EMAIL})
    assert response.status_code == 202


async def test_forgot_password_validates_email(client: AsyncClient, outbox: Outbox) -> None:
    response = await client.post("/auth/password/forgot", json={"email": "not-an-email"})
    assert response.status_code == 422


async def test_reset_password_with_emailed_token(client: AsyncClient, outbox: Outbox) -> None:
    old_session = await register_and_login(client, EMAIL)
    user_id = (await client.get("/auth/me", headers=old_session)).json()["id"]
    token = await request_reset_token(client, outbox)

    response = await client.post(
        "/auth/password/reset", json={"token": token, "new_password": NEW_PASSWORD}
    )
    assert response.status_code == 204, response.text
    assert await login(client, PASSWORD) == 401
    assert await login(client, NEW_PASSWORD) == 200
    old_token = token_issued_in_the_past(user_id)
    assert (await client.get("/auth/me", headers=bearer(old_token))).status_code == 401

    reused = await client.post(
        "/auth/password/reset", json={"token": token, "new_password": "yet-another-password"}
    )
    assert reused.status_code == 422
    assert reused.json() == {"detail": "Invalid or expired reset token"}
    assert await login(client, NEW_PASSWORD) == 200


async def test_new_reset_request_invalidates_previous_link(
    client: AsyncClient, outbox: Outbox
) -> None:
    await register_and_login(client, EMAIL)
    first = await request_reset_token(client, outbox)
    second = await request_reset_token(client, outbox)

    response = await client.post(
        "/auth/password/reset", json={"token": first, "new_password": NEW_PASSWORD}
    )
    assert response.status_code == 422
    response = await client.post(
        "/auth/password/reset", json={"token": second, "new_password": NEW_PASSWORD}
    )
    assert response.status_code == 204


async def test_reset_password_rejects_expired_token(
    client: AsyncClient,
    outbox: Outbox,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    await register_and_login(client, EMAIL)
    token = await request_reset_token(client, outbox)
    async with sessionmaker() as session, session.begin():
        await session.execute(
            text("UPDATE password_reset_tokens SET expires_at = now() - interval '1 minute'")
        )

    response = await client.post(
        "/auth/password/reset", json={"token": token, "new_password": NEW_PASSWORD}
    )
    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid or expired reset token"}
    assert await login(client, PASSWORD) == 200


async def test_reset_password_rejects_unknown_token_and_validates_body(
    client: AsyncClient,
) -> None:
    response = await client.post(
        "/auth/password/reset", json={"token": "made-up", "new_password": NEW_PASSWORD}
    )
    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid or expired reset token"}
    for body in (
        {"token": "made-up", "new_password": "short"},
        {"token": "", "new_password": NEW_PASSWORD},
        {"new_password": NEW_PASSWORD},
    ):
        response = await client.post("/auth/password/reset", json=body)
        assert response.status_code == 422, body
