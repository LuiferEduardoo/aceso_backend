"""POST /gym/sessions/week and routine weekdays through the REST API."""

import asyncio
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from aceso.gym.infrastructure.session_repository import SqlAlchemyWorkoutSessionRepository
from tests.conftest import register_and_login
from tests.gym.factories import exercise_payload


async def _exercise(client: AsyncClient, name: str = "Squat") -> int:
    response = await client.post("/gym/exercises", json=exercise_payload(name))
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _routine(client: AsyncClient, exercise_id: int, weekdays: list[int]) -> dict[str, Any]:
    target = {"exercise_id": exercise_id, "target_sets": 2, "target_weight_kg": 60}
    response = await client.post(
        "/gym/routines", json={"name": "Legs", "weekdays": weekdays, "exercises": [target]}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _add_week(client: AsyncClient, source: str, **body: Any) -> dict[str, Any]:
    payload = {"week_start": "2026-10-14", "source": source, **body}
    response = await client.post("/gym/sessions/week", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


async def _calendar(client: AsyncClient) -> list[dict[str, Any]]:
    params = {"from": "2026-09-01", "to": "2027-02-01"}
    return (await client.get("/gym/sessions", params=params)).json()


async def test_routine_weekdays_crud(auth_client: AsyncClient) -> None:
    routine = await _routine(auth_client, await _exercise(auth_client), [4, 0, 4])
    assert routine["weekdays"] == [0, 4]
    url = f"/gym/routines/{routine['id']}"

    assert (await auth_client.patch(url, json={"name": "Leg day"})).json()["weekdays"] == [0, 4]
    assert (await auth_client.patch(url, json={"weekdays": [6]})).json()["weekdays"] == [6]
    assert (await auth_client.get(url)).json()["weekdays"] == [6]
    for invalid in (None, [7], [-1], ["monday"]):
        response = await auth_client.patch(url, json={"weekdays": invalid})
        assert response.status_code == 422, invalid
    assert (await auth_client.patch(url, json={"weekdays": []})).json()["weekdays"] == []

    response = await auth_client.post("/gym/routines", json={"name": "R", "weekdays": [7]})
    assert response.status_code == 422
    response = await auth_client.post("/gym/routines", json={"name": "No days"})
    assert response.json()["weekdays"] == []


@pytest.mark.parametrize("weekdays", ["{7}", "{1,1}", "{NULL}"])
async def test_database_rejects_invalid_weekdays(
    auth_client: AsyncClient, sessionmaker: async_sessionmaker[AsyncSession], weekdays: str
) -> None:
    await _routine(auth_client, await _exercise(auth_client), [0])
    async with sessionmaker() as session:
        with pytest.raises(IntegrityError):
            await session.execute(text(f"UPDATE routines SET weekdays = '{weekdays}'"))


async def test_week_from_routines(auth_client: AsyncClient) -> None:
    routine = await _routine(auth_client, await _exercise(auth_client), [0, 2, 6])

    result = await _add_week(auth_client, "routines", not_before="2026-10-13")
    assert (result["week_start"], result["skipped_existing"]) == ("2026-10-12", 0)
    assert [(s["scheduled_date"], s["routine_id"]) for s in result["created"]] == [
        ("2026-10-14", routine["id"]),
        ("2026-10-18", routine["id"]),
    ]
    sets = result["created"][0]["exercises"][0]["sets"]
    assert [(s["weight_kg"], s["completed"]) for s in sets] == [(60, False), (60, False)]
    assert await _calendar(auth_client) == result["created"]

    again = await _add_week(auth_client, "routines", not_before="2026-10-13")
    assert (again["created"], again["skipped_existing"]) == ([], 2)


async def test_week_across_a_year_boundary(auth_client: AsyncClient) -> None:
    await _routine(auth_client, await _exercise(auth_client), [3, 4])
    result = await _add_week(auth_client, "routines", week_start="2027-01-03")
    assert result["week_start"] == "2026-12-28"
    assert [s["scheduled_date"] for s in result["created"]] == ["2026-12-31", "2027-01-01"]


async def test_copy_previous_week(auth_client: AsyncClient) -> None:
    squat, treadmill = await _exercise(auth_client), await _exercise(auth_client, "Treadmill")
    routine = await _routine(auth_client, squat, [])
    await auth_client.post(
        f"/gym/routines/{routine['id']}/apply", json={"scheduled_date": "2026-10-05"}
    )
    interval = {"duration_s": 300, "speed": 8.5, "incline_pct": 2}
    free = {
        "scheduled_date": "2026-10-11",
        "status": "completed",
        "started_at": "2026-10-11T10:00:00Z",
        "finished_at": "2026-10-11T11:00:00Z",
        "notes": "great",
        "exercises": [
            {
                "exercise_id": treadmill,
                "notes": "easy",
                "sets": [{"completed": True, "rpe": 7, "notes": "n", "intervals": [interval]}],
            }
        ],
    }
    source = (await auth_client.post("/gym/sessions", json=free)).json()
    new_target = {"exercise_id": squat, "target_sets": 1, "target_weight_kg": 70}
    await auth_client.patch(f"/gym/routines/{routine['id']}", json={"exercises": [new_target]})

    result = await _add_week(auth_client, "previous_week")
    from_routine, copy = result["created"]
    assert (from_routine["scheduled_date"], copy["scheduled_date"]) == ("2026-10-12", "2026-10-18")
    assert from_routine["routine_id"] == routine["id"]
    assert [s["weight_kg"] for s in from_routine["exercises"][0]["sets"]] == [70]

    assert (copy["status"], copy["routine_id"], copy["notes"]) == ("planned", None, None)
    assert (copy["started_at"], copy["finished_at"]) == (None, None)
    [item] = copy["exercises"]
    assert (item["exercise_id"], item["notes"]) == (treadmill, "easy")
    [copied] = item["sets"]
    assert (copied["completed"], copied["rpe"], copied["notes"]) == (False, None, None)
    assert copied["duration_s"] == 300
    source_set = source["exercises"][0]["sets"][0]
    assert copied["id"] != source_set["id"]
    assert copied["intervals"] == source_set["intervals"]

    again = await _add_week(auth_client, "previous_week")
    assert (again["created"], again["skipped_existing"]) == ([], 2)
    # The source session is untouched.
    assert (await auth_client.get(f"/gym/sessions/{source['id']}")).json() == source


async def test_copy_sessions_of_a_deleted_routine(auth_client: AsyncClient) -> None:
    routine = await _routine(auth_client, await _exercise(auth_client), [])
    await auth_client.post(
        f"/gym/routines/{routine['id']}/apply", json={"scheduled_date": "2026-10-05"}
    )
    await auth_client.delete(f"/gym/routines/{routine['id']}")

    [copy] = (await _add_week(auth_client, "previous_week"))["created"]
    assert copy["routine_id"] is None
    assert [s["weight_kg"] for s in copy["exercises"][0]["sets"]] == [60, 60]


async def test_empty_results_and_invalid_payloads(auth_client: AsyncClient) -> None:
    empty = {"week_start": "2026-10-12", "created": [], "skipped_existing": 0}
    assert await _add_week(auth_client, "routines") == empty
    assert await _add_week(auth_client, "previous_week") == empty

    for body in (
        {"source": "routines"},
        {"week_start": "2026-10-12"},
        {"week_start": "2026-10-12", "source": "last_month"},
        {"week_start": "nope", "source": "routines"},
        {"week_start": "0001-01-01", "source": "routines"},
        {"week_start": "9999-12-31", "source": "routines"},
    ):
        response = await auth_client.post("/gym/sessions/week", json=body)
        assert response.status_code == 422, body


async def test_other_users_data_is_never_used(auth_client: AsyncClient) -> None:
    exercise = await _exercise(auth_client)
    await _routine(auth_client, exercise, [0])
    await auth_client.post(
        "/gym/sessions",
        json={"scheduled_date": "2026-10-05", "exercises": [{"exercise_id": exercise}]},
    )
    other = await register_and_login(auth_client, "other@example.com")
    for source in ("routines", "previous_week"):
        response = await auth_client.post(
            "/gym/sessions/week", json={"week_start": "2026-10-12", "source": source}, headers=other
        )
        assert response.json()["created"] == []
    assert len(await _calendar(auth_client)) == 1


async def test_requires_authentication(client: AsyncClient) -> None:
    body = {"week_start": "2026-10-12", "source": "routines"}
    assert (await client.post("/gym/sessions/week", json=body)).status_code == 401


async def test_concurrent_calls_do_not_duplicate(auth_client: AsyncClient) -> None:
    await _routine(auth_client, await _exercise(auth_client), [0, 2, 4])
    results = await asyncio.gather(*(_add_week(auth_client, "routines") for _ in range(5)))
    assert sorted(len(r["created"]) for r in results) == [0, 0, 0, 0, 3]
    assert len(await _calendar(auth_client)) == 3


async def test_lock_is_per_user_and_ends_with_the_transaction(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> None:
    async with sessionmaker() as holder, sessionmaker() as waiter, sessionmaker() as other:
        await SqlAlchemyWorkoutSessionRepository(holder).lock_calendar(1)
        await asyncio.wait_for(SqlAlchemyWorkoutSessionRepository(other).lock_calendar(2), 5)
        blocked = asyncio.create_task(SqlAlchemyWorkoutSessionRepository(waiter).lock_calendar(1))
        done, _ = await asyncio.wait({blocked}, timeout=0.3)
        assert not done
        await holder.rollback()
        await asyncio.wait_for(blocked, 5)


async def test_reads_do_not_grow_with_the_number_of_sessions(
    auth_client: AsyncClient, engine: AsyncEngine
) -> None:
    await _routine(auth_client, await _exercise(auth_client), [0])
    selects: list[str] = []

    def record(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        if statement.startswith("SELECT"):
            selects.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        await _add_week(auth_client, "routines")
        single = len(selects)
        selects.clear()
        for _ in range(4):
            await _routine(auth_client, 1, [1, 2, 3, 4, 5, 6])
        selects.clear()
        result = await _add_week(auth_client, "routines", week_start="2026-11-02")
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)
    assert len(result["created"]) == 25
    assert len(selects) == single
