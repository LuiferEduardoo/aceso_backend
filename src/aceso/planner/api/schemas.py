from datetime import date, datetime, time
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from aceso.planner.application.agenda import AgendaDay
from aceso.planner.application.habit_stats import StreakUnit
from aceso.planner.domain.entities import (
    DEFAULT_TIMEZONE,
    EventSource,
    HabitFrequency,
    ResolutionStatus,
    TaskPriority,
    TaskStatus,
)
from aceso.shared.api.schemas import Weekday

ResolutionYear = Annotated[int, Field(ge=2000, le=2100)]


class HabitCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = None
    frequency: HabitFrequency = HabitFrequency.DAILY
    weekdays: list[Weekday] = Field(default=[], description="Required for 'weekdays'")
    times_per_week: int | None = Field(
        default=None, ge=1, le=7, description="Required for 'times_per_week'"
    )
    target_count: int = Field(default=1, ge=1, description="Count needed to complete a day")
    unit: str | None = None
    start_date: date
    time_of_day: time | None = None
    duration_min: int | None = Field(default=None, gt=0)
    timezone: str = Field(default=DEFAULT_TIMEZONE, description="IANA zone used for time_of_day")
    sync_to_calendar: bool = False


class HabitUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = None
    frequency: HabitFrequency | None = None
    weekdays: list[Weekday] | None = None
    times_per_week: int | None = Field(default=None, ge=1, le=7)
    target_count: int | None = Field(default=None, ge=1)
    unit: str | None = None
    start_date: date | None = None
    time_of_day: time | None = None
    duration_min: int | None = Field(default=None, gt=0)
    timezone: str | None = None
    sync_to_calendar: bool | None = None


class HabitRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None
    frequency: HabitFrequency
    weekdays: list[int]
    times_per_week: int | None
    target_count: int
    unit: str | None
    start_date: date
    time_of_day: time | None
    duration_min: int | None
    timezone: str
    sync_to_calendar: bool
    archived_at: datetime | None
    created_at: datetime


class HabitLogIn(BaseModel):
    count: int = Field(default=1, ge=1)
    note: str | None = None


class HabitLogRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    habit_id: int
    day: date
    count: int
    note: str | None


class HabitStatsRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    streak_unit: StreakUnit
    current_streak: int
    best_streak: int
    completed: int
    expected: int
    completion_rate: float


class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    notes: str | None = None
    status: TaskStatus = TaskStatus.TODO
    priority: TaskPriority = TaskPriority.MEDIUM
    due_date: date | None = None
    scheduled_start: AwareDatetime | None = None
    scheduled_end: AwareDatetime | None = None


class TaskUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    notes: str | None = None
    status: TaskStatus | None = None
    priority: TaskPriority | None = None
    due_date: date | None = None
    scheduled_start: AwareDatetime | None = None
    scheduled_end: AwareDatetime | None = None


class TaskRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    notes: str | None
    status: TaskStatus
    priority: TaskPriority
    due_date: date | None
    scheduled_start: datetime | None
    scheduled_end: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ResolutionCreate(BaseModel):
    year: ResolutionYear
    title: str = Field(min_length=1, max_length=200)
    notes: str | None = None
    target_value: float | None = Field(
        default=None, gt=0, allow_inf_nan=False, description="Measurable goal, e.g. 12 books."
    )
    unit: str | None = Field(
        default=None, min_length=1, max_length=30, description="Requires a target_value."
    )


class ResolutionUpdate(BaseModel):
    year: ResolutionYear | None = None
    title: str | None = Field(default=None, min_length=1, max_length=200)
    notes: str | None = None
    status: ResolutionStatus | None = None
    target_value: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    current_value: float | None = Field(
        default=None,
        ge=0,
        allow_inf_nan=False,
        description="Progress so far. Raising it to the target achieves an active resolution, "
        "unless `status` is sent too.",
    )
    unit: str | None = Field(default=None, min_length=1, max_length=30)


class ResolutionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    year: int
    title: str
    notes: str | None
    status: ResolutionStatus
    target_value: float | None
    current_value: float
    unit: str | None
    achieved_at: datetime | None
    created_at: datetime
    updated_at: datetime


class CalendarEventCreate(BaseModel):
    title: str = Field(min_length=1, max_length=1000)
    description: str | None = None
    location: str | None = None
    start_at: AwareDatetime
    end_at: AwareDatetime
    all_day: bool = Field(
        default=False,
        description="Spans whole calendar days in the planner timezone (America/Bogota)",
    )


class CalendarEventUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=1000)
    description: str | None = None
    location: str | None = None
    start_at: AwareDatetime | None = None
    end_at: AwareDatetime | None = None
    all_day: bool | None = None


class CalendarEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    description: str | None
    location: str | None
    start_at: datetime
    end_at: datetime
    all_day: bool
    source: EventSource
    task_id: int | None
    habit_id: int | None
    google_event_id: str | None
    sync_pending: bool
    created_at: datetime
    updated_at: datetime


class AgendaHabitRead(BaseModel):
    habit_id: int
    name: str
    time_of_day: time | None
    duration_min: int | None
    target_count: int
    count: int
    completed: bool


class AgendaDayRead(BaseModel):
    date: date
    events: list[CalendarEventRead]
    tasks: list[TaskRead]
    habits: list[AgendaHabitRead]

    @classmethod
    def from_day(cls, day: AgendaDay) -> "AgendaDayRead":
        return cls(
            date=day.day,
            events=[CalendarEventRead.model_validate(e) for e in day.events],
            tasks=[TaskRead.model_validate(t) for t in day.tasks],
            habits=[
                AgendaHabitRead(
                    habit_id=o.habit.id or 0,
                    name=o.habit.name,
                    time_of_day=o.habit.time_of_day,
                    duration_min=o.habit.duration_min,
                    target_count=o.habit.target_count,
                    count=o.count,
                    completed=o.completed,
                )
                for o in day.habits
            ],
        )


class AuthorizationUrl(BaseModel):
    authorization_url: str


class GoogleStatusRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    connected: bool = Field(description="Whether the user has Google credentials stored")
    calendar_id: str | None = Field(description="Calendar the planner syncs with")
    last_synced_at: datetime | None = Field(description="When the last successful sync ran")
    needs_reconnect: bool = Field(
        description="Google rejected the stored consent; automatic syncs are paused until "
        "the user connects Google again",
    )
    last_sync_error: str | None = Field(
        description="Why the last sync failed; null after a successful sync"
    )


class GoogleCalendarRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    summary: str
    primary: bool
    access_role: str
    writable: bool


class GoogleCalendarSelect(BaseModel):
    calendar_id: str = Field(min_length=1)


class GoogleCalendarLinkRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    calendar_id: str
    last_synced_at: datetime | None


class GoogleSyncResultRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    pulled: int = Field(description="Remote changes applied locally")
    pushed: int = Field(description="Local events created or updated in Google")
    deleted: int = Field(description="Local deletions applied in Google")
