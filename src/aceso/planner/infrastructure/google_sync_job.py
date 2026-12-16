"""Wiring of the Google sync runner and the periodic background job that drives it."""

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import timedelta
from typing import cast
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from aceso.planner.application.google_sync_runner import (
    RunGoogleSync,
    SyncDueGoogleCalendars,
    SyncOutcome,
)
from aceso.planner.domain.ports import GoogleCalendarGateway
from aceso.planner.infrastructure.google_calendar import GoogleCalendarClient
from aceso.planner.infrastructure.google_sync_uow import SqlAlchemyGoogleSyncUnitOfWorkFactory
from aceso.planner.infrastructure.sync_lock import PostgresAdvisorySyncLock
from aceso.shared.config import Settings
from aceso.shared.infrastructure.crypto import FernetCipher

logger = logging.getLogger(__name__)

# Restarts (deploys, dev reloads) wait a bit before the first run so they never stampede.
INITIAL_DELAY_SECONDS = (15.0, 60.0)
JITTER_RATIO = 0.1

Sleep = Callable[[float], Awaitable[None]]


def google_gateway(settings: Settings) -> GoogleCalendarGateway:
    return GoogleCalendarClient(
        settings.google_client_id,
        settings.google_client_secret,
        settings.google_redirect_uri,
        timezone=settings.timezone,
    )


def build_google_sync_runner(
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    gateway: GoogleCalendarGateway | None = None,
) -> RunGoogleSync:
    engine = cast(AsyncEngine, sessionmaker.kw["bind"])
    return RunGoogleSync(
        PostgresAdvisorySyncLock(engine),
        SqlAlchemyGoogleSyncUnitOfWorkFactory(sessionmaker, FernetCipher(settings.fernet_key)),
        gateway or google_gateway(settings),
        retry_interval=timedelta(minutes=settings.google_sync_interval_minutes),
        tz=ZoneInfo(settings.timezone),
    )


class PeriodicJob:
    """Runs `tick` every `interval_seconds` (+-10% jitter) until stopped. Never dies on errors."""

    def __init__(
        self,
        name: str,
        tick: Callable[[], Awaitable[object]],
        interval_seconds: float,
        initial_delay_seconds: float,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self._name = name
        self._tick = tick
        self._interval = interval_seconds
        self._initial_delay = initial_delay_seconds
        self._sleep = sleep
        self._task: asyncio.Task[None] | None = None

    async def run_forever(self) -> None:
        await self._sleep(self._initial_delay)
        while True:
            try:
                await self._tick()
            except Exception:
                logger.exception("%s: run failed; retrying on the next interval", self._name)
            jitter = random.uniform(-JITTER_RATIO, JITTER_RATIO) * self._interval
            await self._sleep(self._interval + jitter)

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self.run_forever(), name=self._name)

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


def build_google_sync_job(
    settings: Settings, sessionmaker: async_sessionmaker[AsyncSession]
) -> PeriodicJob:
    interval = timedelta(minutes=settings.google_sync_interval_minutes)
    runner = build_google_sync_runner(settings, sessionmaker)
    use_case = SyncDueGoogleCalendars(
        runner,
        SqlAlchemyGoogleSyncUnitOfWorkFactory(sessionmaker, FernetCipher(settings.fernet_key)),
        interval,
    )

    async def tick() -> None:
        outcomes = await use_case.execute()
        if outcomes:
            counts: dict[SyncOutcome, int] = {}
            for outcome in outcomes.values():
                counts[outcome] = counts.get(outcome, 0) + 1
            logger.info("Periodic Google sync: %s", {k.value: v for k, v in counts.items()})

    return PeriodicJob(
        "google-calendar-sync",
        tick,
        interval_seconds=interval.total_seconds(),
        initial_delay_seconds=random.uniform(*INITIAL_DELAY_SECONDS),
    )
