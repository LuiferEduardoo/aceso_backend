"""Gym tools: exercises, routines and workout sessions (calendar, exercises, sets)."""

from datetime import date
from typing import Annotated

from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession

from aceso.gym.api.schemas import (
    ExerciseCreate,
    ExerciseHistoryEntryRead,
    ExerciseRead,
    ExerciseSetIn,
    ExerciseSetRead,
    ExerciseSetUpdate,
    ExerciseUpdate,
    RoutineCreate,
    RoutineExerciseRead,
    RoutineRead,
    SessionExerciseRead,
    WeekSessionsRead,
    WeightSuggestionRead,
    WorkoutSessionCreate,
    WorkoutSessionRead,
    WorkoutSessionUpdate,
)
from aceso.gym.application.apply_routine import ApplyRoutine
from aceso.gym.application.exercise_photos import decode_base64_photo, detect_photo_type
from aceso.gym.application.exercises import ExerciseService
from aceso.gym.application.routines import RoutineService
from aceso.gym.application.sessions import (
    DEFAULT_HISTORY_LIMIT,
    MAX_HISTORY_LIMIT,
    WorkoutSessionService,
)
from aceso.gym.application.week_sessions import AddWeekSessions
from aceso.gym.application.weight_suggestions import WeightSuggestionService
from aceso.gym.domain.entities import Exercise, Routine, WeekSource, WorkoutSession
from aceso.gym.infrastructure.exercise_repository import SqlAlchemyExerciseRepository
from aceso.gym.infrastructure.routine_repository import SqlAlchemyRoutineRepository
from aceso.gym.infrastructure.session_repository import SqlAlchemyWorkoutSessionRepository
from aceso.identity.domain.api_keys import Scope
from aceso.mcp.toolkit import ScopedToolkit, reject_nulls
from aceso.shared.domain.errors import InvalidOperationError
from aceso.shared.domain.storage import FileStorage

Id = Annotated[int, Field(ge=1)]
FromDate = Annotated[date, Field(description="First day, inclusive (YYYY-MM-DD)")]
ToDate = Annotated[date, Field(description="Last day, inclusive (YYYY-MM-DD)")]


def _exercises(session: AsyncSession, storage: FileStorage | None = None) -> ExerciseService:
    return ExerciseService(SqlAlchemyExerciseRepository(session), storage)


def _routines(session: AsyncSession) -> RoutineService:
    return RoutineService(
        SqlAlchemyRoutineRepository(session), SqlAlchemyExerciseRepository(session)
    )


def _sessions(session: AsyncSession) -> WorkoutSessionService:
    return WorkoutSessionService(
        SqlAlchemyWorkoutSessionRepository(session), SqlAlchemyExerciseRepository(session)
    )


def _suggestions(session: AsyncSession) -> WeightSuggestionService:
    return WeightSuggestionService(
        SqlAlchemyWorkoutSessionRepository(session), SqlAlchemyRoutineRepository(session)
    )


def register(kit: ScopedToolkit) -> None:
    # Exercises ---------------------------------------------------------------------------

    @kit.tool(Scope.GYM_READ, "List the user's exercise catalog.")
    async def list_exercises() -> list[ExerciseRead]:
        async with kit.runtime.transaction() as tx:
            exercises = await _exercises(tx.session).list_all(kit.user_id())
        return [ExerciseRead.from_entity(e) for e in exercises]

    @kit.tool(Scope.GYM_READ, "Get one exercise by id.")
    async def get_exercise(exercise_id: Id) -> ExerciseRead:
        async with kit.runtime.transaction() as tx:
            exercise = await _exercises(tx.session).get(kit.user_id(), exercise_id)
        return ExerciseRead.from_entity(exercise)

    @kit.tool(
        Scope.GYM_WRITE,
        "Create an exercise in the user's catalog. secondary_muscles must be unique and "
        "must not include the primary muscle_group.",
    )
    async def create_exercise(exercise: ExerciseCreate) -> ExerciseRead:
        async with kit.runtime.transaction() as tx:
            created = await _exercises(tx.session).create(
                Exercise(user_id=kit.user_id(), **exercise.model_dump())
            )
        return ExerciseRead.from_entity(created)

    @kit.tool(
        Scope.GYM_WRITE, "Update an exercise. Only the fields present in `changes` are modified."
    )
    async def update_exercise(exercise_id: Id, changes: ExerciseUpdate) -> ExerciseRead:
        values = changes.model_dump(exclude_unset=True)
        reject_nulls(
            values, "name", "muscle_group", "secondary_muscles", "equipment", "exercise_type"
        )
        async with kit.runtime.transaction() as tx:
            exercise = await _exercises(tx.session).update(kit.user_id(), exercise_id, values)
        return ExerciseRead.from_entity(exercise)

    @kit.tool(
        Scope.GYM_READ,
        "History of an exercise, newest first: the completed sets of each session with reps, "
        "weights (kg), duration (s), distance (m), rpe and intervals (speed, incline, level). "
        "Optionally between two dates; page with limit/offset.",
    )
    async def get_exercise_history(
        exercise_id: Id,
        start: FromDate | None = None,
        end: ToDate | None = None,
        limit: Annotated[int, Field(ge=1, le=MAX_HISTORY_LIMIT)] = DEFAULT_HISTORY_LIMIT,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> list[ExerciseHistoryEntryRead]:
        async with kit.runtime.transaction() as tx:
            entries = await _sessions(tx.session).exercise_history(
                kit.user_id(), exercise_id, start=start, end=end, limit=limit, offset=offset
            )
        return [ExerciseHistoryEntryRead.model_validate(e) for e in entries]

    @kit.tool(
        Scope.GYM_WRITE,
        "Set the photo of an exercise, replacing any existing one. Give exactly one of "
        "image_url (recommended: a public https link to the image file, downloaded by the "
        "server) or image_base64 (small images only). Formats: JPEG, PNG or WEBP, up to "
        f"{kit.runtime.settings().max_upload_bytes / (1024 * 1024):g} MB.",
        destructive=True,
    )
    async def set_exercise_photo(
        exercise_id: Id,
        image_url: Annotated[
            str | None, Field(max_length=2048, description="Public https URL of the image")
        ] = None,
        image_base64: Annotated[
            str | None, Field(description="Base64 image; a data: URL is accepted too")
        ] = None,
    ) -> ExerciseRead:
        if (image_url is None) == (image_base64 is None):
            raise InvalidOperationError("Provide exactly one of image_url or image_base64")
        user_id = kit.user_id()
        # Ownership first (nothing is fetched for foreign ids), in its own transaction so
        # none stays open during the download.
        async with kit.runtime.transaction() as tx:
            await _exercises(tx.session).get(user_id, exercise_id)

        max_bytes = kit.runtime.settings().max_upload_bytes
        if image_url is not None:
            content = await kit.runtime.image_downloader().download(image_url, max_bytes)
        else:
            assert image_base64 is not None
            content = decode_base64_photo(image_base64, max_bytes)
        media_type = detect_photo_type(content)

        async with kit.runtime.transaction() as tx:
            service = _exercises(tx.session, kit.runtime.file_storage())
            exercise = await service.set_photo(user_id, exercise_id, media_type, content)
        return ExerciseRead.from_entity(exercise)

    # Routines ----------------------------------------------------------------------------

    @kit.tool(
        Scope.GYM_READ,
        "List the user's routines (workout templates) with their exercises and the weekdays "
        "they are trained on (0=Monday .. 6=Sunday; empty when not set).",
    )
    async def list_routines() -> list[RoutineRead]:
        async with kit.runtime.transaction() as tx:
            routines = await _routines(tx.session).list_all(kit.user_id())
        return [RoutineRead.from_entity(r) for r in routines]

    @kit.tool(Scope.GYM_READ, "Get one routine by id.")
    async def get_routine(routine_id: Id) -> RoutineRead:
        async with kit.runtime.transaction() as tx:
            routine = await _routines(tx.session).get(kit.user_id(), routine_id)
        return RoutineRead.from_entity(routine)

    @kit.tool(
        Scope.GYM_WRITE,
        "Create a routine: an ordered list of the user's exercises with optional targets "
        "(sets, reps, weight in kg, duration in seconds), and optionally the weekdays it is "
        "trained on (0=Monday .. 6=Sunday), which add_week_sessions uses.",
    )
    async def create_routine(routine: RoutineCreate) -> RoutineRead:
        async with kit.runtime.transaction() as tx:
            created = await _routines(tx.session).create(
                Routine(
                    user_id=kit.user_id(),
                    name=routine.name,
                    description=routine.description,
                    weekdays=routine.weekdays,
                    exercises=[item.to_entity() for item in routine.exercises],
                )
            )
        return RoutineRead.from_entity(created)

    @kit.tool(
        Scope.GYM_WRITE,
        "Schedule a planned workout session from a routine on a date (YYYY-MM-DD); the "
        "routine's targets become planned sets.",
    )
    async def apply_routine(
        routine_id: Id, scheduled_date: date, notes: str | None = None
    ) -> WorkoutSessionRead:
        async with kit.runtime.transaction() as tx:
            use_case = ApplyRoutine(
                SqlAlchemyRoutineRepository(tx.session),
                SqlAlchemyWorkoutSessionRepository(tx.session),
            )
            session = await use_case.execute(kit.user_id(), routine_id, scheduled_date, notes)
        return WorkoutSessionRead.model_validate(session)

    @kit.tool(
        Scope.GYM_WRITE,
        "Plan a whole week of workout sessions at once. source='routines' schedules each "
        "routine on its weekdays; source='previous_week' repeats the sessions of the week "
        "before (routines are re-applied with their current target weights). If the user did "
        "not say which source to use, ASK them before calling this tool. Always pass "
        "not_before as the user's current date so days already gone are not filled. Sessions "
        "already on the calendar are not duplicated: skipped_existing counts them. An empty "
        "`created` is not an error.",
    )
    async def add_week_sessions(
        week_start: Annotated[
            date, Field(description="Any date of the week to plan (weeks start on Monday)")
        ],
        source: WeekSource,
        not_before: Annotated[
            date | None, Field(description="The user's today: nothing is created before it")
        ] = None,
    ) -> WeekSessionsRead:
        async with kit.runtime.transaction() as tx:
            use_case = AddWeekSessions(
                SqlAlchemyRoutineRepository(tx.session),
                SqlAlchemyWorkoutSessionRepository(tx.session),
            )
            result = await use_case.execute(kit.user_id(), week_start, source, not_before)
        return WeekSessionsRead.model_validate(result)

    # Workout sessions --------------------------------------------------------------------

    @kit.tool(Scope.GYM_READ, "Workout calendar: sessions scheduled between two dates.")
    async def list_sessions(start: FromDate, end: ToDate) -> list[WorkoutSessionRead]:
        async with kit.runtime.transaction() as tx:
            sessions = await _sessions(tx.session).calendar(kit.user_id(), start, end)
        return [WorkoutSessionRead.model_validate(s) for s in sessions]

    @kit.tool(Scope.GYM_READ, "Get one workout session with its exercises, sets and intervals.")
    async def get_session(session_id: Id) -> WorkoutSessionRead:
        async with kit.runtime.transaction() as tx:
            session = await _sessions(tx.session).get(kit.user_id(), session_id)
        return WorkoutSessionRead.model_validate(session)

    @kit.tool(
        Scope.GYM_WRITE,
        "Create a workout session, optionally with nested exercises, sets and intervals. "
        "Weights in kg, durations in seconds, distances in meters, rpe 1-10.",
    )
    async def create_session(session: WorkoutSessionCreate) -> WorkoutSessionRead:
        async with kit.runtime.transaction() as tx:
            created = await _sessions(tx.session).create(
                WorkoutSession(
                    user_id=kit.user_id(),
                    exercises=[item.to_entity() for item in session.exercises],
                    **session.model_dump(exclude={"exercises"}),
                )
            )
        return WorkoutSessionRead.model_validate(created)

    @kit.tool(
        Scope.GYM_WRITE,
        "Update a workout session's date, status, start/finish times or notes. Only the "
        "fields present in `changes` are modified.",
    )
    async def update_session(session_id: Id, changes: WorkoutSessionUpdate) -> WorkoutSessionRead:
        values = changes.model_dump(exclude_unset=True)
        reject_nulls(values, "scheduled_date", "status")
        async with kit.runtime.transaction() as tx:
            session = await _sessions(tx.session).update(kit.user_id(), session_id, values)
        return WorkoutSessionRead.model_validate(session)

    @kit.tool(Scope.GYM_WRITE, "Add an exercise (from the user's catalog) to a workout session.")
    async def add_session_exercise(
        session_id: Id, exercise_id: Id, notes: str | None = None
    ) -> SessionExerciseRead:
        async with kit.runtime.transaction() as tx:
            item = await _sessions(tx.session).add_exercise(
                kit.user_id(), session_id, exercise_id, notes
            )
        return SessionExerciseRead.model_validate(item)

    @kit.tool(
        Scope.GYM_WRITE,
        "Add a set to an exercise of a workout session (session_exercise_id comes from "
        "get_session). Weights in kg, durations in seconds, distances in meters.",
    )
    async def add_set(session_exercise_id: Id, exercise_set: ExerciseSetIn) -> ExerciseSetRead:
        async with kit.runtime.transaction() as tx:
            created = await _sessions(tx.session).add_set(
                kit.user_id(), session_exercise_id, exercise_set.to_entity()
            )
        return ExerciseSetRead.model_validate(created)

    @kit.tool(
        Scope.GYM_WRITE,
        "Update a set. Only the fields present in `changes` are modified; `intervals`, when "
        "present, replaces all intervals of the set.",
    )
    async def update_set(set_id: Id, changes: ExerciseSetUpdate) -> ExerciseSetRead:
        values = changes.model_dump(exclude_unset=True, exclude={"intervals"})
        reject_nulls(values, "completed")
        intervals = (
            [i.to_entity() for i in changes.intervals] if changes.intervals is not None else None
        )
        async with kit.runtime.transaction() as tx:
            updated = await _sessions(tx.session).update_set(
                kit.user_id(), set_id, values, intervals
            )
        return ExerciseSetRead.model_validate(updated)

    # Weight suggestions ------------------------------------------------------------------

    @kit.tool(
        Scope.GYM_READ,
        "List the exercises of a session whose routine target weight the user exceeded in at "
        "least 2 completed sets, with the current and suggested weight (kg). Check it after "
        "sets are logged and ask the user whether to update each weight.",
    )
    async def list_weight_suggestions(session_id: Id) -> list[WeightSuggestionRead]:
        async with kit.runtime.transaction() as tx:
            suggestions = await _suggestions(tx.session).list_for_session(kit.user_id(), session_id)
        return [WeightSuggestionRead.model_validate(s) for s in suggestions]

    @kit.tool(
        Scope.GYM_WRITE,
        "Accept a weight suggestion: the suggested weight becomes the routine's target for that "
        "exercise. ALWAYS ask the user for confirmation before calling this tool; if they "
        "decline, do nothing. session_exercise_id comes from list_weight_suggestions.",
    )
    async def accept_weight_suggestion(session_exercise_id: Id) -> RoutineExerciseRead:
        async with kit.runtime.transaction() as tx:
            updated = await _suggestions(tx.session).accept(kit.user_id(), session_exercise_id)
        return RoutineExerciseRead.model_validate(updated)
