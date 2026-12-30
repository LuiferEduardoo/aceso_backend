"""Weight suggestions and exercise history through the REST API."""

from typing import Any

from httpx import AsyncClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.conftest import register_and_login
from tests.gym.factories import exercise_payload


async def _exercise(client: AsyncClient, name: str) -> int:
    return (await client.post("/gym/exercises", json=exercise_payload(name))).json()["id"]


async def _log(client: AsyncClient, day: str, *items: tuple[int, list[dict[str, Any]]]) -> Any:
    response = await client.post(
        "/gym/sessions",
        json={
            "scheduled_date": day,
            "exercises": [{"exercise_id": e, "sets": sets} for e, sets in items],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _lift(weight: float, *, completed: bool = True) -> dict[str, Any]:
    return {"reps": 5, "weight_kg": weight, "completed": completed}


async def _applied_routine(client: AsyncClient) -> tuple[dict[str, Any], dict[str, Any]]:
    squat, bench = await _exercise(client, "Squat"), await _exercise(client, "Bench")
    routine = (
        await client.post(
            "/gym/routines",
            json={
                "name": "Full body",
                "exercises": [
                    {
                        "exercise_id": squat,
                        "target_sets": 3,
                        "target_reps": 5,
                        "target_weight_kg": 60,
                        "notes": "Deep",
                    },
                    {"exercise_id": bench, "target_sets": 3, "target_reps": 8},
                ],
            },
        )
    ).json()
    response = await client.post(
        f"/gym/routines/{routine['id']}/apply", json={"scheduled_date": "2026-10-09"}
    )
    assert response.status_code == 201, response.text
    return routine, response.json()


async def test_weight_suggestion_flow(auth_client: AsyncClient) -> None:
    routine, session = await _applied_routine(auth_client)
    squat = session["exercises"][0]
    url = f"/gym/sessions/{session['id']}/weight-suggestions"
    accept_url = f"/gym/session-exercises/{squat['id']}/weight-suggestion/accept"

    first, second, _ = squat["sets"]
    await auth_client.patch(f"/gym/sets/{first['id']}", json={"weight_kg": 65, "completed": True})
    assert (await auth_client.get(url)).json() == []
    assert (await auth_client.post(accept_url)).status_code == 422

    await auth_client.patch(
        f"/gym/sets/{second['id']}", json={"weight_kg": 62.5, "completed": True}
    )
    response = await auth_client.get(url)
    assert response.status_code == 200, response.text
    assert response.json() == [
        {
            "session_exercise_id": squat["id"],
            "exercise_id": squat["exercise_id"],
            "target": "routine",
            "current_weight_kg": 60,
            "suggested_weight_kg": 62.5,
        }
    ]
    routine_url = f"/gym/routines/{routine['id']}"
    assert (await auth_client.get(routine_url)).json() == routine

    response = await auth_client.post(accept_url)
    assert response.status_code == 200, response.text
    expected = {**routine["exercises"][0], "target_weight_kg": 62.5}
    assert response.json() == {
        "session_exercise_id": squat["id"],
        "exercise_id": squat["exercise_id"],
        "target": "routine",
        "target_weight_kg": 62.5,
    }
    # Same rows, only the weight changed.
    assert (await auth_client.get(routine_url)).json()["exercises"] == [
        expected,
        routine["exercises"][1],
    ]
    assert (await auth_client.get(url)).json() == []
    assert (await auth_client.post(accept_url)).status_code == 422


async def _suggestions(client: AsyncClient, session: dict[str, Any]) -> list[dict[str, Any]]:
    response = await client.get(f"/gym/sessions/{session['id']}/weight-suggestions")
    assert response.status_code == 200, response.text
    return response.json()


async def test_sessions_without_routine_use_the_exercise_weight(auth_client: AsyncClient) -> None:
    """Regression: 3 sets at 10 kg last week and 3 at 12.5 kg now gave no suggestion."""
    raise_, bench = await _exercise(auth_client, "Calf raise"), await _exercise(auth_client, "B")
    await _log(auth_client, "2026-12-15", (raise_, [_lift(9)] * 3), (bench, [_lift(40)] * 2))
    await _log(
        auth_client,
        "2026-12-22",
        (raise_, [_lift(8), _lift(10), _lift(10), _lift(10)]),
        (bench, [_lift(80), _lift(80, completed=False)]),
    )
    session = await _log(
        auth_client, "2026-12-29", (raise_, [_lift(12.5)] * 3), (bench, [_lift(45)] * 2)
    )
    pending = [_lift(w, completed=False) for w in (5, 10, 10)]
    same_day = await _log(auth_client, "2026-12-29", (raise_, pending))
    later = await _log(auth_client, "2027-01-05", (raise_, [*pending, _lift(10)]), (bench, pending))

    items = session["exercises"]
    calf, press = await _suggestions(auth_client, session)
    assert calf == {
        "session_exercise_id": items[0]["id"],
        "exercise_id": raise_,
        "target": "exercise",
        "current_weight_kg": 10,
        "suggested_weight_kg": 12.5,
    }
    # The latest session with two completed sets, not the one with a single heavier set.
    assert (press["current_weight_kg"], press["suggested_weight_kg"]) == (40, 45)

    accept_url = f"/gym/session-exercises/{items[0]['id']}/weight-suggestion/accept"
    response = await auth_client.post(accept_url)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "session_exercise_id": items[0]["id"],
        "exercise_id": raise_,
        "target": "exercise",
        "target_weight_kg": 12.5,
    }
    exercise = (await auth_client.get(f"/gym/exercises/{raise_}")).json()
    assert exercise["working_weight_kg"] == 12.5
    assert await _suggestions(auth_client, session) == [press]
    assert (await auth_client.post(accept_url)).status_code == 422

    async def weights(target: dict[str, Any], index: int = 0) -> list[float]:
        found = (await auth_client.get(f"/gym/sessions/{target['id']}")).json()
        return [s["weight_kg"] for s in found["exercises"][index]["sets"]]

    assert await weights(same_day) == [5, 12.5, 12.5]
    assert await weights(later) == [5, 12.5, 12.5, 10]
    assert await weights(later, 1) == [5, 10, 10]


async def test_exercise_weight_is_isolated_between_users(auth_client: AsyncClient) -> None:
    squat = await _exercise(auth_client, "Squat")
    session = await _log(auth_client, "2026-12-29", (squat, [_lift(50)] * 2))
    accept = f"/gym/session-exercises/{session['exercises'][0]['id']}/weight-suggestion/accept"
    other = await register_and_login(auth_client, "other@example.com")
    assert (await auth_client.post(accept, headers=other)).status_code == 404
    assert len(await _suggestions(auth_client, session)) == 1


async def test_suggestion_query_count_does_not_grow_with_exercises(
    auth_client: AsyncClient, engine: AsyncEngine
) -> None:
    ids = [await _exercise(auth_client, f"Exercise {n}") for n in range(5)]
    for day, weight in (("2026-12-22", 10), ("2026-12-29", 12)):
        one = await _log(auth_client, day, (ids[0], [_lift(weight)] * 2))
        many = await _log(auth_client, day, *[(i, [_lift(weight)] * 2) for i in ids[1:]])
    statements: list[str] = []

    def record(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        assert len(await _suggestions(auth_client, one)) == 1
        single = len(statements)
        statements.clear()
        assert len(await _suggestions(auth_client, many)) == 4
        assert len(statements) == single
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)


async def test_working_weight_is_editable_and_positive(auth_client: AsyncClient) -> None:
    payload = exercise_payload("Squat", working_weight_kg=60)
    created = (await auth_client.post("/gym/exercises", json=payload)).json()
    assert created["working_weight_kg"] == 60
    url = f"/gym/exercises/{created['id']}"
    assert (await auth_client.patch(url, json={"name": "S"})).json()["working_weight_kg"] == 60
    assert (await auth_client.patch(url, json={"working_weight_kg": 0})).status_code == 422
    cleared = await auth_client.patch(url, json={"working_weight_kg": None})
    assert cleared.json()["working_weight_kg"] is None


async def test_weight_suggestions_are_isolated_between_users(auth_client: AsyncClient) -> None:
    routine, session = await _applied_routine(auth_client)
    squat = session["exercises"][0]
    for exercise_set in squat["sets"]:
        await auth_client.patch(
            f"/gym/sets/{exercise_set['id']}", json={"weight_kg": 80, "completed": True}
        )
    url = f"/gym/sessions/{session['id']}/weight-suggestions"
    accept_url = f"/gym/session-exercises/{squat['id']}/weight-suggestion/accept"

    other = await register_and_login(auth_client, "other@example.com")
    assert (await auth_client.get(url, headers=other)).status_code == 404
    assert (await auth_client.post(accept_url, headers=other)).status_code == 404
    assert (await auth_client.get("/gym/sessions/999/weight-suggestions")).status_code == 404
    assert (await auth_client.get(f"/gym/routines/{routine['id']}")).json() == routine
    assert len((await auth_client.get(url)).json()) == 1


async def test_history_is_newest_first_with_completed_sets_only(auth_client: AsyncClient) -> None:
    squat, bench = await _exercise(auth_client, "Squat"), await _exercise(auth_client, "Bench")
    newest = await _log(auth_client, "2026-10-20", (squat, [_lift(70), _lift(75, completed=False)]))
    oldest = await _log(auth_client, "2026-10-01", (squat, [_lift(60)]), (bench, [_lift(40)]))
    await _log(auth_client, "2026-10-15", (squat, [_lift(99, completed=False)]))
    twice = await _log(auth_client, "2026-10-10", (squat, [_lift(65)]), (squat, [_lift(50)]))

    response = await auth_client.get(f"/gym/exercises/{squat}/history")
    assert response.status_code == 200, response.text
    history = response.json()
    assert [(e["session_id"], e["scheduled_date"]) for e in history] == [
        (newest["id"], "2026-10-20"),
        (twice["id"], "2026-10-10"),
        (twice["id"], "2026-10-10"),
        (oldest["id"], "2026-10-01"),
    ]
    assert [[s["weight_kg"] for s in e["sets"]] for e in history] == [[70], [50], [65], [60]]
    assert history[0]["session_exercise_id"] == newest["exercises"][0]["id"]


async def test_history_includes_cardio_metrics_and_intervals(auth_client: AsyncClient) -> None:
    treadmill = await _exercise(auth_client, "Treadmill")
    intervals = [
        {"duration_s": 300, "distance_m": 500, "speed": 6, "incline_pct": 8, "level": None},
        {"duration_s": 120, "distance_m": 330, "speed": 10, "incline_pct": 1, "level": 3},
    ]
    await _log(
        auth_client,
        "2026-10-08",
        (
            treadmill,
            [{"completed": True, "rpe": 7, "added_weight_kg": 5, "intervals": intervals}],
        ),
    )
    [entry] = (await auth_client.get(f"/gym/exercises/{treadmill}/history")).json()
    [performed] = entry["sets"]
    assert (performed["duration_s"], performed["distance_m"]) == (420, 830)
    assert (performed["rpe"], performed["added_weight_kg"]) == (7, 5)
    assert performed["intervals"] == [
        {"position": position, **interval} for position, interval in enumerate(intervals, start=1)
    ]


async def test_history_filters_and_paginates(auth_client: AsyncClient) -> None:
    squat = await _exercise(auth_client, "Squat")
    for day in (1, 2, 3, 4, 5):
        # Day 3 has no completed sets: it must not take a slot in any page.
        await _log(auth_client, f"2026-10-0{day}", (squat, [_lift(60, completed=day != 3)]))
    url = f"/gym/exercises/{squat}/history"

    async def days(**params: Any) -> list[int]:
        response = await auth_client.get(url, params=params)
        assert response.status_code == 200, response.text
        return [int(e["scheduled_date"][-1]) for e in response.json()]

    assert await days() == [5, 4, 2, 1]
    assert await days(limit=3) == [5, 4, 2]
    assert await days(limit=3, offset=3) == [1]
    assert await days(offset=4) == []
    assert await days(**{"from": "2026-10-02"}) == [5, 4, 2]
    assert await days(to="2026-10-04") == [4, 2, 1]
    assert await days(**{"from": "2026-10-02", "to": "2026-10-04"}, limit=1, offset=1) == [2]

    for invalid in (
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
        {"from": "2026-10-04", "to": "2026-10-02"},
    ):
        assert (await auth_client.get(url, params=invalid)).status_code == 422, invalid


async def test_history_query_count_does_not_grow_with_entries(
    auth_client: AsyncClient, engine: AsyncEngine
) -> None:
    squat = await _exercise(auth_client, "Squat")
    interval_set = {"completed": True, "intervals": [{"duration_s": 60, "speed": 8}]}
    statements: list[str] = []

    def record(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        statements.append(statement)

    async def count(expected_entries: int) -> int:
        statements.clear()
        response = await auth_client.get(f"/gym/exercises/{squat}/history")
        assert len(response.json()) == expected_entries
        return len(statements)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        await _log(auth_client, "2026-10-01", (squat, [interval_set]))
        single = await count(1)
        for day in range(2, 7):
            await _log(auth_client, f"2026-10-0{day}", (squat, [interval_set, _lift(60)]))
        assert await count(6) == single
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)


async def test_history_is_isolated_between_users(auth_client: AsyncClient) -> None:
    squat = await _exercise(auth_client, "Squat")
    await _log(auth_client, "2026-10-01", (squat, [_lift(60)]))
    other = await register_and_login(auth_client, "other@example.com")
    response = await auth_client.get(f"/gym/exercises/{squat}/history", headers=other)
    assert response.status_code == 404
    assert (await auth_client.get("/gym/exercises/999/history")).status_code == 404
