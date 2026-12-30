"""Catalog endpoints over the packaged catalog, and the exercises added from or linked to it."""

from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from aceso.gym.api.deps import get_exercise_catalog
from aceso.gym.infrastructure.catalog.memory import InMemoryExerciseCatalog
from aceso.shared.api.deps import get_file_storage
from tests.conftest import register_and_login
from tests.gym.catalog_factories import webp
from tests.gym.factories import exercise_payload
from tests.gym.fakes import FakeStorage

CURL = "wger-91"  # Curl con barra
IMAGES = f"/gym/catalog/{CURL}/images/1.2.0"


async def add(client: AsyncClient, catalog_id: str = CURL, **options: Any) -> dict[str, Any]:
    response = await client.post(f"/gym/catalog/{catalog_id}/add", **options)
    assert response.status_code == 201, response.text
    return response.json()


async def create(client: AsyncClient, name: str, **overrides: Any) -> dict[str, Any]:
    response = await client.post("/gym/exercises", json=exercise_payload(name, **overrides))
    assert response.status_code == 201, response.text
    return response.json()


async def test_search_filters_and_pages(auth_client: AsyncClient) -> None:
    everything = (await auth_client.get("/gym/catalog")).json()
    assert (everything["total"], len(everything["items"])) == (507, 24)

    params = {"q": "MANCUERNA biceps", "muscle_group": "biceps", "exercise_type": "isolation"}
    first = (await auth_client.get("/gym/catalog", params={**params, "limit": 3})).json()
    rest = (
        await auth_client.get("/gym/catalog", params={**params, "limit": 100, "offset": 3})
    ).json()
    assert first["total"] == rest["total"] == 3 + len(rest["items"])
    found = first["items"] + rest["items"]
    assert len({item["id"] for item in found}) == len(found)
    assert {item["muscle_group"] for item in found} == {"biceps"}

    item = (await auth_client.get("/gym/catalog", params={"q": "curl con barra"})).json()["items"][
        0
    ]
    assert item == {
        "id": CURL,
        "name": "Curl con barra",
        "name_en": "Biceps Curls With Barbell",
        "muscle_group": "biceps",
        "secondary_muscles": ["forearms"],
        "equipment": "barbell",
        "exercise_type": "isolation",
        "images": {
            "thumb_url": f"{IMAGES}/thumb.webp",
            "card_url": f"{IMAGES}/card.webp",
            "animation_url": f"{IMAGES}/animation.webp",
            "still_url": None,
        },
        "linked_exercise": None,
    }


@pytest.mark.parametrize(
    "params",
    [{"muscle_group": "wings"}, {"limit": 0}, {"limit": 101}, {"offset": -1}, {"q": "x" * 101}],
)
async def test_search_validates_parameters(auth_client: AsyncClient, params: dict) -> None:
    assert (await auth_client.get("/gym/catalog", params=params)).status_code == 422


async def test_detail_has_instructions_and_credits(auth_client: AsyncClient) -> None:
    entry = (await auth_client.get(f"/gym/catalog/{CURL}")).json()
    assert entry["instructions"].startswith("1. Colócate de pie")
    assert (entry["machine_name"], entry["machine_instructions"]) == (False, True)
    name, instructions = entry["credits"]
    assert name["covers"] == ["name"] and name["work"]["license"] == "CC-BY-SA-3.0"
    assert instructions["based_on"]["url"] == "https://wger.de/en/exercise/91/view/"
    assert (await auth_client.get("/gym/catalog/nope")).status_code == 404


async def test_add_creates_an_editable_exercise(auth_client: AsyncClient) -> None:
    exercise = await add(auth_client)
    assert exercise["name"] == "Curl con barra"
    assert (exercise["catalog_id"], exercise["image_url"]) == (CURL, None)
    assert exercise["catalog_images"]["card_url"] == f"{IMAGES}/card.webp"
    assert exercise["instructions"].startswith("1. ")

    response = await auth_client.patch(
        f"/gym/exercises/{exercise['id']}", json={"name": "Mi curl", "equipment": "other"}
    )
    edited = response.json()
    assert (edited["name"], edited["equipment"]) == ("Mi curl", "other")
    assert edited["catalog_id"] == CURL
    assert (await auth_client.get("/gym/exercises")).json() == [edited]

    entry = (await auth_client.get(f"/gym/catalog/{CURL}")).json()
    assert entry["linked_exercise"] == {"id": exercise["id"], "name": "Mi curl"}
    assert entry["name"] == "Curl con barra"  # the catalog itself never changes
    [item] = (
        await auth_client.get("/gym/catalog", params={"q": "curl con barra", "limit": 1})
    ).json()["items"]
    assert item["linked_exercise"]["id"] == exercise["id"]


async def test_add_conflicts(auth_client: AsyncClient) -> None:
    await create(auth_client, "curl con BARRA")
    url = f"/gym/catalog/{CURL}/add"
    response = await auth_client.post(url)
    assert response.status_code == 409
    assert response.json()["detail"] == "Exercise name already exists"

    exercise = await add(auth_client, json={"name": "Curl de catálogo"})
    assert exercise["name"] == "Curl de catálogo"

    response = await auth_client.post(url, json={"name": "Otro nombre"})
    assert response.status_code == 409
    assert "already added as 'Curl de catálogo'" in response.json()["detail"]
    assert (await auth_client.post(url, json={"name": ""})).status_code == 422
    assert (await auth_client.post("/gym/catalog/nope/add")).status_code == 404
    assert len((await auth_client.get("/gym/exercises")).json()) == 2


async def test_linking_changes_only_the_link(auth_client: AsyncClient) -> None:
    before = await create(auth_client, "Curl viejo", instructions="A mi manera")
    assert (before["catalog_id"], before["catalog_images"]) == (None, None)
    session = {
        "scheduled_date": "2026-12-20",
        "exercises": [
            {
                "exercise_id": before["id"],
                "sets": [{"reps": 8, "weight_kg": 30, "completed": True}],
            }
        ],
    }
    assert (await auth_client.post("/gym/sessions", json=session)).status_code == 201
    url = f"/gym/exercises/{before['id']}"
    history = (await auth_client.get(f"{url}/history")).json()

    linked = (await auth_client.patch(url, json={"catalog_id": CURL})).json()
    assert linked["catalog_images"]["thumb_url"] == f"{IMAGES}/thumb.webp"
    changed = {"catalog_id": CURL, "catalog_images": linked["catalog_images"]}
    assert linked == before | changed
    assert (await auth_client.get(f"{url}/history")).json() == history != []
    assert (await auth_client.post(f"/gym/catalog/{CURL}/add")).status_code == 409

    response = await auth_client.patch(url, json={"catalog_id": "nope"})
    assert response.status_code == 422
    assert "nope" in response.json()["detail"]
    assert (await auth_client.get(url)).json() == linked

    unlinked = (await auth_client.patch(url, json={"catalog_id": None})).json()
    assert unlinked == before
    entry = (await auth_client.get(f"/gym/catalog/{CURL}")).json()
    assert entry["linked_exercise"] is None


async def test_exercises_survive_an_id_that_left_the_catalog(
    app: FastAPI, auth_client: AsyncClient
) -> None:
    exercise = await add(auth_client)
    app.dependency_overrides[get_exercise_catalog] = lambda: InMemoryExerciseCatalog([])
    url = f"/gym/exercises/{exercise['id']}"

    fetched = (await auth_client.get(url)).json()
    assert (fetched["catalog_id"], fetched["catalog_images"]) == (CURL, None)
    # Editing anything else, even sending the same stale id back, still works.
    changes = {"name": "Curl", "catalog_id": CURL}
    assert (await auth_client.patch(url, json=changes)).json()["name"] == "Curl"
    assert (await auth_client.patch(url, json={"catalog_id": None})).json()["catalog_id"] is None


async def test_catalog_links_are_isolated_between_users(auth_client: AsyncClient) -> None:
    exercise = await add(auth_client)
    other = await register_and_login(auth_client, "other@example.com")
    entry = (await auth_client.get(f"/gym/catalog/{CURL}", headers=other)).json()
    assert entry["linked_exercise"] is None
    response = await auth_client.patch(
        f"/gym/exercises/{exercise['id']}", json={"catalog_id": None}, headers=other
    )
    assert response.status_code == 404
    assert (await add(auth_client, headers=other))["id"] != exercise["id"]


async def test_catalog_requires_auth(client: AsyncClient) -> None:
    assert (await client.get("/gym/catalog")).status_code == 401
    assert (await client.get(f"/gym/catalog/{CURL}")).status_code == 401
    assert (await client.post(f"/gym/catalog/{CURL}/add")).status_code == 401


# Images -----------------------------------------------------------------------------------


@pytest.fixture
def storage(app: FastAPI) -> FakeStorage:
    storage = FakeStorage()
    app.dependency_overrides[get_file_storage] = lambda: storage
    return storage


async def test_images_are_public_and_immutable(client: AsyncClient, storage: FakeStorage) -> None:
    storage.files[f"catalog/1.2.0/{CURL}/thumb.webp"] = webp(b"thumb")
    response = await client.get(f"{IMAGES}/thumb.webp")
    assert response.status_code == 200
    assert response.content == webp(b"thumb")
    assert response.headers["content-type"] == "image/webp"
    assert response.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert response.headers["x-content-type-options"] == "nosniff"


async def test_missing_images_are_404_and_not_cached(
    client: AsyncClient, storage: FakeStorage
) -> None:
    storage.files[f"catalog/1.2.0/{CURL}/still.webp"] = webp(b"stray")
    storage.files["catalog/1.2.0/unknown/thumb.webp"] = webp(b"stray")
    storage.files[f"catalog/9.9.9/{CURL}/thumb.webp"] = webp(b"stray")
    for path in (
        f"{IMAGES}/thumb.webp",  # not imported yet
        f"{IMAGES}/still.webp",  # this entry has no still
        "/gym/catalog/unknown/images/1.2.0/thumb.webp",
        f"/gym/catalog/{CURL}/images/9.9.9/thumb.webp",  # another release
    ):
        response = await client.get(path)
        assert response.status_code == 404, path
        assert response.headers["cache-control"] == "no-store", path


@pytest.mark.parametrize(
    "path",
    [
        f"{IMAGES}/original.webp",
        f"{IMAGES}/..%2f..%2f..%2fexercises%2f1%2f1-secret.webp",
        "/gym/catalog/..%2f..%2fexercises/images/1.2.0/thumb.webp",
        "/gym/catalog/%2e%2e/images/1.2.0/thumb.webp",
        f"/gym/catalog/{CURL}/images/..%2f1.2.0/thumb.webp",
        f"/gym/catalog/{CURL}/images/%2e%2e/thumb.webp",
    ],
)
async def test_images_never_reach_other_storage_keys(
    client: AsyncClient, app: FastAPI, path: str
) -> None:
    class ForbiddenStorage(FakeStorage):
        async def read(self, key: str) -> bytes | None:
            raise AssertionError(f"storage was read with {key!r}")

    app.dependency_overrides[get_file_storage] = ForbiddenStorage
    assert (await client.get(path)).status_code in (404, 422)
