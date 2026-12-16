"""Automatic Google sync against the test database: lock, durable checkpoints, API wiring."""

from datetime import UTC, datetime

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from aceso.planner.api.deps import get_google_gateway
from aceso.planner.application.google_sync_runner import SyncOutcome
from aceso.planner.domain.entities import GoogleCalendarLink
from aceso.planner.infrastructure.event_repository import SqlAlchemyCalendarEventRepository
from aceso.planner.infrastructure.google_calendar import GoogleCalendarClient
from aceso.planner.infrastructure.google_link_repository import (
    SqlAlchemyGoogleCalendarLinkRepository,
)
from aceso.planner.infrastructure.google_sync_job import build_google_sync_runner
from aceso.planner.infrastructure.models import GoogleCalendarLinkModel
from aceso.planner.infrastructure.sync_lock import PostgresAdvisorySyncLock
from aceso.shared.config import get_settings
from tests.conftest import register_and_login
from tests.planner.google_mock import FakeGoogleCalendarApi
from tests.planner.test_google_api import connect_google, use_fake_google

EVENT = {
    "title": "Physio",
    "start_at": "2026-10-12T09:00:00Z",
    "end_at": "2026-10-12T10:00:00Z",
}


async def _linked_user_id(sessionmaker: async_sessionmaker[AsyncSession]) -> int:
    async with sessionmaker() as session:
        user_id = await session.scalar(select(GoogleCalendarLinkModel.user_id))
    assert user_id is not None
    return user_id


def _enable_automatic_sync(app: FastAPI) -> None:
    enabled = get_settings().model_copy(update={"google_sync_enabled": True})
    app.dependency_overrides[get_settings] = lambda: enabled


async def test_advisory_lock_excludes_concurrent_runs_for_the_same_user(
    engine: AsyncEngine,
) -> None:
    first, second = PostgresAdvisorySyncLock(engine), PostgresAdvisorySyncLock(engine)
    async with first.hold(1) as acquired:
        assert acquired
        # A different connection (as another replica would have) cannot take it...
        async with second.hold(1) as again:
            assert not again
        # ...but other users are independent.
        async with second.hold(2) as other_user:
            assert other_user
    async with second.hold(1) as after_release:
        assert after_release


async def test_lock_is_released_when_the_run_fails(engine: AsyncEngine) -> None:
    lock = PostgresAdvisorySyncLock(engine)
    with pytest.raises(RuntimeError):
        async with lock.hold(1) as acquired:
            assert acquired
            raise RuntimeError("sync failed")
    async with lock.hold(1) as acquired:
        assert acquired


async def test_link_failure_columns_round_trip(
    sessionmaker: async_sessionmaker[AsyncSession], auth_client: AsyncClient, app: FastAPI
) -> None:
    use_fake_google(app, FakeGoogleCalendarApi())
    await connect_google(auth_client)
    user_id = await _linked_user_id(sessionmaker)

    async with sessionmaker() as session:
        repo = SqlAlchemyGoogleCalendarLinkRepository(session)
        link = await repo.get(user_id)
        assert link is not None
        assert (link.consecutive_failures, link.needs_reconnect) == (0, False)
        link.record_failure(datetime.now(UTC), "boom", needs_reconnect=True)
        await repo.save(link)
        await session.commit()

    async with sessionmaker() as session:
        [stored] = await SqlAlchemyGoogleCalendarLinkRepository(session).list_all()
    assert (stored.last_sync_error, stored.consecutive_failures, stored.needs_reconnect) == (
        "boom",
        1,
        True,
    )
    assert stored.last_sync_failed_at is not None

    async with sessionmaker() as session:
        with pytest.raises(IntegrityError):
            await session.execute(
                text("UPDATE google_calendar_links SET consecutive_failures = -1")
            )


async def test_failed_push_keeps_committed_progress_in_the_database(
    sessionmaker: async_sessionmaker[AsyncSession], auth_client: AsyncClient, app: FastAPI
) -> None:
    api = FakeGoogleCalendarApi()
    use_fake_google(app, api)
    await connect_google(auth_client)
    for title in ("First", "Second"):
        response = await auth_client.post("/planner/events", json={**EVENT, "title": title})
        assert response.status_code == 201, response.text
    user_id = await _linked_user_id(sessionmaker)
    inserts = 0

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal inserts
        if request.method == "POST" and request.url.path.endswith("/events"):
            inserts += 1
            if inserts == 2:
                return httpx.Response(503, json={"error": {"code": 503}})
        return api.handle(request)

    gateway = GoogleCalendarClient(
        "cid", "secret", "http://cb", transport=httpx.MockTransport(handle)
    )
    runner = build_google_sync_runner(get_settings(), sessionmaker, gateway)
    assert await runner.try_execute(user_id) == SyncOutcome.FAILED

    async with sessionmaker() as session:
        link = await SqlAlchemyGoogleCalendarLinkRepository(session).get(user_id)
        pending = await SqlAlchemyCalendarEventRepository(session).list_pending(user_id)
    assert link is not None
    assert link.sync_token is not None  # The pull was committed.
    assert [e.title for e in pending] == ["Second"]  # The first push was committed.
    assert (link.consecutive_failures, link.last_sync_error) == (1, "Google error (503)")

    # The manual endpoint reports the failure in the status.
    status = (await auth_client.get("/planner/google/status")).json()
    assert status["last_sync_error"] == "Google error (503)"
    assert status["needs_reconnect"] is False

    response = await auth_client.post("/planner/google/sync")
    assert response.status_code == 200, response.text
    assert response.json()["pushed"] == 1
    assert sorted(e["summary"] for e in api.live().values()) == ["First", "Second"]
    assert (await auth_client.get("/planner/google/status")).json()["last_sync_error"] is None


async def test_manual_sync_conflicts_while_another_one_runs(
    engine: AsyncEngine,
    sessionmaker: async_sessionmaker[AsyncSession],
    auth_client: AsyncClient,
    app: FastAPI,
) -> None:
    use_fake_google(app, FakeGoogleCalendarApi())
    await connect_google(auth_client)
    user_id = await _linked_user_id(sessionmaker)

    async with PostgresAdvisorySyncLock(engine).hold(user_id) as acquired:
        assert acquired
        response = await auth_client.post("/planner/google/sync")
        assert response.status_code == 409
        assert response.json() == {"detail": "A sync is already running"}
    assert (await auth_client.post("/planner/google/sync")).status_code == 200


async def test_revoked_consent_shows_needs_reconnect_until_connecting_again(
    auth_client: AsyncClient, app: FastAPI
) -> None:
    api = FakeGoogleCalendarApi()
    use_fake_google(app, api)
    await connect_google(auth_client)

    def revoked(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"code": 401}})

    app.dependency_overrides[get_google_gateway] = lambda: GoogleCalendarClient(
        "cid", "secret", "http://test/cb", transport=httpx.MockTransport(revoked)
    )
    assert (await auth_client.post("/planner/google/sync")).status_code == 422
    status = (await auth_client.get("/planner/google/status")).json()
    assert status["needs_reconnect"] is True
    assert status["last_sync_error"] == "Google rejected the request; connect again"

    use_fake_google(app, api)
    await connect_google(auth_client)
    status = (await auth_client.get("/planner/google/status")).json()
    assert (status["needs_reconnect"], status["last_sync_error"]) == (False, None)


async def test_writes_schedule_a_background_sync_only_when_linked(
    sessionmaker: async_sessionmaker[AsyncSession], auth_client: AsyncClient, app: FastAPI
) -> None:
    api = FakeGoogleCalendarApi()
    use_fake_google(app, api)
    _enable_automatic_sync(app)

    # Not linked: nothing is scheduled, Google is never called.
    response = await auth_client.post("/planner/events", json=EVENT)
    assert response.status_code == 201, response.text
    assert api.requests == []

    await connect_google(auth_client)
    # Linked: the background task (run after the response) pushes the committed changes.
    response = await auth_client.post("/planner/events", json={**EVENT, "title": "Dentist"})
    assert response.status_code == 201, response.text
    assert sorted(e["summary"] for e in api.live().values()) == ["Dentist", "Physio"]

    response = await auth_client.post(
        "/planner/tasks",
        json={
            "title": "Write report",
            "scheduled_start": "2026-10-13T09:00:00Z",
            "scheduled_end": "2026-10-13T10:00:00Z",
        },
    )
    assert response.status_code == 201, response.text
    assert "Write report" in {e["summary"] for e in api.live().values()}

    # Another user's writes never sync this user's calendar.
    other = await register_and_login(auth_client, "other@example.com")
    calls = len(api.requests)
    response = await auth_client.post("/planner/events", json=EVENT, headers=other)
    assert response.status_code == 201
    assert len(api.requests) == calls


async def test_writes_do_not_sync_users_that_must_reconnect(
    sessionmaker: async_sessionmaker[AsyncSession], auth_client: AsyncClient, app: FastAPI
) -> None:
    api = FakeGoogleCalendarApi()
    use_fake_google(app, api)
    _enable_automatic_sync(app)
    await connect_google(auth_client)
    user_id = await _linked_user_id(sessionmaker)
    async with sessionmaker() as session:
        repo = SqlAlchemyGoogleCalendarLinkRepository(session)
        await repo.save(GoogleCalendarLink(user_id=user_id, needs_reconnect=True))
        await session.commit()

    calls = len(api.requests)
    response = await auth_client.post("/planner/events", json=EVENT)
    assert response.status_code == 201, response.text
    assert len(api.requests) == calls


async def test_writes_do_not_sync_when_automatic_sync_is_disabled(
    auth_client: AsyncClient, app: FastAPI
) -> None:
    api = FakeGoogleCalendarApi()
    use_fake_google(app, api)
    await connect_google(auth_client)
    calls = len(api.requests)
    assert (await auth_client.post("/planner/events", json=EVENT)).status_code == 201
    assert len(api.requests) == calls
