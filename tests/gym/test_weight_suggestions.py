from datetime import date

import pytest

from aceso.gym.application.weight_suggestions import WeightSuggestionService
from aceso.gym.domain.entities import (
    ExerciseSet,
    Routine,
    RoutineExercise,
    SessionExercise,
    WorkoutSession,
)
from aceso.gym.domain.progression import suggest_weight
from aceso.shared.domain.errors import InvalidOperationError, NotFoundError
from tests.gym.fakes import FakeRoutineRepository, FakeWorkoutSessionRepository

SQUAT, BENCH = 10, 11


def _done(*weights: float | None) -> list[ExerciseSet]:
    return [ExerciseSet(reps=5, weight_kg=w, completed=True) for w in weights]


@pytest.mark.parametrize(
    ("target", "weights", "expected"),
    [
        (60, [60, 60, 65], None),  # a single heavier set is not enough
        (60, [60, 65, 65], 65),
        (60, [62.5, 65], 62.5),  # highest weight reached in both
        (60, [70, 62.5, 65], 65),
        (60, [60, 60], None),  # equal is not heavier
        (60, [55, 50], None),
        (60, [None, 65], None),
        (60, [], None),
        (None, [20, 22.5], 20),
        (None, [0, 0], None),
        (None, [20], None),
        (0, [5, 5], 5),
    ],
)
def test_suggest_weight(
    target: float | None, weights: list[float | None], expected: float | None
) -> None:
    assert suggest_weight(target, _done(*weights)) == expected


def test_incomplete_sets_are_ignored() -> None:
    sets = [*_done(65), ExerciseSet(reps=5, weight_kg=65), ExerciseSet(reps=5, weight_kg=70)]
    assert suggest_weight(60, sets) is None


class Gym:
    def __init__(self) -> None:
        self.routines = FakeRoutineRepository()
        self.sessions = FakeWorkoutSessionRepository()
        self.service = WeightSuggestionService(self.sessions, self.routines)

    async def routine(self, *targets: tuple[int, float | None]) -> int:
        routine = await self.routines.add(
            Routine(
                user_id=1,
                name="Full body",
                exercises=[
                    RoutineExercise(exercise_id=e, position=p, target_reps=5, target_weight_kg=w)
                    for p, (e, w) in enumerate(targets, start=1)
                ],
            )
        )
        assert routine.id
        return routine.id

    async def session(
        self, routine_id: int | None, *items: tuple[int, list[ExerciseSet]]
    ) -> WorkoutSession:
        return await self.sessions.add(
            WorkoutSession(
                user_id=1,
                scheduled_date=date(2026, 10, 9),
                routine_id=routine_id,
                exercises=[
                    SessionExercise(exercise_id=e, position=p, sets=sets)
                    for p, (e, sets) in enumerate(items, start=1)
                ],
            )
        )

    async def targets(self, routine_id: int) -> list[float | None]:
        routine = await self.routines.get(1, routine_id)
        assert routine
        return [e.target_weight_kg for e in routine.exercises]


@pytest.fixture
def gym() -> Gym:
    return Gym()


async def test_session_without_routine_or_counterpart_has_no_suggestions(gym: Gym) -> None:
    free = await gym.session(None, (SQUAT, _done(100, 100)))
    assert free.id
    assert await gym.service.list_for_session(1, free.id) == []

    routine_id = await gym.routine((BENCH, 40))
    extra = await gym.session(routine_id, (SQUAT, _done(100, 100)))
    assert extra.id
    assert await gym.service.list_for_session(1, extra.id) == []


async def test_duplicate_exercises_are_paired_by_occurrence(gym: Gym) -> None:
    routine_id = await gym.routine((SQUAT, 100), (BENCH, 40), (SQUAT, 60))
    session = await gym.session(
        routine_id,
        (SQUAT, _done(100, 100)),
        (SQUAT, _done(70, 70)),  # paired with the 60 kg one
        (SQUAT, _done(200, 200)),  # no third squat in the routine
    )
    assert session.id
    suggestions = await gym.service.list_for_session(1, session.id)
    assert [
        (s.session_exercise_id, s.current_weight_kg, s.suggested_weight_kg) for s in suggestions
    ] == [(session.exercises[1].id, 60, 70)]

    await gym.service.accept(1, suggestions[0].session_exercise_id)
    assert await gym.targets(routine_id) == [100, 40, 70]


async def test_accept_updates_only_that_target_and_clears_the_suggestion(gym: Gym) -> None:
    routine_id = await gym.routine((SQUAT, 60), (BENCH, None))
    session = await gym.session(routine_id, (SQUAT, _done(62.5, 65)), (BENCH, _done(40, 40)))
    assert session.id and session.exercises[0].id
    assert len(await gym.service.list_for_session(1, session.id)) == 2
    assert await gym.targets(routine_id) == [60, None]  # listing changes nothing

    updated = await gym.service.accept(1, session.exercises[0].id)
    assert (updated.exercise_id, updated.target_weight_kg, updated.target_reps) == (SQUAT, 62.5, 5)
    assert await gym.targets(routine_id) == [62.5, None]

    remaining = await gym.service.list_for_session(1, session.id)
    assert [(s.exercise_id, s.current_weight_kg) for s in remaining] == [(BENCH, None)]
    with pytest.raises(InvalidOperationError):
        await gym.service.accept(1, session.exercises[0].id)


async def test_accept_without_suggestion_fails(gym: Gym) -> None:
    routine_id = await gym.routine((SQUAT, 60))
    session = await gym.session(routine_id, (SQUAT, _done(60, 65)))
    assert session.exercises[0].id
    with pytest.raises(InvalidOperationError):
        await gym.service.accept(1, session.exercises[0].id)
    assert await gym.targets(routine_id) == [60]


async def test_foreign_or_missing_resources_are_not_found(gym: Gym) -> None:
    routine_id = await gym.routine((SQUAT, 60))
    session = await gym.session(routine_id, (SQUAT, _done(65, 65)))
    assert session.id and session.exercises[0].id
    with pytest.raises(NotFoundError):
        await gym.service.list_for_session(2, session.id)
    with pytest.raises(NotFoundError):
        await gym.service.accept(2, session.exercises[0].id)
    with pytest.raises(NotFoundError):
        await gym.service.accept(1, 999)
