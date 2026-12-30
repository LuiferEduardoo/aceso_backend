from datetime import date, timedelta

import pytest

from aceso.gym.application.weight_suggestions import WeightSuggestionService
from aceso.gym.domain.entities import (
    ExerciseSet,
    Routine,
    RoutineExercise,
    SessionExercise,
    SessionStatus,
    WorkoutSession,
)
from aceso.gym.domain.progression import WeightTarget, suggest_weight
from aceso.shared.domain.errors import InvalidOperationError, NotFoundError
from tests.gym.factories import make_exercise
from tests.gym.fakes import (
    FakeExerciseRepository,
    FakeRoutineRepository,
    FakeWorkoutSessionRepository,
)

SQUAT, BENCH = 1, 2
TODAY = date(2026, 10, 9)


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
        self.exercises = FakeExerciseRepository()
        self.service = WeightSuggestionService(self.sessions, self.routines, self.exercises)

    async def create_exercises(self) -> None:
        squat = await self.exercises.add(make_exercise(1, "Squat"))
        bench = await self.exercises.add(make_exercise(1, "Bench"))
        assert (squat.id, bench.id) == (SQUAT, BENCH)

    async def suggested(self, session: WorkoutSession) -> list[tuple[int, float | None, float]]:
        assert session.id
        return [
            (s.exercise_id, s.current_weight_kg, s.suggested_weight_kg)
            for s in await self.service.list_for_session(1, session.id)
        ]

    async def working_weight(self, exercise_id: int) -> float | None:
        exercise = await self.exercises.get(1, exercise_id)
        assert exercise
        return exercise.working_weight_kg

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
        self,
        routine_id: int | None,
        *items: tuple[int, list[ExerciseSet]],
        day: date = TODAY,
        status: SessionStatus = SessionStatus.PLANNED,
    ) -> WorkoutSession:
        return await self.sessions.add(
            WorkoutSession(
                user_id=1,
                scheduled_date=day,
                status=status,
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
async def gym() -> Gym:
    gym = Gym()
    await gym.create_exercises()
    return gym


async def test_duplicate_exercises_are_paired_by_occurrence(gym: Gym) -> None:
    routine_id = await gym.routine((SQUAT, 100), (BENCH, 40), (SQUAT, 60))
    session = await gym.session(
        routine_id,
        (SQUAT, _done(100, 100)),
        (SQUAT, _done(70, 70)),  # paired with the 60 kg one
        (SQUAT, _done(50, 50)),  # no third squat in the routine: against the exercise
    )
    assert session.id
    suggestions = await gym.service.list_for_session(1, session.id)
    assert [
        (s.session_exercise_id, s.current_weight_kg, s.suggested_weight_kg) for s in suggestions
    ] == [(session.exercises[1].id, 60, 70), (session.exercises[2].id, None, 50)]
    assert [s.target for s in suggestions] == [WeightTarget.ROUTINE, WeightTarget.EXERCISE]

    await gym.service.accept(1, suggestions[0].session_exercise_id)
    assert await gym.targets(routine_id) == [100, 40, 70]


async def test_accept_updates_only_that_target_and_clears_the_suggestion(gym: Gym) -> None:
    routine_id = await gym.routine((SQUAT, 60), (BENCH, None))
    session = await gym.session(routine_id, (SQUAT, _done(62.5, 65)), (BENCH, _done(40, 40)))
    assert session.id and session.exercises[0].id
    assert len(await gym.service.list_for_session(1, session.id)) == 2
    assert await gym.targets(routine_id) == [60, None]  # listing changes nothing

    updated = await gym.service.accept(1, session.exercises[0].id)
    assert (updated.exercise_id, updated.target_weight_kg) == (SQUAT, 62.5)
    assert updated.target == WeightTarget.ROUTINE
    assert await gym.working_weight(SQUAT) is None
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


async def test_without_routine_compares_with_the_previous_session(gym: Gym) -> None:
    """Regression: sessions not created from a routine never got suggestions."""
    await gym.session(None, (SQUAT, _done(10, 10, 10)), day=TODAY - timedelta(days=7))
    session = await gym.session(None, (SQUAT, _done(12.5, 12.5, 12.5)))
    assert await gym.suggested(session) == [(SQUAT, 10, 12.5)]

    assert session.id and session.exercises[0].id
    accepted = await gym.service.accept(1, session.exercises[0].id)
    assert (accepted.target, accepted.target_weight_kg) == (WeightTarget.EXERCISE, 12.5)
    assert await gym.working_weight(SQUAT) == 12.5
    assert await gym.suggested(session) == []
    with pytest.raises(InvalidOperationError):
        await gym.service.accept(1, session.exercises[0].id)


async def test_previous_session_needs_enough_completed_sets(gym: Gym) -> None:
    await gym.session(None, (SQUAT, _done(20, 20)), day=TODAY - timedelta(days=14))
    await gym.session(None, (SQUAT, _done(90)), day=TODAY - timedelta(days=7))
    pending = [ExerciseSet(reps=5, weight_kg=90) for _ in range(3)]
    await gym.session(None, (SQUAT, pending), day=TODAY - timedelta(days=3))
    session = await gym.session(None, (SQUAT, _done(25, 25)))
    await gym.session(None, (SQUAT, _done(99, 99)), day=TODAY + timedelta(days=1))
    assert await gym.suggested(session) == [(SQUAT, 20, 25)]


async def test_first_time_offers_an_initial_weight(gym: Gym) -> None:
    session = await gym.session(None, (SQUAT, _done(40, 40)), (BENCH, _done(0, 0)))
    assert await gym.suggested(session) == [(SQUAT, None, 40)]
    later = await gym.session(
        None, (SQUAT, [ExerciseSet(reps=5, weight_kg=30)]), day=TODAY + timedelta(days=7)
    )
    assert session.exercises[0].id
    await gym.service.accept(1, session.exercises[0].id)
    assert gym.sessions.items[later.id or 0].exercises[0].sets[0].weight_kg == 30


async def test_working_weight_wins_over_the_previous_session(gym: Gym) -> None:
    exercise = await gym.exercises.get(1, SQUAT)
    assert exercise
    exercise.working_weight_kg = 50
    await gym.exercises.update(exercise)
    await gym.session(None, (SQUAT, _done(30, 30)), day=TODAY - timedelta(days=7))
    assert await gym.suggested(await gym.session(None, (SQUAT, _done(50, 50)))) == []
    assert await gym.suggested(await gym.session(None, (SQUAT, _done(55, 55)))) == [(SQUAT, 50, 55)]


async def test_exercise_outside_the_routine_or_with_a_deleted_one(gym: Gym) -> None:
    routine_id = await gym.routine((BENCH, 40))
    extra = await gym.session(routine_id, (SQUAT, _done(100, 100)), (BENCH, _done(45, 45)))
    assert extra.id
    suggestions = await gym.service.list_for_session(1, extra.id)
    assert [(s.exercise_id, s.target) for s in suggestions] == [
        (SQUAT, WeightTarget.EXERCISE),
        (BENCH, WeightTarget.ROUTINE),
    ]
    gym.routines.items.clear()
    assert await gym.suggested(extra) == [(SQUAT, None, 100), (BENCH, None, 45)]


async def test_repeated_exercise_without_routine_gets_one_suggestion(gym: Gym) -> None:
    session = await gym.session(
        None, (SQUAT, _done(60)), (BENCH, _done(20)), (SQUAT, _done(65, 70))
    )
    assert session.id
    [suggestion] = await gym.service.list_for_session(1, session.id)
    assert suggestion.session_exercise_id == session.exercises[0].id
    assert suggestion.suggested_weight_kg == 65


async def test_accept_raises_only_later_pending_sets_at_the_old_weight(gym: Gym) -> None:
    def sets() -> list[ExerciseSet]:
        # A warm-up, two working sets and one already done.
        return [
            ExerciseSet(reps=10, weight_kg=20),
            ExerciseSet(reps=5, weight_kg=45),
            ExerciseSet(reps=5, weight_kg=45),
            ExerciseSet(reps=5, weight_kg=45, completed=True),
        ]

    week = timedelta(days=7)
    before = await gym.session(None, (SQUAT, [*sets(), *_done(45)]), day=TODAY - week)
    session = await gym.session(None, (SQUAT, _done(50, 50)))
    later = await gym.session(None, (SQUAT, sets()), (BENCH, sets()), day=TODAY + week)
    skipped = await gym.session(
        None, (SQUAT, sets()), day=TODAY + week, status=SessionStatus.SKIPPED
    )
    assert session.exercises[0].id
    await gym.service.accept(1, session.exercises[0].id)

    def weights(target: WorkoutSession, index: int = 0) -> list[float | None]:
        return [s.weight_kg for s in gym.sessions.items[target.id or 0].exercises[index].sets]

    assert weights(later) == [20, 50, 50, 45]
    assert weights(later, 1) == [20, 45, 45, 45]
    assert weights(skipped) == [20, 45, 45, 45]
    assert weights(before) == [20, 45, 45, 45, 45]
