"""RunGoogleSync / SyncDueGoogleCalendars / PeriodicJob with fakes (no database)."""

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from aceso.planner.application.google import CompleteGoogleAuthorization
from aceso.planner.application.google_sync_runner import (
    UNEXPECTED_ERROR,
    RunGoogleSync,
    SyncDueGoogleCalendars,
    SyncOutcome,
)
from aceso.planner.domain.entities import CalendarEvent, GoogleCalendarLink
from aceso.planner.domain.errors import GoogleRateLimitedError, GoogleReauthorizationRequiredError
from aceso.planner.infrastructure.google_calendar import GoogleCalendarClient
from aceso.planner.infrastructure.google_sync_job import PeriodicJob
from aceso.shared.domain.credentials import IntegrationProvider
from aceso.shared.domain.errors import ConflictError, IntegrationError, NotFoundError
from tests.planner.fakes import FakeGoogleSyncUnitOfWork, FakeStates, FakeSyncLock
from tests.planner.google_mock import FakeGoogleCalendarApi, timed
from tests.planner.sync_harness import NOW, Harness

INTERVAL = timedelta(minutes=5)
PROVIDER = IntegrationProvider.GOOGLE
START = datetime(2026, 10, 12, 9, tzinfo=UTC)

Failure = Callable[[httpx.Request], httpx.Response | None]


def _is_insert(request: httpx.Request) -> bool:
    return request.method == "POST" and request.url.path.endswith("/events")


class Setup:
    """Harness fakes + fake lock/unit of work, with failures injectable per request."""

    def __init__(self) -> None:
        self.api = FakeGoogleCalendarApi()
        self.h = Harness(self.api)
        self.lock = FakeSyncLock()
        self.uow = FakeGoogleSyncUnitOfWork(
            self.h.links, self.h.events, self.h.tasks, self.h.habits, self.h.credentials
        )
        self.now = NOW
        self.failure: Failure = lambda _: None
        self.runner = self.make_runner()

    def make_runner(self) -> RunGoogleSync:
        def handle(request: httpx.Request) -> httpx.Response:
            injected = self.failure(request)
            if injected is not None:
                self.api.requests.append(request)
                return injected
            return self.api.handle(request)

        self.client = GoogleCalendarClient(
            "cid", "secret", "http://cb", transport=httpx.MockTransport(handle)
        )
        return RunGoogleSync(self.lock, self.uow, self.client, INTERVAL, clock=lambda: self.now)

    async def add_pending(self, title: str) -> CalendarEvent:
        return await self.h.events.add(
            CalendarEvent(
                user_id=1,
                title=title,
                start_at=START,
                end_at=START + timedelta(hours=1),
                sync_pending=True,
            )
        )

    def link(self) -> GoogleCalendarLink:
        return self.h.links.links[1]


@pytest.fixture
async def s() -> Setup:
    setup = Setup()
    await setup.h.connect()
    return setup


async def test_progress_is_checkpointed_so_a_push_failure_keeps_earlier_work(s: Setup) -> None:
    s.api.add_remote("r1", **timed("2026-10-12T12:00:00Z", "2026-10-12T13:00:00Z"))
    first = await s.add_pending("First")
    await s.add_pending("Second")
    inserts = 0

    def fail_second_insert(request: httpx.Request) -> httpx.Response | None:
        nonlocal inserts
        if _is_insert(request):
            inserts += 1
            if inserts == 2:
                return httpx.Response(500, json={"error": {"code": 500}})
        return None

    s.failure = fail_second_insert
    with pytest.raises(IntegrationError):
        await s.runner.execute(1)

    # Pull + first push were committed before the failure; only the failing step rolled back.
    link = s.link()
    assert link.sync_token is not None
    assert s.h.by_google_id("r1").title == "r1"
    assert s.h.events.events[first.id].google_event_id == "g1"  # type: ignore[index]
    assert not s.h.events.events[first.id].sync_pending  # type: ignore[index]
    assert [e.title for e in await s.h.events.list_pending(1)] == ["Second"]
    assert link.last_synced_at is None
    assert (link.consecutive_failures, link.last_sync_error) == (1, "Google error (500)")
    assert link.needs_reconnect is False
    assert s.lock.busy == set()

    # The next run only pushes what is left: nothing is created twice in Google.
    s.failure = lambda _: None
    result = await s.runner.execute(1)
    assert (result.pushed, result.pulled) == (1, 0)
    assert sorted(e["summary"] for e in s.api.live().values()) == ["First", "Second", "r1"]
    link = s.link()
    assert link.last_synced_at == NOW
    assert (link.consecutive_failures, link.last_sync_error, link.last_sync_failed_at) == (
        0,
        None,
        None,
    )


async def test_checkpoints_after_the_pull_and_after_each_push(s: Setup) -> None:
    await s.add_pending("A")
    await s.add_pending("B")
    await s.runner.execute(1)
    # 1 after the pull, 1 per pushed event, 1 after recording success.
    assert s.uow.commits == 4


async def test_auth_errors_flag_needs_reconnect_until_the_user_reconnects(s: Setup) -> None:
    s.failure = lambda r: httpx.Response(401, json={"error": {"code": 401}})
    with pytest.raises(GoogleReauthorizationRequiredError):
        await s.runner.execute(1)
    link = s.link()
    assert link.needs_reconnect is True
    assert link.last_sync_error == "Google rejected the request; connect again"

    # Automatic syncs skip the user without calling Google.
    calls = len(s.api.requests)
    assert await s.runner.try_execute(1) == SyncOutcome.NEEDS_RECONNECT
    assert len(s.api.requests) == calls

    # Connecting again clears the flag and the failure history...
    s.failure = lambda _: None
    await CompleteGoogleAuthorization(s.client, FakeStates(), s.h.credentials, s.h.links).execute(
        "code", "state-1", None
    )
    link = s.link()
    assert (link.needs_reconnect, link.consecutive_failures, link.last_sync_error) == (
        False,
        0,
        None,
    )
    # ...so the automatic sync picks the user up right away.
    assert await s.runner.try_execute(1) == SyncOutcome.SYNCED


async def test_missing_refresh_token_requires_reconnect(s: Setup) -> None:
    payload = await s.h.credentials.get(1, PROVIDER)
    assert payload is not None
    s.h.credentials.data[(1, PROVIDER)] = {
        **payload,
        "refresh_token": None,
        "expires_at": (NOW - timedelta(minutes=1)).isoformat(),
    }
    assert await s.runner.try_execute(1) == SyncOutcome.FAILED
    assert s.link().needs_reconnect is True


async def test_success_resets_previous_failures(s: Setup) -> None:
    link = s.link()
    link.record_failure(NOW - timedelta(hours=1), "Google error (503)", needs_reconnect=False)
    await s.h.links.save(link)
    assert await s.runner.try_execute(1) == SyncOutcome.SYNCED
    link = s.link()
    assert (link.consecutive_failures, link.last_sync_error, link.last_synced_at) == (0, None, NOW)


async def test_transient_errors_count_up_and_back_off(s: Setup) -> None:
    s.failure = lambda r: httpx.Response(503, json={"error": {"code": 503}})
    assert await s.runner.try_execute(1) == SyncOutcome.FAILED
    link = s.link()
    assert (link.consecutive_failures, link.last_sync_failed_at) == (1, NOW)
    assert link.needs_reconnect is False

    # Within the backoff window the automatic sync does not even try.
    calls = len(s.api.requests)
    s.now = NOW + INTERVAL - timedelta(seconds=1)
    assert await s.runner.try_execute(1) == SyncOutcome.BACKING_OFF
    assert len(s.api.requests) == calls

    s.now = NOW + INTERVAL
    assert await s.runner.try_execute(1) == SyncOutcome.FAILED
    assert s.link().consecutive_failures == 2
    # The manual sync ignores the backoff (the user asked for it) and still records failures.
    with pytest.raises(IntegrationError):
        await s.runner.execute(1)
    assert s.link().consecutive_failures == 3


async def test_rate_limit_stops_the_run_without_retrying(s: Setup) -> None:
    await s.add_pending("A")
    await s.add_pending("B")
    s.failure = lambda r: (
        httpx.Response(429, json={"error": {"code": 429}}) if _is_insert(r) else None
    )
    with pytest.raises(GoogleRateLimitedError):
        await s.runner.execute(1)
    assert sum(1 for r in s.api.requests if _is_insert(r)) == 1
    assert s.link().needs_reconnect is False


async def test_a_403_rate_limit_is_not_mistaken_for_revoked_consent(s: Setup) -> None:
    body = {"error": {"code": 403, "errors": [{"reason": "rateLimitExceeded"}]}}
    s.failure = lambda r: httpx.Response(403, json=body)
    with pytest.raises(GoogleRateLimitedError):
        await s.runner.execute(1)
    assert s.link().needs_reconnect is False


async def test_unexpected_errors_are_recorded_without_internals(s: Setup) -> None:
    def boom(_: httpx.Request) -> httpx.Response:
        raise RuntimeError("secret internals")

    s.failure = boom
    assert await s.runner.try_execute(1) == SyncOutcome.FAILED
    assert s.link().last_sync_error == UNEXPECTED_ERROR


async def test_busy_lock_skips_background_and_conflicts_manual(s: Setup) -> None:
    s.lock.busy.add(1)
    assert await s.runner.try_execute(1) == SyncOutcome.BUSY
    with pytest.raises(ConflictError, match="already running"):
        await s.runner.execute(1)
    assert s.api.requests == []


async def test_unlinked_user(s: Setup) -> None:
    assert await s.runner.try_execute(2) == SyncOutcome.NOT_LINKED
    with pytest.raises(NotFoundError):
        await s.runner.execute(2)


def test_backoff_doubles_per_failure_up_to_six_hours() -> None:
    link = GoogleCalendarLink(user_id=1)
    assert link.next_auto_sync_at(INTERVAL) is None
    assert link.due_for_auto_sync(NOW, INTERVAL)

    expected = {1: 5, 2: 10, 3: 20, 4: 40, 7: 320, 8: 360, 50: 360}
    for failures, minutes in expected.items():
        link.consecutive_failures, link.last_sync_failed_at = failures, NOW
        retry_at = NOW + timedelta(minutes=minutes)
        assert link.next_auto_sync_at(INTERVAL) == retry_at, failures
        assert not link.due_for_auto_sync(retry_at - timedelta(seconds=1), INTERVAL)
        assert link.due_for_auto_sync(retry_at, INTERVAL)

    link.needs_reconnect = True
    assert not link.due_for_auto_sync(NOW + timedelta(days=1), INTERVAL)


class ScriptedRunner:
    def __init__(self, crash_for: set[int]) -> None:
        self.crash_for = crash_for
        self.calls: list[int] = []

    async def try_execute(self, user_id: int) -> SyncOutcome:
        self.calls.append(user_id)
        if user_id in self.crash_for:
            raise RuntimeError("boom")
        return SyncOutcome.SYNCED


async def test_periodic_tick_syncs_due_users_and_survives_a_failing_one(s: Setup) -> None:
    for user_id in (2, 3, 4, 5):
        await s.h.links.save(GoogleCalendarLink(user_id=user_id))
    reconnect = GoogleCalendarLink(user_id=4, needs_reconnect=True)
    await s.h.links.save(reconnect)
    backing_off = GoogleCalendarLink(user_id=5)
    backing_off.record_failure(NOW, "Google error (503)", needs_reconnect=False)
    await s.h.links.save(backing_off)
    runner = ScriptedRunner(crash_for={2})

    tick = SyncDueGoogleCalendars(runner, s.uow, INTERVAL, clock=lambda: NOW)  # type: ignore[arg-type]
    outcomes = await tick.execute()

    assert runner.calls == [1, 2, 3]
    assert outcomes == {1: SyncOutcome.SYNCED, 2: SyncOutcome.FAILED, 3: SyncOutcome.SYNCED}


async def test_periodic_tick_with_real_runner_syncs_everyone_due(s: Setup) -> None:
    await s.add_pending("A")
    tick = SyncDueGoogleCalendars(s.runner, s.uow, INTERVAL, clock=lambda: NOW)
    assert await tick.execute() == {1: SyncOutcome.SYNCED}
    assert [e["summary"] for e in s.api.live().values()] == ["A"]


async def test_periodic_job_survives_failing_runs_and_stops_cleanly() -> None:
    ticks = 0
    sleeps: list[float] = []

    async def tick() -> None:
        nonlocal ticks
        ticks += 1
        if ticks <= 2:
            raise RuntimeError("database down")

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        await asyncio.sleep(0)

    job = PeriodicJob("test-job", tick, interval_seconds=60, initial_delay_seconds=7, sleep=sleep)
    job.start()
    for _ in range(100):
        if ticks >= 4:
            break
        await asyncio.sleep(0)
    await job.stop()

    assert ticks >= 4
    assert sleeps[0] == 7
    assert all(54 <= s <= 66 for s in sleeps[1:])  # interval +-10% jitter
    await job.stop()  # Stopping twice is harmless.
