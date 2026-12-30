"""What MCP tools need from the app: sessions, settings and post-commit background work."""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from functools import partial
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aceso.gym.api.deps import get_exercise_catalog, get_image_downloader
from aceso.gym.domain.ports import ExerciseCatalog, ImageDownloader
from aceso.planner.api.deps import get_google_gateway
from aceso.planner.domain.ports import GoogleCalendarGateway
from aceso.planner.infrastructure.google_sync_job import google_gateway
from aceso.shared.api.deps import get_file_storage
from aceso.shared.config import Settings, get_settings
from aceso.shared.domain.storage import FileStorage
from aceso.shared.infrastructure.db import get_sessionmaker

logger = logging.getLogger(__name__)

Overrides = Mapping[Callable[..., Any], Callable[..., Any]]


@dataclass
class ToolTransaction:
    """One tool call's database transaction plus the work to run once it has committed.

    `add_task` makes it a `TaskScheduler`, so REST helpers such as `GoogleSyncTrigger`
    work unchanged: the tasks run only after a successful commit, never on rollback.
    """

    session: AsyncSession
    after_commit: list[Callable[[], Awaitable[object]]] = field(default_factory=list)

    def add_task(self, func: Callable[..., Awaitable[object]], *args: Any) -> None:
        self.after_commit.append(partial(func, *args))


class McpRuntime:
    """Resolves the app's providers outside FastAPI's request DI.

    Zero-argument `app.dependency_overrides` entries for the same providers are honoured,
    so tests (and any other override) configure REST and MCP in one place.
    """

    def __init__(self, overrides: Overrides | None = None) -> None:
        self._overrides: Overrides = overrides if overrides is not None else {}
        self._background: set[asyncio.Task[object]] = set()

    def _provide[T](self, provider: Callable[..., T], default: Callable[[], T]) -> T:
        override = self._overrides.get(provider)
        return override() if override is not None else default()

    def sessionmaker(self) -> async_sessionmaker[AsyncSession]:
        return self._provide(get_sessionmaker, get_sessionmaker)

    def settings(self) -> Settings:
        return self._provide(get_settings, get_settings)

    def google_gateway(self) -> GoogleCalendarGateway:
        return self._provide(get_google_gateway, lambda: google_gateway(self.settings()))

    def file_storage(self) -> FileStorage:
        return self._provide(get_file_storage, lambda: get_file_storage(self.settings()))

    def image_downloader(self) -> ImageDownloader:
        return self._provide(get_image_downloader, get_image_downloader)

    def exercise_catalog(self) -> ExerciseCatalog:
        return self._provide(get_exercise_catalog, get_exercise_catalog)

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[ToolTransaction]:
        """Own session per tool call: commit on success, rollback on error."""
        async with self.sessionmaker()() as session:
            tx = ToolTransaction(session)
            try:
                yield tx
                await session.commit()
            except BaseException:
                await session.rollback()
                raise
        for job in tx.after_commit:
            self._spawn(job)

    def _spawn(self, job: Callable[[], Awaitable[object]]) -> None:
        async def run() -> object:
            return await job()

        task: asyncio.Task[object] = asyncio.create_task(run())
        self._background.add(task)
        task.add_done_callback(self._forget)

    def _forget(self, task: asyncio.Task[object]) -> None:
        self._background.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logger.error("MCP background task failed", exc_info=task.exception())

    async def wait_for_background_tasks(self) -> None:
        """Wait for post-commit work scheduled so far (tests, graceful shutdown)."""
        while self._background:
            await asyncio.gather(*self._background, return_exceptions=True)

    async def cancel_background_tasks(self) -> None:
        tasks = list(self._background)
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError, Exception):
                await task
