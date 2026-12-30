from contextlib import AbstractAsyncContextManager
from datetime import date, datetime
from typing import Protocol

from aceso.planner.domain.entities import (
    CalendarEvent,
    EventDraft,
    GoogleCalendar,
    GoogleCalendarLink,
    Habit,
    HabitLog,
    OAuthTokens,
    RemoteEvent,
    RemoteEventPage,
    Resolution,
    Task,
    TaskStatus,
)
from aceso.shared.domain.credentials import CredentialStore


class HabitRepository(Protocol):
    async def add(self, habit: Habit) -> Habit: ...

    async def get(self, user_id: int, habit_id: int) -> Habit | None: ...

    async def list_all(self, user_id: int, include_archived: bool) -> list[Habit]: ...

    async def update(self, habit: Habit) -> Habit: ...

    async def delete(self, habit: Habit) -> None: ...

    async def upsert_log(self, log: HabitLog) -> HabitLog:
        """Insert or replace the log for (habit_id, day)."""
        ...

    async def delete_log(self, habit_id: int, day: date) -> bool:
        """Return True when a log existed."""
        ...

    async def list_logs(
        self, habit_id: int, start: date | None = None, end: date | None = None
    ) -> list[HabitLog]:
        """Logs ordered by day; `start`/`end` are inclusive bounds."""
        ...

    async def list_user_logs(self, user_id: int, start: date, end: date) -> list[HabitLog]: ...


class TaskRepository(Protocol):
    async def add(self, task: Task) -> Task: ...

    async def get(self, user_id: int, task_id: int) -> Task | None: ...

    async def list_filtered(
        self,
        user_id: int,
        status: TaskStatus | None = None,
        due_from: date | None = None,
        due_to: date | None = None,
    ) -> list[Task]: ...

    async def list_between(
        self, user_id: int, start: date, end: date, start_at: datetime, end_at: datetime
    ) -> list[Task]:
        """Tasks due within [start, end] or scheduled overlapping [start_at, end_at)."""
        ...

    async def update(self, task: Task) -> Task: ...

    async def delete(self, task: Task) -> None: ...


class ResolutionRepository(Protocol):
    async def add(self, resolution: Resolution) -> Resolution: ...

    async def get(self, user_id: int, resolution_id: int) -> Resolution | None: ...

    async def list_all(self, user_id: int, year: int | None = None) -> list[Resolution]:
        """Latest year first, then in creation order."""
        ...

    async def update(self, resolution: Resolution) -> Resolution: ...

    async def delete(self, resolution: Resolution) -> None: ...


class CalendarEventRepository(Protocol):
    async def add(self, event: CalendarEvent) -> CalendarEvent: ...

    async def get(self, user_id: int, event_id: int) -> CalendarEvent | None:
        """A live (not deleted) event."""
        ...

    async def get_by_task(self, user_id: int, task_id: int) -> CalendarEvent | None: ...

    async def list_range(self, user_id: int, start: datetime, end: datetime) -> list[CalendarEvent]:
        """Live events overlapping [start, end), ordered by start."""
        ...

    async def update(self, event: CalendarEvent) -> CalendarEvent: ...

    async def delete(self, event: CalendarEvent) -> None:
        """Remove the row for good."""
        ...

    async def get_by_habit(self, user_id: int, habit_id: int) -> CalendarEvent | None: ...

    async def list_pending(self, user_id: int) -> list[CalendarEvent]:
        """Events (and tombstones) with local changes Google has not seen yet."""
        ...

    async def get_by_google_id(self, user_id: int, google_event_id: str) -> CalendarEvent | None:
        """Live event or tombstone carrying that Google id."""
        ...

    async def list_synced_between(
        self, user_id: int, start: datetime, end: datetime
    ) -> list[CalendarEvent]:
        """Live, already-synced (not pending) non-habit events starting in [start, end)."""
        ...

    async def habit_google_ids(self, user_id: int) -> set[str]:
        """Google ids of the recurring events that mirror habits."""
        ...

    async def reset_sync(self, user_id: int) -> None:
        """Forget Google state: drop Google-sourced events and tombstones, re-queue the rest."""
        ...


class GoogleCalendarLinkRepository(Protocol):
    async def get(self, user_id: int) -> GoogleCalendarLink | None: ...

    async def save(self, link: GoogleCalendarLink) -> GoogleCalendarLink:
        """Insert or update the user's single link."""
        ...

    async def delete(self, user_id: int) -> None: ...

    async def list_all(self) -> list[GoogleCalendarLink]:
        """Every user's link (used by the periodic sync to find who to sync)."""
        ...


class GoogleCalendarGateway(Protocol):
    def authorization_url(self, state: str) -> str: ...

    async def exchange_code(self, code: str) -> OAuthTokens: ...

    async def refresh(self, refresh_token: str) -> OAuthTokens: ...

    async def list_calendars(self, access_token: str) -> list[GoogleCalendar]: ...

    async def list_events(
        self,
        access_token: str,
        calendar_id: str,
        *,
        sync_token: str | None = None,
        time_min: datetime | None = None,
        time_max: datetime | None = None,
        page_token: str | None = None,
    ) -> RemoteEventPage:
        """Raises SyncTokenExpiredError when Google invalidates `sync_token` (410)."""
        ...

    async def insert_event(
        self, access_token: str, calendar_id: str, draft: EventDraft
    ) -> RemoteEvent: ...

    async def patch_event(
        self, access_token: str, calendar_id: str, event_id: str, draft: EventDraft
    ) -> RemoteEvent:
        """Raises RemoteEventMissingError when the event is gone."""
        ...

    async def delete_event(self, access_token: str, calendar_id: str, event_id: str) -> None:
        """Deleting an event that is already gone is not an error."""
        ...


class OAuthStateSigner(Protocol):
    """Binds an OAuth `state` to a user so the unauthenticated callback knows who it is."""

    def issue(self, user_id: int) -> str: ...

    def verify(self, state: str) -> int: ...


class SyncLock(Protocol):
    """Per-user mutual exclusion for Google syncs, valid across processes and replicas."""

    def hold(self, user_id: int) -> AbstractAsyncContextManager[bool]:
        """Try to take the user's lock without waiting; yields whether it was acquired.

        The lock is released when the context exits (also on errors and cancellation).
        """
        ...


class GoogleSyncUnitOfWork(Protocol):
    """Repositories sharing one transaction whose progress the sync can checkpoint."""

    links: GoogleCalendarLinkRepository
    events: CalendarEventRepository
    tasks: TaskRepository
    habits: HabitRepository
    credentials: CredentialStore

    async def commit(self) -> None:
        """Persist everything done so far; later work runs in a new transaction."""
        ...

    async def rollback(self) -> None:
        """Discard everything since the last commit."""
        ...
