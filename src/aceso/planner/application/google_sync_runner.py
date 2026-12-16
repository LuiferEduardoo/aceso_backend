"""Runs Google syncs safely: one at a time per user, durable progress, failure tracking."""

import logging
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager, suppress
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo

from aceso.planner.application.google_sync import GoogleSyncResult, SyncGoogleCalendar
from aceso.planner.application.ranges import DEFAULT_TZ
from aceso.planner.domain.errors import (
    GoogleNotConnectedError,
    GoogleReauthorizationRequiredError,
)
from aceso.planner.domain.ports import GoogleCalendarGateway, GoogleSyncUnitOfWork, SyncLock
from aceso.shared.domain.errors import ConflictError, DomainError

logger = logging.getLogger(__name__)

UnitOfWorkFactory = Callable[[], AbstractAsyncContextManager[GoogleSyncUnitOfWork]]

UNEXPECTED_ERROR = "Unexpected error while syncing with Google"


def _utcnow() -> datetime:
    return datetime.now(UTC)


class SyncOutcome(StrEnum):
    SYNCED = "synced"
    FAILED = "failed"
    BUSY = "busy"  # Another sync for this user holds the lock.
    NOT_LINKED = "not_linked"
    NEEDS_RECONNECT = "needs_reconnect"
    BACKING_OFF = "backing_off"


def requires_reconnect(exc: BaseException) -> bool:
    """Errors only the user can fix by connecting Google again."""
    return isinstance(exc, GoogleReauthorizationRequiredError | GoogleNotConnectedError)


def _describe(exc: Exception) -> str:
    # Only domain messages are meant for users; anything else may leak internals.
    return exc.message if isinstance(exc, DomainError) else UNEXPECTED_ERROR


class RunGoogleSync:
    """The single entry point for every sync (manual, periodic and write-triggered).

    Each run holds the user's `SyncLock` and works in its own unit of work, committed
    after the pull and after every pushed event. A failure rolls back only the step in
    progress, then is recorded on the link (auth failures flag `needs_reconnect`).
    """

    def __init__(
        self,
        lock: SyncLock,
        unit_of_work: UnitOfWorkFactory,
        gateway: GoogleCalendarGateway,
        retry_interval: timedelta,
        clock: Callable[[], datetime] = _utcnow,
        tz: ZoneInfo = DEFAULT_TZ,
    ) -> None:
        self._lock = lock
        self._unit_of_work = unit_of_work
        self._gateway = gateway
        self._retry_interval = retry_interval
        self._clock = clock
        self._tz = tz

    async def execute(self, user_id: int) -> GoogleSyncResult:
        """Manual sync: raises ConflictError when one is already running, else any sync error."""
        async with self._lock.hold(user_id) as acquired:
            if not acquired:
                raise ConflictError("A sync is already running")
            async with self._unit_of_work() as uow:
                if await uow.links.get(user_id) is None:
                    raise GoogleNotConnectedError("Google account is not connected")
                return await self._sync(uow, user_id)

    async def try_execute(self, user_id: int) -> SyncOutcome:
        """Automatic sync: skips busy, unlinked, reconnect-pending or backing-off users.

        Never raises (except on cancellation): failures are recorded and logged.
        """
        try:
            async with self._lock.hold(user_id) as acquired:
                if not acquired:
                    return SyncOutcome.BUSY
                async with self._unit_of_work() as uow:
                    link = await uow.links.get(user_id)
                    if link is None:
                        return SyncOutcome.NOT_LINKED
                    if link.needs_reconnect:
                        return SyncOutcome.NEEDS_RECONNECT
                    if not link.due_for_auto_sync(self._clock(), self._retry_interval):
                        return SyncOutcome.BACKING_OFF
                    try:
                        await self._sync(uow, user_id)
                    except Exception as exc:
                        logger.warning(
                            "Google sync failed for user %s: %s", user_id, type(exc).__name__
                        )
                        return SyncOutcome.FAILED
                    return SyncOutcome.SYNCED
        except Exception:
            logger.exception("Google sync crashed for user %s", user_id)
            return SyncOutcome.FAILED

    async def _sync(self, uow: GoogleSyncUnitOfWork, user_id: int) -> GoogleSyncResult:
        use_case = SyncGoogleCalendar(
            self._gateway,
            uow.credentials,
            uow.links,
            uow.events,
            uow.tasks,
            uow.habits,
            clock=self._clock,
            tz=self._tz,
            checkpoint=uow.commit,
        )
        try:
            return await use_case.execute(user_id)
        except Exception as exc:
            await self._record_failure(uow, user_id, exc)
            raise

    async def _record_failure(
        self, uow: GoogleSyncUnitOfWork, user_id: int, exc: Exception
    ) -> None:
        try:
            await uow.rollback()  # Drop only the step that failed; checkpoints stay.
            link = await uow.links.get(user_id)
            if link is None:
                return  # Disconnected meanwhile: nothing to report on.
            link.record_failure(
                self._clock(), _describe(exc), needs_reconnect=requires_reconnect(exc)
            )
            await uow.links.save(link)
            await uow.commit()
        except Exception:
            # Never hide the sync error behind a bookkeeping one.
            logger.exception("Could not record the Google sync failure of user %s", user_id)
            with suppress(Exception):
                await uow.rollback()


class SyncDueGoogleCalendars:
    """One periodic tick: sync, one after another, every linked user that is due."""

    def __init__(
        self,
        runner: RunGoogleSync,
        unit_of_work: UnitOfWorkFactory,
        interval: timedelta,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self._runner = runner
        self._unit_of_work = unit_of_work
        self._interval = interval
        self._clock = clock

    async def execute(self) -> dict[int, SyncOutcome]:
        async with self._unit_of_work() as uow:
            links = await uow.links.list_all()
        now = self._clock()
        due = [link.user_id for link in links if link.due_for_auto_sync(now, self._interval)]
        outcomes: dict[int, SyncOutcome] = {}
        for user_id in due:
            try:
                outcomes[user_id] = await self._runner.try_execute(user_id)
            except Exception:
                # try_execute already swallows errors; this guards the loop regardless.
                logger.exception("Google sync crashed for user %s", user_id)
                outcomes[user_id] = SyncOutcome.FAILED
        return outcomes
