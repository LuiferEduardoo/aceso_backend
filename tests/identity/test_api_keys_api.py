from typing import Any

from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.conftest import register_and_login
from tests.gym.factories import exercise_payload

ALL_SCOPES = [
    "gym:read",
    "gym:write",
    "health:read",
    "health:write",
    "running:read",
    "running:write",
    "planner:read",
    "planner:write",
]


async def create_key(client: AsyncClient, scopes: list[str], **extra: Any) -> dict[str, Any]:
    response = await client.post("/auth/api-keys", json={"name": "Key", "scopes": scopes, **extra})
    assert response.status_code == 201, response.text
    return response.json()


def key_header(created: dict[str, Any]) -> dict[str, str]:
    return {"X-API-Key": created["key"]}


async def test_create_returns_plaintext_once_and_lists_without_it(auth_client: AsyncClient) -> None:
    created = await create_key(auth_client, ["gym:read", "gym:read", "health:write"])
    assert created["key"].startswith(f"aceso_{created['prefix']}_")
    assert created["scopes"] == ["gym:read", "health:write"]
    assert created["last_used_at"] is None
    second = await create_key(auth_client, ["planner:read"])

    response = await auth_client.get("/auth/api-keys")
    assert response.status_code == 200
    listed = response.json()
    assert [k["id"] for k in listed] == [second["id"], created["id"]]
    assert all("key" not in k and "key_hash" not in k for k in listed)


async def test_create_validates_body(auth_client: AsyncClient) -> None:
    for body in (
        {"name": "Key", "scopes": ["gym:admin"]},
        {"name": "Key", "scopes": []},
        {"name": " ", "scopes": ["gym:read"]},
        {"name": "Key", "scopes": ["gym:read"], "expires_at": "2000-01-01T00:00:00Z"},
    ):
        response = await auth_client.post("/auth/api-keys", json=body)
        assert response.status_code == 422, body


async def test_read_scope_allows_get_but_not_post(auth_client: AsyncClient) -> None:
    created = await create_key(auth_client, ["gym:read"])
    auth_client.headers.pop("Authorization")

    response = await auth_client.get("/gym/exercises", headers=key_header(created))
    assert response.status_code == 200
    response = await auth_client.post(
        "/gym/exercises", json=exercise_payload("Squat"), headers=key_header(created)
    )
    assert response.status_code == 403


async def test_write_scope_does_not_imply_read(auth_client: AsyncClient) -> None:
    created = await create_key(auth_client, ["gym:write"])
    auth_client.headers.pop("Authorization")

    response = await auth_client.post(
        "/gym/exercises", json=exercise_payload("Squat"), headers=key_header(created)
    )
    assert response.status_code == 201
    response = await auth_client.get("/gym/exercises", headers=key_header(created))
    assert response.status_code == 403


async def test_key_without_module_scope_is_forbidden(auth_client: AsyncClient) -> None:
    created = await create_key(auth_client, ["gym:read", "gym:write"])
    auth_client.headers.pop("Authorization")

    response = await auth_client.get("/planner/tasks", headers=key_header(created))
    assert response.status_code == 403
    response = await auth_client.get("/running/strava/authorize", headers=key_header(created))
    assert response.status_code == 403


async def test_usage_is_recorded(auth_client: AsyncClient) -> None:
    created = await create_key(auth_client, ["planner:read"])
    response = await auth_client.get(
        "/planner/tasks", headers={"Authorization": "", **key_header(created)}
    )
    assert response.status_code == 200

    listed = (await auth_client.get("/auth/api-keys")).json()
    assert listed[0]["last_used_at"] is not None


async def test_revoked_key_is_unauthorized(auth_client: AsyncClient) -> None:
    created = await create_key(auth_client, ["gym:read"])
    response = await auth_client.delete(f"/auth/api-keys/{created['id']}")
    assert response.status_code == 204

    auth_client.headers.pop("Authorization")
    response = await auth_client.get("/gym/exercises", headers=key_header(created))
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


async def test_expired_key_is_unauthorized(
    auth_client: AsyncClient, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    created = await create_key(auth_client, ["gym:read"], expires_at="2999-01-01T00:00:00Z")
    async with sessionmaker() as session:
        await session.execute(
            text("UPDATE api_keys SET expires_at = now() - interval '1 minute' WHERE id = :id"),
            {"id": created["id"]},
        )
        await session.commit()

    auth_client.headers.pop("Authorization")
    response = await auth_client.get("/gym/exercises", headers=key_header(created))
    assert response.status_code == 401


async def test_invalid_key_is_unauthorized(client: AsyncClient) -> None:
    for key in ("garbage", "aceso_abcdefgh_not-a-real-secret"):
        response = await client.get("/gym/exercises", headers={"X-API-Key": key})
        assert response.status_code == 401
    assert (await client.get("/gym/exercises")).status_code == 401


async def test_api_key_cannot_manage_api_keys(auth_client: AsyncClient) -> None:
    created = await create_key(auth_client, ALL_SCOPES)
    auth_client.headers.pop("Authorization")
    headers = key_header(created)

    assert (await auth_client.get("/auth/api-keys", headers=headers)).status_code == 403
    response = await auth_client.post(
        "/auth/api-keys", json={"name": "Escalate", "scopes": ["gym:read"]}, headers=headers
    )
    assert response.status_code == 403
    response = await auth_client.patch(
        f"/auth/api-keys/{created['id']}", json={"name": "x"}, headers=headers
    )
    assert response.status_code == 403
    response = await auth_client.delete(f"/auth/api-keys/{created['id']}", headers=headers)
    assert response.status_code == 403


async def test_me_and_scopes_work_with_an_api_key(auth_client: AsyncClient) -> None:
    created = await create_key(auth_client, ["health:read"])
    auth_client.headers.pop("Authorization")

    response = await auth_client.get("/auth/me", headers=key_header(created))
    assert response.status_code == 200
    assert response.json()["email"] == "athlete@example.com"
    response = await auth_client.get("/auth/scopes", headers=key_header(created))
    assert response.status_code == 200
    assert response.json() == ALL_SCOPES


async def test_bearer_token_wins_over_api_key(auth_client: AsyncClient) -> None:
    created = await create_key(auth_client, ["health:read"])
    response = await auth_client.post(
        "/gym/exercises", json=exercise_payload("Squat"), headers=key_header(created)
    )
    assert response.status_code == 201


async def test_jwt_keeps_full_access(auth_client: AsyncClient) -> None:
    assert (await auth_client.get("/gym/exercises")).status_code == 200
    response = await auth_client.post("/gym/exercises", json=exercise_payload("Squat"))
    assert response.status_code == 201
    assert (await auth_client.get("/planner/tasks")).status_code == 200


async def test_patch_reassigns_scopes(auth_client: AsyncClient) -> None:
    created = await create_key(auth_client, ["gym:read"])
    response = await auth_client.patch(
        f"/auth/api-keys/{created['id']}",
        json={"name": "Planner bot", "scopes": ["planner:write", "planner:read"]},
    )
    assert response.status_code == 200
    assert response.json()["name"] == "Planner bot"
    assert response.json()["scopes"] == ["planner:read", "planner:write"]
    assert "key" not in response.json()

    response = await auth_client.patch(f"/auth/api-keys/{created['id']}", json={"scopes": []})
    assert response.status_code == 422

    auth_client.headers.pop("Authorization")
    assert (await auth_client.get("/gym/exercises", headers=key_header(created))).status_code == 403
    assert (await auth_client.get("/planner/tasks", headers=key_header(created))).status_code == 200


async def test_other_user_cannot_see_patch_or_delete_my_key(auth_client: AsyncClient) -> None:
    created = await create_key(auth_client, ["gym:read"])
    other = await register_and_login(auth_client, "other@example.com")

    assert (await auth_client.get("/auth/api-keys", headers=other)).json() == []
    url = f"/auth/api-keys/{created['id']}"
    assert (await auth_client.patch(url, json={"name": "x"}, headers=other)).status_code == 404
    assert (await auth_client.delete(url, headers=other)).status_code == 404
    assert (await auth_client.delete("/auth/api-keys/999999")).status_code == 404

    listed = (await auth_client.get("/auth/api-keys")).json()
    assert [(k["id"], k["name"]) for k in listed] == [(created["id"], "Key")]
