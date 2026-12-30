"""Planner tools: agenda, calendar events, tasks, resolutions and habits.

Writes that the REST API follows with a Google Calendar sync do the same here: the sync
is scheduled through the same `GoogleSyncTrigger` and runs after the tool's transaction
commits (only when automatic sync is enabled and the user has a working Google link).
"""

from datetime import date
from typing import Annotated
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from aceso.identity.domain.api_keys import Scope
from aceso.mcp.runtime import McpRuntime, ToolTransaction
from aceso.mcp.toolkit import Deleted, ScopedToolkit, reject_nulls
from aceso.planner.api.schemas import (
    AgendaDayRead,
    CalendarEventCreate,
    CalendarEventRead,
    CalendarEventUpdate,
    HabitLogRead,
    HabitRead,
    HabitStatsRead,
    ResolutionCreate,
    ResolutionRead,
    ResolutionUpdate,
    ResolutionYear,
    TaskCreate,
    TaskRead,
    TaskUpdate,
)
from aceso.planner.api.sync_trigger import GoogleSyncTrigger
from aceso.planner.application.agenda import Agenda
from aceso.planner.application.calendar import CalendarService
from aceso.planner.application.habits import HabitService, HabitTracking
from aceso.planner.application.resolutions import ResolutionService
from aceso.planner.application.tasks import TaskService
from aceso.planner.domain.entities import CalendarEvent, Resolution, Task, TaskStatus
from aceso.planner.infrastructure.event_repository import SqlAlchemyCalendarEventRepository
from aceso.planner.infrastructure.google_link_repository import (
    SqlAlchemyGoogleCalendarLinkRepository,
)
from aceso.planner.infrastructure.google_sync_job import build_google_sync_runner
from aceso.planner.infrastructure.habit_repository import SqlAlchemyHabitRepository
from aceso.planner.infrastructure.resolution_repository import SqlAlchemyResolutionRepository
from aceso.planner.infrastructure.task_repository import SqlAlchemyTaskRepository

Id = Annotated[int, Field(ge=1)]
FromDate = Annotated[date, Field(description="First day, inclusive (YYYY-MM-DD)")]
ToDate = Annotated[date, Field(description="Last day, inclusive (YYYY-MM-DD)")]


class HabitLogDeleted(BaseModel):
    habit_id: int
    day: date
    deleted: bool = True


def _tz(runtime: McpRuntime) -> ZoneInfo:
    return ZoneInfo(runtime.settings().timezone)


def _calendar(session: AsyncSession, tz: ZoneInfo) -> CalendarService:
    return CalendarService(SqlAlchemyCalendarEventRepository(session), tz=tz)


def _tasks(session: AsyncSession) -> TaskService:
    return TaskService(
        SqlAlchemyTaskRepository(session), SqlAlchemyCalendarEventRepository(session)
    )


def _resolutions(session: AsyncSession) -> ResolutionService:
    return ResolutionService(SqlAlchemyResolutionRepository(session))


def _habits(session: AsyncSession) -> HabitService:
    return HabitService(
        SqlAlchemyHabitRepository(session), SqlAlchemyCalendarEventRepository(session)
    )


def _tracking(session: AsyncSession, tz: ZoneInfo) -> HabitTracking:
    return HabitTracking(SqlAlchemyHabitRepository(session), tz=tz)


async def _schedule_google_sync(runtime: McpRuntime, tx: ToolTransaction, user_id: int) -> None:
    settings = runtime.settings()
    trigger = GoogleSyncTrigger(
        tx,
        SqlAlchemyGoogleCalendarLinkRepository(tx.session),
        lambda: build_google_sync_runner(
            settings, runtime.sessionmaker(), runtime.google_gateway()
        ),
        enabled=settings.google_sync_enabled,
    )
    await trigger.schedule(user_id)


def register(kit: ScopedToolkit) -> None:
    zone = kit.runtime.settings().timezone
    local_days = f"Days are calendar days in the user's timezone ({zone})."

    # Agenda & events ---------------------------------------------------------------------

    @kit.tool(
        Scope.PLANNER_READ,
        "Per-day agenda between two days: calendar events, tasks due or scheduled that day, "
        f"and habits expected that day with their check-in count. {local_days}",
    )
    async def get_agenda(start: FromDate, end: ToDate) -> list[AgendaDayRead]:
        tz = _tz(kit.runtime)
        async with kit.runtime.transaction() as tx:
            agenda = Agenda(
                SqlAlchemyCalendarEventRepository(tx.session),
                SqlAlchemyTaskRepository(tx.session),
                SqlAlchemyHabitRepository(tx.session),
                tz,
            )
            days = await agenda.between(kit.user_id(), start, end)
        return [AgendaDayRead.from_day(day) for day in days]

    @kit.tool(Scope.PLANNER_READ, f"Calendar events overlapping the days start..end. {local_days}")
    async def list_events(start: FromDate, end: ToDate) -> list[CalendarEventRead]:
        async with kit.runtime.transaction() as tx:
            events = await _calendar(tx.session, _tz(kit.runtime)).between(
                kit.user_id(), start, end
            )
        return [CalendarEventRead.model_validate(e) for e in events]

    @kit.tool(
        Scope.PLANNER_WRITE,
        "Create a calendar event. start_at/end_at are ISO 8601 datetimes with an offset; "
        f"all_day events span whole calendar days in {zone}.",
    )
    async def create_event(event: CalendarEventCreate) -> CalendarEventRead:
        user_id = kit.user_id()
        async with kit.runtime.transaction() as tx:
            created = await _calendar(tx.session, _tz(kit.runtime)).create(
                CalendarEvent(user_id=user_id, **event.model_dump())
            )
            await _schedule_google_sync(kit.runtime, tx, user_id)
        return CalendarEventRead.model_validate(created)

    @kit.tool(
        Scope.PLANNER_WRITE,
        "Update a calendar event. Only the fields present in `changes` are modified. Events "
        "generated from tasks or habits are edited through their task or habit.",
    )
    async def update_event(event_id: Id, changes: CalendarEventUpdate) -> CalendarEventRead:
        values = changes.model_dump(exclude_unset=True)
        reject_nulls(values, "title", "start_at", "end_at", "all_day")
        user_id = kit.user_id()
        async with kit.runtime.transaction() as tx:
            event = await _calendar(tx.session, _tz(kit.runtime)).update(user_id, event_id, values)
            await _schedule_google_sync(kit.runtime, tx, user_id)
        return CalendarEventRead.model_validate(event)

    @kit.tool(Scope.PLANNER_WRITE, "Delete a calendar event.", destructive=True)
    async def delete_event(event_id: Id) -> Deleted:
        user_id = kit.user_id()
        async with kit.runtime.transaction() as tx:
            await _calendar(tx.session, _tz(kit.runtime)).delete(user_id, event_id)
            await _schedule_google_sync(kit.runtime, tx, user_id)
        return Deleted(id=event_id)

    # Tasks -------------------------------------------------------------------------------

    @kit.tool(
        Scope.PLANNER_READ,
        "List tasks, optionally filtered by status and by due date range (YYYY-MM-DD).",
    )
    async def list_tasks(
        status: TaskStatus | None = None,
        due_from: date | None = None,
        due_to: date | None = None,
    ) -> list[TaskRead]:
        async with kit.runtime.transaction() as tx:
            tasks = await _tasks(tx.session).list_filtered(kit.user_id(), status, due_from, due_to)
        return [TaskRead.model_validate(t) for t in tasks]

    @kit.tool(
        Scope.PLANNER_WRITE,
        "Create a task. due_date is a day (YYYY-MM-DD); scheduled_start/scheduled_end are "
        "ISO 8601 datetimes with an offset and put the task on the calendar.",
    )
    async def create_task(task: TaskCreate) -> TaskRead:
        user_id = kit.user_id()
        async with kit.runtime.transaction() as tx:
            created = await _tasks(tx.session).create(Task(user_id=user_id, **task.model_dump()))
            await _schedule_google_sync(kit.runtime, tx, user_id)
        return TaskRead.model_validate(created)

    @kit.tool(
        Scope.PLANNER_WRITE, "Update a task. Only the fields present in `changes` are modified."
    )
    async def update_task(task_id: Id, changes: TaskUpdate) -> TaskRead:
        values = changes.model_dump(exclude_unset=True)
        reject_nulls(values, "title", "status", "priority")
        user_id = kit.user_id()
        async with kit.runtime.transaction() as tx:
            task = await _tasks(tx.session).update(user_id, task_id, values)
            await _schedule_google_sync(kit.runtime, tx, user_id)
        return TaskRead.model_validate(task)

    @kit.tool(Scope.PLANNER_WRITE, "Mark a task as done.")
    async def complete_task(task_id: Id) -> TaskRead:
        user_id = kit.user_id()
        async with kit.runtime.transaction() as tx:
            task = await _tasks(tx.session).complete(user_id, task_id)
            await _schedule_google_sync(kit.runtime, tx, user_id)
        return TaskRead.model_validate(task)

    @kit.tool(Scope.PLANNER_WRITE, "Reopen a done or cancelled task (back to todo).")
    async def reopen_task(task_id: Id) -> TaskRead:
        user_id = kit.user_id()
        async with kit.runtime.transaction() as tx:
            task = await _tasks(tx.session).reopen(user_id, task_id)
            await _schedule_google_sync(kit.runtime, tx, user_id)
        return TaskRead.model_validate(task)

    # Resolutions -------------------------------------------------------------------------

    @kit.tool(
        Scope.PLANNER_READ,
        "List the user's New Year's resolutions, of one year or of all of them (latest first), "
        "with their status and progress.",
    )
    async def list_resolutions(year: ResolutionYear | None = None) -> list[ResolutionRead]:
        async with kit.runtime.transaction() as tx:
            resolutions = await _resolutions(tx.session).list_all(kit.user_id(), year)
        return [ResolutionRead.model_validate(r) for r in resolutions]

    @kit.tool(
        Scope.PLANNER_WRITE,
        "Create a New Year's resolution for a year. target_value and unit are optional and make "
        "it measurable (e.g. 12 books); a unit requires a target_value.",
    )
    async def create_resolution(resolution: ResolutionCreate) -> ResolutionRead:
        async with kit.runtime.transaction() as tx:
            created = await _resolutions(tx.session).create(
                Resolution(user_id=kit.user_id(), **resolution.model_dump())
            )
        return ResolutionRead.model_validate(created)

    @kit.tool(
        Scope.PLANNER_WRITE,
        "Update a resolution: progress (current_value is the new total, not an increment), status "
        "(active, achieved or dropped) or details. Only the fields present in `changes` are "
        "modified. Raising current_value to the target marks it as achieved.",
    )
    async def update_resolution(resolution_id: Id, changes: ResolutionUpdate) -> ResolutionRead:
        values = changes.model_dump(exclude_unset=True)
        reject_nulls(values, "year", "title", "status", "current_value")
        async with kit.runtime.transaction() as tx:
            updated = await _resolutions(tx.session).update(kit.user_id(), resolution_id, values)
        return ResolutionRead.model_validate(updated)

    # Habits ------------------------------------------------------------------------------

    @kit.tool(Scope.PLANNER_READ, "List the user's habits (archived ones only when asked).")
    async def list_habits(include_archived: bool = False) -> list[HabitRead]:
        async with kit.runtime.transaction() as tx:
            habits = await _habits(tx.session).list_all(kit.user_id(), include_archived)
        return [HabitRead.model_validate(h) for h in habits]

    @kit.tool(
        Scope.PLANNER_WRITE,
        f"Check in a habit for a day (YYYY-MM-DD), replacing that day's existing log. {local_days}",
    )
    async def log_habit(
        habit_id: Id,
        day: date,
        count: Annotated[int, Field(ge=1, description="Count achieved that day")] = 1,
        note: str | None = None,
    ) -> HabitLogRead:
        async with kit.runtime.transaction() as tx:
            log = await _tracking(tx.session, _tz(kit.runtime)).log(
                kit.user_id(), habit_id, day, count, note
            )
        return HabitLogRead.model_validate(log)

    @kit.tool(
        Scope.PLANNER_WRITE, "Remove a habit's check-in for a day (YYYY-MM-DD).", destructive=True
    )
    async def unlog_habit(habit_id: Id, day: date) -> HabitLogDeleted:
        async with kit.runtime.transaction() as tx:
            await _tracking(tx.session, _tz(kit.runtime)).unlog(kit.user_id(), habit_id, day)
        return HabitLogDeleted(habit_id=habit_id, day=day)

    @kit.tool(
        Scope.PLANNER_READ,
        "Habit statistics between two days: current and best streak, completed vs expected "
        f"check-ins and completion rate (0-1). {local_days}",
    )
    async def get_habit_stats(habit_id: Id, start: FromDate, end: ToDate) -> HabitStatsRead:
        async with kit.runtime.transaction() as tx:
            stats = await _tracking(tx.session, _tz(kit.runtime)).stats(
                kit.user_id(), habit_id, start, end
            )
        return HabitStatsRead.model_validate(stats)
