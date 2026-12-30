"""Remote MCP endpoint: API-key auth, per-scope tool visibility and tool round-trips.

Requests are plain JSON-RPC over the Streamable HTTP transport (stateless, JSON responses),
exactly what an MCP client sends to POST /mcp.
"""

import asyncio
import base64
from collections.abc import AsyncIterator
from itertools import count
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aceso.gym.api.deps import get_image_downloader
from aceso.mcp.server import McpApp
from aceso.shared.api.deps import get_file_storage
from aceso.shared.config import get_settings
from aceso.shared.domain.errors import IntegrationError
from tests.conftest import register_and_login
from tests.gym.factories import exercise_payload
from tests.gym.fakes import FakeStorage
from tests.identity.test_api_keys_api import ALL_SCOPES, create_key
from tests.planner.google_mock import FakeGoogleCalendarApi
from tests.planner.test_google_api import connect_google, use_fake_google
from tests.planner.test_google_sync_db import _enable_automatic_sync

PROTOCOL_VERSION = "2025-11-25"
_ids = count(1)


@pytest.fixture
async def mcp_app(app: FastAPI) -> AsyncIterator[McpApp]:
    """Run the app lifespan (which starts the MCP session manager) like a real server.

    httpx's ASGITransport does not send lifespan events, so the lifespan runs in its own
    task: anyio requires entering and exiting its task group from the same task.
    """
    started, stop = asyncio.Event(), asyncio.Event()

    async def run() -> None:
        async with app.router.lifespan_context(app):
            started.set()
            await stop.wait()

    task = asyncio.create_task(run())
    await started.wait()
    mcp: McpApp = app.state.mcp
    yield mcp
    await mcp.runtime.wait_for_background_tasks()
    stop.set()
    await task


class McpClient:
    def __init__(self, client: AsyncClient, headers: dict[str, str]) -> None:
        self._client = client
        self._headers = {
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": PROTOCOL_VERSION,
            **headers,
        }

    async def rpc(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        body = {"jsonrpc": "2.0", "id": next(_ids), "method": method, "params": params or {}}
        response = await self._client.post("/mcp", json=body, headers=self._headers)
        assert response.status_code == 200, response.text
        payload = response.json()
        assert "result" in payload, payload
        return payload["result"]

    async def tool_names(self) -> set[str]:
        return {tool["name"] for tool in (await self.rpc("tools/list"))["tools"]}

    async def call(self, name: str, /, **arguments: Any) -> dict[str, Any]:
        return await self.rpc("tools/call", {"name": name, "arguments": arguments})

    async def ok(self, name: str, /, **arguments: Any) -> Any:
        result = await self.call(name, **arguments)
        assert not result.get("isError"), result
        structured = result["structuredContent"]
        # Non-object results (lists) are wrapped by the SDK as {"result": ...}.
        return structured["result"] if set(structured) == {"result"} else structured

    async def error(self, name: str, /, **arguments: Any) -> str:
        """The tool error message, without the SDK's "Error executing tool <name>: " prefix."""
        result = await self.call(name, **arguments)
        assert result.get("isError") is True, result
        return result["content"][0]["text"].removeprefix(f"Error executing tool {name}: ")


async def mcp_client(
    auth_client: AsyncClient, scopes: list[str], *, bearer: bool = False
) -> McpClient:
    key = (await create_key(auth_client, scopes))["key"]
    headers = {"Authorization": f"Bearer {key}"} if bearer else {"X-API-Key": key}
    # The JWT of auth_client must not leak into MCP calls: they authenticate with the key.
    return McpClient(auth_client, {"Authorization": "", **headers})


# Authentication ---------------------------------------------------------------------------


async def _post_list(client: AsyncClient, headers: dict[str, str]) -> Any:
    return await client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        headers={"Accept": "application/json, text/event-stream", **headers},
    )


async def test_missing_key_is_unauthorized(client: AsyncClient, mcp_app: McpApp) -> None:
    response = await _post_list(client, {})
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert "Missing API key" in response.json()["detail"]


async def test_invalid_key_is_unauthorized(client: AsyncClient, mcp_app: McpApp) -> None:
    for headers in (
        {"X-API-Key": "aceso_abcdefgh_not-a-real-secret"},
        {"Authorization": "Bearer aceso_abcdefgh_not-a-real-secret"},
        {"X-API-Key": "garbage"},
    ):
        response = await _post_list(client, headers)
        assert response.status_code == 401, headers


async def test_expired_key_is_unauthorized(
    auth_client: AsyncClient, mcp_app: McpApp, sessionmaker: async_sessionmaker[AsyncSession]
) -> None:
    created = await create_key(auth_client, ["gym:read"], expires_at="2999-01-01T00:00:00Z")
    async with sessionmaker() as session:
        await session.execute(
            text("UPDATE api_keys SET expires_at = now() - interval '1 minute' WHERE id = :id"),
            {"id": created["id"]},
        )
        await session.commit()
    response = await _post_list(auth_client, {"Authorization": "", "X-API-Key": created["key"]})
    assert response.status_code == 401
    assert response.json() == {"detail": "API key has expired"}


async def test_session_jwt_is_rejected(auth_client: AsyncClient, mcp_app: McpApp) -> None:
    # auth_client carries a valid JWT bearer: MCP accepts API keys only.
    response = await _post_list(auth_client, {})
    assert response.status_code == 401
    assert "API keys only" in response.json()["detail"]


async def test_bearer_api_key_works_and_records_usage(
    auth_client: AsyncClient, mcp_app: McpApp
) -> None:
    mcp = await mcp_client(auth_client, ["gym:read"], bearer=True)
    assert "list_exercises" in await mcp.tool_names()
    keys = (await auth_client.get("/auth/api-keys")).json()
    assert keys[0]["last_used_at"] is not None


async def test_initialize_handshake(auth_client: AsyncClient, mcp_app: McpApp) -> None:
    mcp = await mcp_client(auth_client, ["gym:read"])
    result = await mcp.rpc(
        "initialize",
        {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1.0"},
        },
    )
    assert result["serverInfo"]["name"] == "aceso"
    assert "tools" in result["capabilities"]


async def test_mcp_path_has_no_trailing_slash_redirect(
    auth_client: AsyncClient, mcp_app: McpApp
) -> None:
    mcp = await mcp_client(auth_client, ["gym:read"])
    # McpClient posts to exactly "/mcp"; a redirect would fail its 200 assertion.
    assert await mcp.tool_names()


# Scopes -----------------------------------------------------------------------------------


async def test_tools_list_only_shows_tools_allowed_by_the_key(
    auth_client: AsyncClient, mcp_app: McpApp
) -> None:
    planner_read = await mcp_client(auth_client, ["planner:read"])
    assert await planner_read.tool_names() == {
        "get_agenda",
        "list_events",
        "list_tasks",
        "list_resolutions",
        "list_habits",
        "get_habit_stats",
    }

    everything = await mcp_client(auth_client, ALL_SCOPES)
    names = await everything.tool_names()
    assert len(names) == len(mcp_app.server._tool_manager.list_tools())
    assert {"create_session", "get_samples", "create_plan", "delete_event"} <= names


async def test_write_tool_with_read_only_key_names_the_missing_scope(
    auth_client: AsyncClient, mcp_app: McpApp
) -> None:
    mcp = await mcp_client(auth_client, ["gym:read"])
    message = await mcp.error("create_exercise", exercise=exercise_payload("Squat"))
    assert message == "API key lacks the 'gym:write' scope required by this tool"
    assert await mcp.ok("list_exercises") == []


async def test_write_scope_does_not_imply_read(auth_client: AsyncClient, mcp_app: McpApp) -> None:
    mcp = await mcp_client(auth_client, ["running:write"])
    assert "list_plans" not in await mcp.tool_names()
    assert "running:read" in await mcp.error("list_plans")


# Tools ------------------------------------------------------------------------------------


async def test_create_exercise_then_list_round_trip(
    auth_client: AsyncClient, mcp_app: McpApp
) -> None:
    mcp = await mcp_client(auth_client, ["gym:read", "gym:write"])
    created = await mcp.ok("create_exercise", exercise=exercise_payload("Pull-up"))
    assert created["name"] == "Pull-up"

    listed = await mcp.ok("list_exercises")
    assert [e["id"] for e in listed] == [created["id"]]
    # Same data through REST: MCP is just another adapter over the same use cases.
    rest = (await auth_client.get(f"/gym/exercises/{created['id']}")).json()
    assert rest["name"] == "Pull-up"

    updated = await mcp.ok(
        "update_exercise", exercise_id=created["id"], changes={"instructions": "Dead hang"}
    )
    assert (updated["name"], updated["instructions"]) == ("Pull-up", "Dead hang")
    assert "name cannot be null" in await mcp.error(
        "update_exercise", exercise_id=created["id"], changes={"name": None}
    )


async def test_create_session_with_nested_sets(auth_client: AsyncClient, mcp_app: McpApp) -> None:
    mcp = await mcp_client(auth_client, ["gym:read", "gym:write"])
    exercise = await mcp.ok("create_exercise", exercise=exercise_payload("Squat"))
    session = await mcp.ok(
        "create_session",
        session={
            "scheduled_date": "2026-12-20",
            "exercises": [
                {
                    "exercise_id": exercise["id"],
                    "sets": [
                        {"reps": 8, "weight_kg": 60, "completed": True},
                        {"duration_s": 600, "intervals": [{"duration_s": 300, "speed": 8.5}]},
                    ],
                }
            ],
        },
    )
    sets = session["exercises"][0]["sets"]
    assert [s["set_number"] for s in sets] == [1, 2]
    assert sets[1]["intervals"][0]["speed"] == 8.5

    fetched = await mcp.ok("get_session", session_id=session["id"])
    assert fetched == session
    calendar = await mcp.ok("list_sessions", start="2026-12-01", end="2026-12-31")
    assert [s["id"] for s in calendar] == [session["id"]]

    updated = await mcp.ok("update_set", set_id=sets[0]["id"], changes={"reps": 10, "rpe": 8})
    assert (updated["reps"], updated["rpe"], updated["weight_kg"]) == (10, 8, 60)


async def test_weight_suggestion_and_history_tools(
    auth_client: AsyncClient, mcp_app: McpApp
) -> None:
    mcp = await mcp_client(auth_client, ["gym:read", "gym:write"])
    exercise = await mcp.ok("create_exercise", exercise=exercise_payload("Squat"))
    target = {"exercise_id": exercise["id"], "target_sets": 2, "target_weight_kg": 60}
    routine = await mcp.ok("create_routine", routine={"name": "Legs", "exercises": [target]})
    session = await mcp.ok("apply_routine", routine_id=routine["id"], scheduled_date="2026-12-20")
    item = session["exercises"][0]
    assert "no weight suggestion" in await mcp.error(
        "accept_weight_suggestion", session_exercise_id=item["id"]
    )
    for exercise_set, weight in zip(item["sets"], (62.5, 65), strict=True):
        changes = {"weight_kg": weight, "completed": True}
        await mcp.ok("update_set", set_id=exercise_set["id"], changes=changes)

    [suggestion] = await mcp.ok("list_weight_suggestions", session_id=session["id"])
    assert (suggestion["current_weight_kg"], suggestion["suggested_weight_kg"]) == (60, 62.5)

    read_only = await mcp_client(auth_client, ["gym:read"])
    names = await read_only.tool_names()
    assert {"list_weight_suggestions", "get_exercise_history"} <= names
    assert "accept_weight_suggestion" not in names
    accept = {"session_exercise_id": suggestion["session_exercise_id"]}
    assert "'gym:write'" in await read_only.error("accept_weight_suggestion", **accept)

    updated = await mcp.ok("accept_weight_suggestion", **accept)
    assert (updated["target"], updated["target_weight_kg"]) == ("routine", 62.5)
    [saved] = (await mcp.ok("get_routine", routine_id=routine["id"]))["exercises"]
    assert saved["target_weight_kg"] == 62.5
    assert await mcp.ok("list_weight_suggestions", session_id=session["id"]) == []

    history = await mcp.ok("get_exercise_history", exercise_id=exercise["id"], start="2026-12-01")
    assert [[s["weight_kg"] for s in entry["sets"]] for entry in history] == [[62.5, 65]]
    assert await mcp.ok("get_exercise_history", exercise_id=exercise["id"], end="2026-12-01") == []
    assert await mcp.error("get_exercise_history", exercise_id=999) == "Exercise not found"


async def test_weight_suggestion_without_routine(auth_client: AsyncClient, mcp_app: McpApp) -> None:
    mcp = await mcp_client(auth_client, ["gym:read", "gym:write"])
    exercise = await mcp.ok("create_exercise", exercise=exercise_payload("Squat"))
    changes = {"working_weight_kg": 60}
    updated = await mcp.ok("update_exercise", exercise_id=exercise["id"], changes=changes)
    assert updated["working_weight_kg"] == 60
    sets = [{"reps": 5, "weight_kg": 65, "completed": True}] * 2
    session = await mcp.ok(
        "create_session",
        session={
            "scheduled_date": "2026-12-29",
            "exercises": [{"exercise_id": exercise["id"], "sets": sets}],
        },
    )
    [suggestion] = await mcp.ok("list_weight_suggestions", session_id=session["id"])
    assert (suggestion["target"], suggestion["current_weight_kg"]) == ("exercise", 60)
    accepted = await mcp.ok(
        "accept_weight_suggestion", session_exercise_id=suggestion["session_exercise_id"]
    )
    assert (accepted["target"], accepted["target_weight_kg"]) == ("exercise", 65)
    exercise = await mcp.ok("get_exercise", exercise_id=exercise["id"])
    assert exercise["working_weight_kg"] == 65


async def test_resolution_tools(auth_client: AsyncClient, mcp_app: McpApp) -> None:
    mcp = await mcp_client(auth_client, ["planner:read", "planner:write"])
    wanted = {"year": 2027, "title": "Read", "target_value": 12, "unit": "books"}
    created = await mcp.ok("create_resolution", resolution=wanted)
    await mcp.ok("create_resolution", resolution={"year": 2026, "title": "Sleep more"})
    assert [r["id"] for r in await mcp.ok("list_resolutions", year=2027)] == [created["id"]]
    assert [r["year"] for r in await mcp.ok("list_resolutions")] == [2027, 2026]

    done = await mcp.ok(
        "update_resolution", resolution_id=created["id"], changes={"current_value": 12}
    )
    assert done["status"] == "achieved" and done["achieved_at"]
    missing = await mcp.error("update_resolution", resolution_id=999, changes={"title": "x"})
    assert missing == "Resolution not found"
    assert "title cannot be null" in await mcp.error(
        "update_resolution", resolution_id=created["id"], changes={"title": None}
    )
    read_only = await mcp_client(auth_client, ["planner:read"])
    assert "'planner:write'" in await read_only.error("create_resolution", resolution=wanted)


async def test_accept_weight_suggestion_requires_asking_the_user(
    auth_client: AsyncClient, mcp_app: McpApp
) -> None:
    mcp = await mcp_client(auth_client, ["gym:write"])
    tools = {tool["name"]: tool for tool in (await mcp.rpc("tools/list"))["tools"]}
    description = tools["accept_weight_suggestion"]["description"]
    assert "ask the user for confirmation before calling" in description


async def test_add_week_sessions_tool(auth_client: AsyncClient, mcp_app: McpApp) -> None:
    mcp = await mcp_client(auth_client, ["gym:read", "gym:write"])
    exercise = await mcp.ok("create_exercise", exercise=exercise_payload("Squat"))
    target = {"exercise_id": exercise["id"], "target_sets": 2, "target_weight_kg": 60}
    routine = await mcp.ok(
        "create_routine", routine={"name": "Legs", "weekdays": [4, 0], "exercises": [target]}
    )
    assert routine["weekdays"] == [0, 4]
    assert [r["weekdays"] for r in await mcp.ok("list_routines")] == [[0, 4]]
    assert (await mcp.ok("get_routine", routine_id=routine["id"]))["weekdays"] == [0, 4]

    week = {"week_start": "2026-12-24", "source": "routines", "not_before": "2026-12-22"}
    result = await mcp.ok("add_week_sessions", **week)
    assert (result["week_start"], result["skipped_existing"]) == ("2026-12-21", 0)
    assert [s["scheduled_date"] for s in result["created"]] == ["2026-12-25"]
    again = await mcp.ok("add_week_sessions", **week)
    assert (again["created"], again["skipped_existing"]) == ([], 1)

    copied = await mcp.ok("add_week_sessions", week_start="2026-12-28", source="previous_week")
    assert [s["scheduled_date"] for s in copied["created"]] == ["2027-01-01"]
    assert (await mcp.call("add_week_sessions", week_start="2026-12-28"))["isError"] is True

    read_only = await mcp_client(auth_client, ["gym:read"])
    assert "add_week_sessions" not in await read_only.tool_names()
    assert "'gym:write'" in await read_only.error("add_week_sessions", **week)


async def test_add_week_sessions_tells_the_assistant_to_ask_for_the_source(
    auth_client: AsyncClient, mcp_app: McpApp
) -> None:
    mcp = await mcp_client(auth_client, ["gym:write"])
    tools = {tool["name"]: tool for tool in (await mcp.rpc("tools/list"))["tools"]}
    description = tools["add_week_sessions"]["description"]
    assert "ASK them before calling" in description
    assert "not_before as the user's current date" in description


PNG = b"\x89PNG\r\n\x1a\n-pixels"
JPEG = b"\xff\xd8\xff\xe0-pixels"
WEBP = b"RIFF\x10\x00\x00\x00WEBPVP8 "


def _b64(content: bytes) -> str:
    return base64.b64encode(content).decode()


class FakeImageDownloader:
    def __init__(self, content: bytes = JPEG) -> None:
        self.content = content
        self.calls: list[tuple[str, int]] = []

    async def download(self, url: str, max_bytes: int) -> bytes:
        self.calls.append((url, max_bytes))
        return self.content


@pytest.fixture
def downloader(app: FastAPI) -> FakeImageDownloader:
    fake = FakeImageDownloader()
    app.dependency_overrides[get_image_downloader] = lambda: fake
    return fake


async def _exercise_id(client: AsyncClient) -> int:
    response = await client.post("/gym/exercises", json=exercise_payload("Squat"))
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def test_set_exercise_photo_from_base64_and_replace_it(
    app: FastAPI, auth_client: AsyncClient, mcp_app: McpApp
) -> None:
    storage = FakeStorage()
    app.dependency_overrides[get_file_storage] = lambda: storage
    exercise_id = await _exercise_id(auth_client)
    url = f"/gym/exercises/{exercise_id}/photo"
    mcp = await mcp_client(auth_client, ["gym:write"])

    for value, content, media_type in (
        (_b64(PNG), PNG, "image/png"),
        # The declared type is ignored: the bytes decide.
        (f"data:image/png;base64,{_b64(WEBP)}", WEBP, "image/webp"),
    ):
        updated = await mcp.ok("set_exercise_photo", exercise_id=exercise_id, image_base64=value)
        assert updated["image_url"] == url
        response = await auth_client.get(url)
        assert (response.content, response.headers["content-type"]) == (content, media_type)
        assert list(storage.files.values()) == [content]  # the previous file is gone


async def test_set_exercise_photo_from_url(
    auth_client: AsyncClient, mcp_app: McpApp, downloader: FakeImageDownloader
) -> None:
    exercise_id = await _exercise_id(auth_client)
    mcp = await mcp_client(auth_client, ["gym:write"])
    image_url = "https://cdn.example.com/squat"
    await mcp.ok("set_exercise_photo", exercise_id=exercise_id, image_url=image_url)
    assert downloader.calls == [(image_url, get_settings().max_upload_bytes)]
    response = await auth_client.get(f"/gym/exercises/{exercise_id}/photo")
    assert (response.content, response.headers["content-type"]) == (JPEG, "image/jpeg")


async def test_set_exercise_photo_rejects_invalid_input(
    auth_client: AsyncClient, mcp_app: McpApp, downloader: FakeImageDownloader
) -> None:
    exercise_id = await _exercise_id(auth_client)
    mcp = await mcp_client(auth_client, ["gym:write"])

    async def error(**arguments: str) -> str:
        return await mcp.error("set_exercise_photo", exercise_id=exercise_id, **arguments)

    exactly_one = "Provide exactly one of image_url or image_base64"
    assert await error() == exactly_one
    assert await error(image_url="https://a.example", image_base64=_b64(PNG)) == exactly_one
    assert downloader.calls == []

    assert await error(image_base64="not base64!") == "Photo is not valid base64"
    assert "JPEG, PNG or WEBP" in await error(image_base64=_b64(b"<svg/>"))
    downloader.content = b"<html></html>"
    assert "JPEG, PNG or WEBP" in await error(image_url="https://a.example/x.png")
    assert (await auth_client.get(f"/gym/exercises/{exercise_id}/photo")).status_code == 404


async def test_set_exercise_photo_base64_size_limit(
    auth_client: AsyncClient, mcp_app: McpApp
) -> None:
    """A photo of exactly the limit fits in the request body; one more byte is refused."""
    exercise_id = await _exercise_id(auth_client)
    mcp = await mcp_client(auth_client, ["gym:write"])
    largest = PNG.ljust(get_settings().max_upload_bytes, b"\0")
    await mcp.ok("set_exercise_photo", exercise_id=exercise_id, image_base64=_b64(largest))
    message = await mcp.error(
        "set_exercise_photo", exercise_id=exercise_id, image_base64=_b64(largest + b"\0")
    )
    assert message == "Photo is too large"


async def test_set_exercise_photo_of_another_user_downloads_nothing(
    auth_client: AsyncClient, mcp_app: McpApp, downloader: FakeImageDownloader
) -> None:
    exercise_id = await _exercise_id(auth_client)
    other = await register_and_login(auth_client, "other@example.com")
    key = (
        await auth_client.post(
            "/auth/api-keys", json={"name": "Other", "scopes": ["gym:write"]}, headers=other
        )
    ).json()["key"]
    mcp = McpClient(auth_client, {"Authorization": "", "X-API-Key": key})
    for foreign_or_missing in (exercise_id, 999):
        message = await mcp.error(
            "set_exercise_photo", exercise_id=foreign_or_missing, image_url="https://a.example"
        )
        assert message == "Exercise not found"
    assert downloader.calls == []


async def test_set_exercise_photo_needs_the_write_scope(
    auth_client: AsyncClient, mcp_app: McpApp, downloader: FakeImageDownloader
) -> None:
    exercise_id = await _exercise_id(auth_client)
    mcp = await mcp_client(auth_client, ["gym:read"])
    assert "set_exercise_photo" not in await mcp.tool_names()
    message = await mcp.error(
        "set_exercise_photo", exercise_id=exercise_id, image_url="https://a.example"
    )
    assert "'gym:write'" in message
    assert downloader.calls == []


async def test_set_exercise_photo_download_failure_keeps_the_photo(
    app: FastAPI, auth_client: AsyncClient, mcp_app: McpApp
) -> None:
    exercise_id = await _exercise_id(auth_client)
    mcp = await mcp_client(auth_client, ["gym:write"])
    await mcp.ok("set_exercise_photo", exercise_id=exercise_id, image_base64=_b64(PNG))

    class FailingDownloader:
        async def download(self, url: str, max_bytes: int) -> bytes:
            raise IntegrationError("Could not download the image")

    app.dependency_overrides[get_image_downloader] = FailingDownloader
    message = await mcp.error(
        "set_exercise_photo", exercise_id=exercise_id, image_url="https://a.example"
    )
    assert message == "Could not download the image"
    response = await auth_client.get(f"/gym/exercises/{exercise_id}/photo")
    assert response.content == PNG


async def test_catalog_tools_search_add_and_link(auth_client: AsyncClient, mcp_app: McpApp) -> None:
    mcp = await mcp_client(auth_client, ["gym:read", "gym:write"])
    found = await mcp.ok(
        "search_exercise_catalog", query="curl barra", equipment="barbell", limit=2
    )
    assert found["total"] > len(found["items"]) == 2
    assert found["items"][0]["linked_exercise"] is None

    own = await mcp.ok("create_exercise", exercise=exercise_payload("Curl con barra"))
    assert "already exists" in await mcp.error("add_catalog_exercise", catalog_id="wger-91")
    linked = await mcp.ok("link_exercise_to_catalog", exercise_id=own["id"], catalog_id="wger-91")
    assert linked["catalog_images"]["animation_url"].endswith(
        "/wger-91/images/1.2.0/animation.webp"
    )
    assert (linked["name"], linked["muscle_group"]) == (own["name"], own["muscle_group"])
    message = await mcp.error("add_catalog_exercise", catalog_id="wger-91", name="Otro")
    assert "already added as 'Curl con barra'" in message
    assert await mcp.ok("list_exercises") == [linked]

    unlinked = await mcp.ok("link_exercise_to_catalog", exercise_id=own["id"], catalog_id=None)
    assert unlinked == own
    added = await mcp.ok("add_catalog_exercise", catalog_id="wger-91", name="Curl de catálogo")
    assert (added["name"], added["catalog_id"]) == ("Curl de catálogo", "wger-91")

    assert "Unknown catalog_id" in await mcp.error(
        "link_exercise_to_catalog", exercise_id=own["id"], catalog_id="nope"
    )
    assert "Exercise not found" in await mcp.error(
        "link_exercise_to_catalog", exercise_id=9999, catalog_id="wger-91"
    )
    assert "not found" in await mcp.error("add_catalog_exercise", catalog_id="nope")


async def test_catalog_tools_scopes_and_guidance(auth_client: AsyncClient, mcp_app: McpApp) -> None:
    writes = {"add_catalog_exercise", "link_exercise_to_catalog"}
    read_only = await mcp_client(auth_client, ["gym:read"])
    names = await read_only.tool_names()
    assert "search_exercise_catalog" in names and not names & writes
    assert "'gym:write'" in await read_only.error("add_catalog_exercise", catalog_id="wger-91")

    mcp = await mcp_client(auth_client, ["gym:read", "gym:write"])
    tools = {tool["name"]: tool["description"] for tool in (await mcp.rpc("tools/list"))["tools"]}
    for name in ("search_exercise_catalog", "add_catalog_exercise", "create_exercise"):
        assert "list_exercises" in tools[name], name


async def test_invalid_enum_is_a_tool_error(auth_client: AsyncClient, mcp_app: McpApp) -> None:
    mcp = await mcp_client(auth_client, ["gym:write", "gym:read"])
    message = await mcp.error(
        "create_exercise", exercise=exercise_payload("Squat", muscle_group="wings")
    )
    assert "muscle_group" in message
    assert await mcp.ok("list_exercises") == []


async def test_domain_error_is_a_tool_error_without_internals(
    auth_client: AsyncClient, mcp_app: McpApp
) -> None:
    mcp = await mcp_client(auth_client, ["running:read"])
    message = await mcp.error("list_activities", start="2026-12-10", end="2026-12-01")
    assert message == "'to' must be on or after 'from'"


async def test_keys_cannot_reach_other_users_data(
    auth_client: AsyncClient, mcp_app: McpApp
) -> None:
    other = await register_and_login(auth_client, "other@example.com")
    response = await auth_client.post(
        "/gym/routines", json={"name": "Other's routine"}, headers=other
    )
    assert response.status_code == 201
    foreign_id = response.json()["id"]

    mcp = await mcp_client(auth_client, ["gym:read", "gym:write"])
    assert await mcp.error("get_routine", routine_id=foreign_id) == "Routine not found"
    assert await mcp.ok("list_routines") == []
    assert "not found" in await mcp.error(
        "apply_routine", routine_id=foreign_id, scheduled_date="2026-12-20"
    )


async def test_failed_tool_rolls_back(auth_client: AsyncClient, mcp_app: McpApp) -> None:
    mcp = await mcp_client(auth_client, ["gym:read", "gym:write"])
    # The session row is created before the unknown exercise is rejected: nothing persists.
    await mcp.error(
        "create_session",
        session={"scheduled_date": "2026-12-20", "exercises": [{"exercise_id": 999}]},
    )
    assert await mcp.ok("list_sessions", start="2026-12-01", end="2026-12-31") == []


async def test_get_agenda_returns_created_task_and_event(
    auth_client: AsyncClient, mcp_app: McpApp
) -> None:
    mcp = await mcp_client(auth_client, ["planner:read", "planner:write"])
    event = await mcp.ok(
        "create_event",
        event={
            "title": "Physio",
            "start_at": "2026-12-14T09:00:00-05:00",
            "end_at": "2026-12-14T10:00:00-05:00",
        },
    )
    task = await mcp.ok("create_task", task={"title": "Buy shoes", "due_date": "2026-12-15"})

    agenda = await mcp.ok("get_agenda", start="2026-12-14", end="2026-12-15")
    assert [day["date"] for day in agenda] == ["2026-12-14", "2026-12-15"]
    assert [e["id"] for e in agenda[0]["events"]] == [event["id"]]
    assert [t["id"] for t in agenda[1]["tasks"]] == [task["id"]]

    done = await mcp.ok("complete_task", task_id=task["id"])
    assert done["status"] == "done"
    assert (await mcp.ok("delete_event", event_id=event["id"]))["deleted"] is True
    assert await mcp.ok("list_events", start="2026-12-14", end="2026-12-14") == []


async def test_habit_log_and_stats(auth_client: AsyncClient, mcp_app: McpApp) -> None:
    response = await auth_client.post(
        "/planner/habits", json={"name": "Stretch", "start_date": "2026-12-01"}
    )
    habit_id = response.json()["id"]
    mcp = await mcp_client(auth_client, ["planner:read", "planner:write"])

    log = await mcp.ok("log_habit", habit_id=habit_id, day="2026-12-02", note="10 min")
    assert (log["day"], log["count"], log["note"]) == ("2026-12-02", 1, "10 min")
    stats = await mcp.ok("get_habit_stats", habit_id=habit_id, start="2026-12-01", end="2026-12-03")
    assert stats["completed"] == 1
    assert (await mcp.ok("unlog_habit", habit_id=habit_id, day="2026-12-02"))["deleted"]


async def test_planner_writes_schedule_a_google_sync_only_when_linked(
    auth_client: AsyncClient, app: FastAPI, mcp_app: McpApp
) -> None:
    api = FakeGoogleCalendarApi()
    use_fake_google(app, api)
    _enable_automatic_sync(app)
    mcp = await mcp_client(auth_client, ["planner:write"])
    event = {"start_at": "2026-12-14T09:00:00Z", "end_at": "2026-12-14T10:00:00Z"}

    # Not linked: nothing is scheduled, Google is never called.
    await mcp.ok("create_event", event={**event, "title": "Physio"})
    await mcp_app.runtime.wait_for_background_tasks()
    assert api.requests == []

    # Linked: the sync runs after the tool's transaction commits.
    await connect_google(auth_client)
    await mcp.ok("create_event", event={**event, "title": "Dentist"})
    await mcp_app.runtime.wait_for_background_tasks()
    assert sorted(e["summary"] for e in api.live().values()) == ["Dentist", "Physio"]


async def test_planner_writes_do_not_sync_when_automatic_sync_is_disabled(
    auth_client: AsyncClient, app: FastAPI, mcp_app: McpApp
) -> None:
    api = FakeGoogleCalendarApi()
    use_fake_google(app, api)
    await connect_google(auth_client)
    calls = len(api.requests)
    mcp = await mcp_client(auth_client, ["planner:write"])
    await mcp.ok("create_task", task={"title": "Write report"})
    await mcp_app.runtime.wait_for_background_tasks()
    assert len(api.requests) == calls


async def test_stateless_2026_protocol_requests_are_scoped_too(
    auth_client: AsyncClient, mcp_app: McpApp
) -> None:
    """2026-07-28 clients send no initialize; each request carries its version and routing."""
    key = (await create_key(auth_client, ["health:read"]))["key"]
    version = "2026-07-28"
    meta = {
        "io.modelcontextprotocol/protocolVersion": version,
        "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "1.0"},
        "io.modelcontextprotocol/clientCapabilities": {},
    }

    async def post(method: str, params: dict[str, Any], **headers: str) -> dict[str, Any]:
        response = await auth_client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": {**params, "_meta": meta}},
            headers={
                "Authorization": "",
                "X-API-Key": key,
                "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": version,
                "Mcp-Method": method,
                **headers,
            },
        )
        assert response.status_code == 200, response.text
        return response.json()["result"]

    listed = await post("tools/list", {})
    assert {tool["name"] for tool in listed["tools"]} == {
        "get_daily_summaries",
        "get_samples",
        "get_sleep",
    }
    called = await post(
        "tools/call",
        {"name": "get_sleep", "arguments": {"start": "2026-12-01", "end": "2026-12-07"}},
        **{"Mcp-Name": "get_sleep"},
    )
    assert called["structuredContent"] == {"result": []}
