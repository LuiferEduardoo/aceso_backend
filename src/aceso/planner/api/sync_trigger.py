from collections.abc import Callable
from typing import Any, Protocol

from aceso.planner.application.google_sync_runner import RunGoogleSync
from aceso.planner.domain.ports import GoogleCalendarLinkRepository


class TaskScheduler(Protocol):
    """Runs work after the caller's transaction commits (FastAPI `BackgroundTasks` fits)."""

    def add_task(self, func: Callable[..., Any], *args: Any) -> None: ...


class GoogleSyncTrigger:
    """Schedules a Google sync for after the response of a planner write.

    REST passes the request's `BackgroundTasks`; other inbound adapters (e.g. MCP tools)
    pass any `TaskScheduler` that runs the task once their own transaction has committed.

    Background tasks run after the response is sent, and the request session
    (`scope="function"`) commits before that, so the sync sees the committed rows.
    If a sync for the user is already running, the new one is skipped (advisory lock)
    and the change waits for the next periodic run.
    """

    def __init__(
        self,
        background_tasks: TaskScheduler,
        links: GoogleCalendarLinkRepository,
        runner: Callable[[], RunGoogleSync],
        enabled: bool,
    ) -> None:
        self._background_tasks = background_tasks
        self._links = links
        self._runner = runner
        self._enabled = enabled

    async def schedule(self, user_id: int) -> None:
        if not self._enabled:
            return
        link = await self._links.get(user_id)
        if link is None or link.needs_reconnect:
            return
        self._background_tasks.add_task(self._runner().try_execute, user_id)
