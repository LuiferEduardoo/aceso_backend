from collections import Counter
from collections.abc import Hashable, Iterator
from dataclasses import replace
from datetime import date, timedelta

from aceso.gym.application.apply_routine import plan_from_routine
from aceso.gym.domain.entities import (
    ExerciseSet,
    SessionExercise,
    WeekSessions,
    WeekSource,
    WorkoutSession,
)
from aceso.gym.domain.ports import RoutineRepository, WorkoutSessionRepository
from aceso.shared.domain.errors import InvalidOperationError

_WEEK = timedelta(days=7)


def _week_bounds(day: date) -> tuple[date, date]:
    """Monday and Sunday of the week of `day`; the week before it must be representable too."""
    try:
        monday = day - timedelta(days=day.weekday())
        _ = monday - _WEEK
        return monday, monday + timedelta(days=6)
    except OverflowError as exc:
        raise InvalidOperationError("week_start is out of range") from exc


def _identity(session: WorkoutSession) -> Hashable:
    """What makes two sessions of the same day "the same" workout."""
    exercise_ids = tuple(item.exercise_id for item in session.exercises)
    return (
        session.scheduled_date,
        session.routine_id,
        exercise_ids if session.routine_id is None else None,
    )


def _pending_set(source: ExerciseSet, number: int) -> ExerciseSet:
    return ExerciseSet(
        set_number=number,
        reps=source.reps,
        weight_kg=source.weight_kg,
        added_weight_kg=source.added_weight_kg,
        duration_s=source.duration_s,
        distance_m=source.distance_m,
        intervals=[replace(interval) for interval in source.intervals],
    )


def _repeat(source: WorkoutSession, scheduled_date: date) -> WorkoutSession:
    """A planned copy of a session: same exercises and sets, without what was logged."""
    return WorkoutSession(
        user_id=source.user_id,
        scheduled_date=scheduled_date,
        exercises=[
            SessionExercise(
                exercise_id=item.exercise_id,
                position=position,
                notes=item.notes,
                sets=[_pending_set(s, number) for number, s in enumerate(item.sets, start=1)],
            )
            for position, item in enumerate(source.exercises, start=1)
        ],
    )


class AddWeekSessions:
    """Plan a whole week of sessions, from the routines' weekdays or from the previous week.

    Sessions already on the calendar are never duplicated, so repeating it is harmless.
    """

    def __init__(self, routines: RoutineRepository, sessions: WorkoutSessionRepository) -> None:
        self._routines = routines
        self._sessions = sessions

    async def execute(
        self, user_id: int, week_start: date, source: WeekSource, not_before: date | None = None
    ) -> WeekSessions:
        monday, sunday = _week_bounds(week_start)
        # Before any read: a concurrent call must see the sessions created by this one.
        await self._sessions.lock_calendar(user_id)

        if source == WeekSource.ROUTINES:
            existing = await self._sessions.list_range(user_id, monday, sunday)
            candidates = await self._from_routines(user_id, monday)
        else:
            both_weeks = await self._sessions.list_range(user_id, monday - _WEEK, sunday)
            existing = [s for s in both_weeks if s.scheduled_date >= monday]
            previous = [s for s in both_weeks if s.scheduled_date < monday]
            candidates = await self._from_previous_week(user_id, previous)

        available = Counter(_identity(s) for s in existing)
        missing: list[WorkoutSession] = []
        skipped = 0
        for candidate in sorted(candidates, key=lambda s: s.scheduled_date):
            if not_before is not None and candidate.scheduled_date < not_before:
                continue
            identity = _identity(candidate)
            if available[identity] > 0:
                # Each existing session accounts for one candidate, so repeated ones survive.
                available[identity] -= 1
                skipped += 1
            else:
                missing.append(candidate)

        created = await self._sessions.add_many(user_id, missing) if missing else []
        return WeekSessions(week_start=monday, created=created, skipped_existing=skipped)

    async def _from_routines(self, user_id: int, monday: date) -> list[WorkoutSession]:
        return [
            plan_from_routine(routine, monday + timedelta(days=weekday))
            for routine in await self._routines.list_all(user_id)
            for weekday in routine.weekdays
        ]

    async def _from_previous_week(
        self, user_id: int, previous: list[WorkoutSession]
    ) -> list[WorkoutSession]:
        routines = {}
        if any(s.routine_id is not None for s in previous):
            routines = {r.id: r for r in await self._routines.list_all(user_id)}

        def plan() -> Iterator[WorkoutSession]:
            for session in previous:
                scheduled_date = session.scheduled_date + _WEEK
                routine = routines.get(session.routine_id)
                if routine is not None:
                    yield plan_from_routine(routine, scheduled_date)
                elif session.exercises:
                    yield _repeat(session, scheduled_date)

        return list(plan())
