from typing import Any

import pytest
from httpx import AsyncClient

from tests.conftest import register_and_login

URL = "/planner/resolutions"


async def _create(client: AsyncClient, year: int, title: str, **fields: Any) -> dict[str, Any]:
    response = await client.post(URL, json={"year": year, "title": title, **fields})
    assert response.status_code == 201, response.text
    return response.json()


async def test_resolution_flow(auth_client: AsyncClient) -> None:
    read = await _create(auth_client, 2027, "Read", notes="Fiction", target_value=12, unit="books")
    assert read["status"] == "active" and read["achieved_at"] is None
    assert (read["current_value"], read["target_value"], read["unit"]) == (0, 12, "books")
    old = await _create(auth_client, 2026, "Sleep more")
    run = await _create(auth_client, 2027, "Run a marathon")

    listed = (await auth_client.get(URL)).json()
    assert [r["id"] for r in listed] == [read["id"], run["id"], old["id"]]
    assert (await auth_client.get(URL, params={"year": 2026})).json() == [old]
    assert (await auth_client.get(URL, params={"year": 2030})).json() == []

    url = f"{URL}/{read['id']}"
    achieved = (await auth_client.patch(url, json={"current_value": 12})).json()
    assert achieved["status"] == "achieved" and achieved["achieved_at"]
    assert (await auth_client.get(url)).json() == achieved
    reopened = (await auth_client.patch(url, json={"status": "active"})).json()
    assert (reopened["achieved_at"], reopened["current_value"]) == (None, 12)

    assert (await auth_client.delete(url)).status_code == 204
    assert (await auth_client.get(url)).status_code == 404


@pytest.mark.parametrize(
    "fields",
    [
        {"year": 1999},
        {"year": 2101},
        {"title": ""},
        {"title": "x" * 201},
        {"target_value": 0},
        {"unit": "books"},
        {"target_value": 1, "unit": ""},
        {"target_value": 1, "unit": "x" * 31},
    ],
)
async def test_create_rejects_invalid_fields(
    auth_client: AsyncClient, fields: dict[str, Any]
) -> None:
    response = await auth_client.post(URL, json={"year": 2027, "title": "Read"} | fields)
    assert response.status_code == 422


async def test_update_rejects_invalid_fields(auth_client: AsyncClient) -> None:
    created = await _create(auth_client, 2027, "Read", target_value=12, unit="books")
    url = f"{URL}/{created['id']}"
    for changes in (
        {"year": None},
        {"title": None},
        {"status": None},
        {"current_value": None},
        {"current_value": -1},
        {"status": "done"},
        {"target_value": None},
    ):
        assert (await auth_client.patch(url, json=changes)).status_code == 422, changes
    assert (await auth_client.get(url)).json() == created
    assert (await auth_client.get(URL, params={"year": 1})).status_code == 422


async def test_resolutions_are_isolated_between_users(auth_client: AsyncClient) -> None:
    created = await _create(auth_client, 2027, "Read")
    url = f"{URL}/{created['id']}"
    other = await register_and_login(auth_client, "other@example.com")
    assert (await auth_client.get(URL, headers=other)).json() == []
    assert (await auth_client.get(url, headers=other)).status_code == 404
    assert (await auth_client.patch(url, json={"title": "x"}, headers=other)).status_code == 404
    assert (await auth_client.delete(url, headers=other)).status_code == 404
    assert (await auth_client.get(url)).json() == created
