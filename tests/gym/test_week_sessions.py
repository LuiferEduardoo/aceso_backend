from datetime import UTC, date, datetime, timedelta

import pytest

from aceso.gym.application.week_sessions import AddWeekSessions
from aceso.gym.domain.entities import (
    ExerciseSet,
    Routine,
    RoutineExercise,
    SessionExercise,
    SessionStatus,
    SetInterval,
    WeekSessions,
    WeekSource,
    WorkoutSession,
)
from aceso.shared.domain.errors import InvalidOperationError
from tests.gym.fakes import FakeRoutineRepository, FakeWorkoutSessionRepository

MONDAY = date(2026, 10, 12)
PREVIOUS_MONDAY = date(2026, 10, 5)


class Gym:
    """The use case on top of in-memory repositories, plus shortcuts to fill them."""

    def __init__(self) -> None:
        self.routines = FakeRoutineRepository()
        self.sessions = FakeWorkoutSessionRepository()

    async def add_week(
        self,
        source: WeekSource,
        week_start: date = MONDAY,
        not_before: date | None = None,
        user_id: int = 1,
    ) -> WeekSessions:
        use_case = AddWeekSessions(self.routines, self.sessions)
        return await use_case.execute(user_id, week_start, source, not_before)

    async def routine(self, name: str, weekdays: list[int], user_id: int = 1) -> Routine:
        exercises = [
            RoutineExercise(exercise_id=10, position=1, target_sets=2, target_weight_kg=60)
        ]
        return await self.routines.add(
            Routine(user_id=user_id, name=name, weekdays=weekdays, exercises=exercises)
        )

    async def session(
        self, day: date, *exercise_ids: int, routine_id: int | None = None, user_id: int = 1
    ) -> WorkoutSession:
        exercises = [
            SessionExercise(exercise_id=exercise_id, position=position)
            for position, exercise_id in enumerate(exercise_ids, start=1)
        ]
        return await self.sessions.add(
            WorkoutSession(
                user_id=user_id, scheduled_date=day, routine_id=routine_id, exercises=exercises
            )
        )


@pytest.fixture
def gym() -> Gym:
    return Gym()


def _days(result: WeekSessions) -> list[date]:
    return [s.scheduled_date for s in result.created]


# From the routines' weekdays --------------------------------------------------------------


async def test_routines_are_scheduled_on_their_weekdays(gym: Gym) -> None:
    legs = await gym.routine("Legs", [0, 3])
    push = await gym.routine("Push", [6])
    await gym.routine("No days", [])

    result = await gym.add_week(WeekSource.ROUTINES)

    assert result.week_start == MONDAY and result.skipped_existing == 0
    assert [(s.scheduled_date, s.routine_id) for s in result.created] == [
        (date(2026, 10, 12), legs.id),
        (date(2026, 10, 15), legs.id),
        (date(2026, 10, 18), push.id),
    ]
    session = result.created[0]
    assert session.status == SessionStatus.PLANNED
    assert [(s.weight_kg, s.completed) for s in session.exercises[0].sets] == [(60, False)] * 2


@pytest.mark.parametrize(
    ("day", "monday"),
    [
        (date(2026, 10, 12), date(2026, 10, 12)),
        (date(2026, 10, 18), date(2026, 10, 12)),
        (date(2026, 10, 19), date(2026, 10, 19)),
        (date(2027, 1, 1), date(2026, 12, 28)),  # the week spans two years
    ],
)
async def test_any_date_is_normalised_to_its_monday(gym: Gym, day: date, monday: date) -> None:
    await gym.routine("Daily", [0, 6])
    result = await gym.add_week(WeekSource.ROUTINES, day)
    assert result.week_start == monday
    assert _days(result) == [monday, monday + timedelta(days=6)]


@pytest.mark.parametrize("day", [date.min, date.max])
async def test_unrepresentable_weeks_are_rejected(gym: Gym, day: date) -> None:
    with pytest.raises(InvalidOperationError):
        await gym.add_week(WeekSource.PREVIOUS_WEEK, day)


async def test_nothing_is_created_before_not_before(gym: Gym) -> None:
    routine = await gym.routine("Legs", [0, 2, 4])
    await gym.session(MONDAY, routine_id=routine.id)

    result = await gym.add_week(WeekSource.ROUTINES, not_before=date(2026, 10, 14))
    assert _days(result) == [date(2026, 10, 14), date(2026, 10, 16)]
    assert result.skipped_existing == 0  # Monday is not considered at all

    past = await gym.add_week(WeekSource.ROUTINES, not_before=date(2026, 10, 19))
    assert (past.created, past.skipped_existing) == ([], 0)


async def test_repeating_the_call_creates_nothing(gym: Gym) -> None:
    await gym.routine("Legs", [0, 3])
    await gym.add_week(WeekSource.ROUTINES)
    result = await gym.add_week(WeekSource.ROUTINES)
    assert (result.created, result.skipped_existing) == ([], 2)
    assert len(gym.sessions.items) == 2


@pytest.mark.parametrize("status", list(SessionStatus))
async def test_existing_sessions_of_any_status_are_kept(gym: Gym, status: SessionStatus) -> None:
    routine = await gym.routine("Legs", [0, 3])
    existing = await gym.session(MONDAY, routine_id=routine.id)
    existing.status = status
    await gym.sessions.update(existing)

    result = await gym.add_week(WeekSource.ROUTINES)
    assert _days(result) == [date(2026, 10, 15)] and result.skipped_existing == 1


async def test_other_workouts_on_the_same_day_do_not_count_as_existing(gym: Gym) -> None:
    legs, push = await gym.routine("Legs", [0]), await gym.routine("Push", [])
    await gym.session(MONDAY, routine_id=push.id)
    await gym.session(MONDAY, 10)
    result = await gym.add_week(WeekSource.ROUTINES)
    assert [s.routine_id for s in result.created] == [legs.id]


async def test_no_weekdays_is_an_empty_success(gym: Gym) -> None:
    await gym.routine("Legs", [])
    assert await gym.add_week(WeekSource.ROUTINES) == WeekSessions(week_start=MONDAY)


async def test_the_calendar_is_locked_for_the_user(gym: Gym) -> None:
    await gym.add_week(WeekSource.ROUTINES, user_id=7)
    assert gym.sessions.locks == [7]


# From the previous week -------------------------------------------------------------------


async def test_previous_week_keeps_weekdays_and_ignores_other_weeks(gym: Gym) -> None:
    await gym.session(PREVIOUS_MONDAY - timedelta(days=1), 9)
    await gym.session(PREVIOUS_MONDAY, 10)
    await gym.session(PREVIOUS_MONDAY + timedelta(days=6), 11)
    await gym.session(MONDAY + timedelta(days=7), 12)

    result = await gym.add_week(WeekSource.PREVIOUS_WEEK)
    assert [(s.scheduled_date, s.exercises[0].exercise_id) for s in result.created] == [
        (date(2026, 10, 12), 10),
        (date(2026, 10, 18), 11),
    ]


async def test_previous_week_across_a_year_boundary(gym: Gym) -> None:
    await gym.session(date(2026, 12, 31), 10)
    result = await gym.add_week(WeekSource.PREVIOUS_WEEK, date(2027, 1, 6))
    assert _days(result) == [date(2027, 1, 7)]


async def test_copy_resets_what_was_logged_and_keeps_the_plan(gym: Gym) -> None:
    logged = ExerciseSet(
        set_number=3,
        reps=8,
        weight_kg=50,
        added_weight_kg=5,
        duration_s=60,
        distance_m=200,
        rpe=9,
        completed=True,
        notes="hard",
        intervals=[
            SetInterval(duration_s=60, distance_m=200, speed=12, incline_pct=2, level=4, position=1)
        ],
    )
    source = await gym.sessions.add(
        WorkoutSession(
            user_id=1,
            scheduled_date=PREVIOUS_MONDAY,
            status=SessionStatus.COMPLETED,
            started_at=datetime(2026, 10, 5, 10, tzinfo=UTC),
            finished_at=datetime(2026, 10, 5, 11, tzinfo=UTC),
            notes="felt good",
            exercises=[SessionExercise(exercise_id=10, position=1, notes="slow", sets=[logged])],
        )
    )

    [copy] = (await gym.add_week(WeekSource.PREVIOUS_WEEK)).created

    assert copy.id != source.id and copy.status == SessionStatus.PLANNED
    assert (copy.started_at, copy.finished_at, copy.notes) == (None, None, None)
    [item] = copy.exercises
    assert item.notes == "slow"
    [copied] = item.sets
    assert (copied.set_number, copied.reps, copied.weight_kg, copied.added_weight_kg) == (
        1,
        8,
        50,
        5,
    )
    assert (copied.duration_s, copied.distance_m) == (60, 200)
    assert (copied.completed, copied.rpe, copied.notes) == (False, None, None)
    assert copied.intervals == logged.intervals

    # Deep copy: changing the new session leaves the source untouched.
    assert copied.intervals[0] is not logged.intervals[0]
    stored = await gym.sessions.get(1, source.id or 0)
    assert stored is not None and stored.exercises[0].sets[0].completed


@pytest.mark.parametrize("status", list(SessionStatus))
async def test_previous_week_reapplies_routines_with_current_weights(
    gym: Gym, status: SessionStatus
) -> None:
    routine = await gym.routine("Legs", [])
    source = await gym.session(PREVIOUS_MONDAY, 99, routine_id=routine.id)
    source.status = status
    await gym.sessions.update(source)
    await gym.routines.set_target_weight(1, routine.exercises[0].id or 0, 65)

    [session] = (await gym.add_week(WeekSource.PREVIOUS_WEEK)).created
    assert (session.routine_id, session.status) == (routine.id, SessionStatus.PLANNED)
    assert [e.exercise_id for e in session.exercises] == [10]
    assert [s.weight_kg for s in session.exercises[0].sets] == [65, 65]


async def test_sessions_with_neither_routine_nor_exercises_are_ignored(gym: Gym) -> None:
    await gym.session(PREVIOUS_MONDAY)
    result = await gym.add_week(WeekSource.PREVIOUS_WEEK)
    assert (result.created, result.skipped_existing) == ([], 0)


async def test_repeated_sessions_are_matched_by_count(gym: Gym) -> None:
    routine = await gym.routine("Legs", [])
    for _ in range(2):
        await gym.session(PREVIOUS_MONDAY, 10, 11)
        await gym.session(PREVIOUS_MONDAY, routine_id=routine.id)
    await gym.session(MONDAY, 10, 11)  # one of the two is already there
    await gym.session(MONDAY, 11, 10)  # another order is another workout

    first = await gym.add_week(WeekSource.PREVIOUS_WEEK)
    assert (len(first.created), first.skipped_existing) == (3, 1)
    again = await gym.add_week(WeekSource.PREVIOUS_WEEK)
    assert (len(again.created), again.skipped_existing) == (0, 4)


async def test_other_users_data_is_never_used(gym: Gym) -> None:
    await gym.routine("Theirs", [0], user_id=2)
    await gym.session(PREVIOUS_MONDAY, 10, user_id=2)
    for source in WeekSource:
        assert (await gym.add_week(source)).created == []
    assert len(gym.sessions.items) == 1
