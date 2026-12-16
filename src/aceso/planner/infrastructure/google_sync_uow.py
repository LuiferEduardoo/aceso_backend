"""SQLAlchemy unit of work for the Google sync: one session, committed at checkpoints."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aceso.planner.infrastructure.event_repository import SqlAlchemyCalendarEventRepository
from aceso.planner.infrastructure.google_link_repository import (
    SqlAlchemyGoogleCalendarLinkRepository,
)
from aceso.planner.infrastructure.habit_repository import SqlAlchemyHabitRepository
from aceso.planner.infrastructure.task_repository import SqlAlchemyTaskRepository
from aceso.shared.infrastructure.credentials import SqlAlchemyCredentialStore
from aceso.shared.infrastructure.crypto import FernetCipher


class SqlAlchemyGoogleSyncUnitOfWork:
    def __init__(self, session: AsyncSession, cipher: FernetCipher) -> None:
        self._session = session
        self.links = SqlAlchemyGoogleCalendarLinkRepository(session)
        self.events = SqlAlchemyCalendarEventRepository(session)
        self.tasks = SqlAlchemyTaskRepository(session)
        self.habits = SqlAlchemyHabitRepository(session)
        self.credentials = SqlAlchemyCredentialStore(session, cipher)

    async def commit(self) -> None:
        await self._session.commit()

    async def rollback(self) -> None:
        await self._session.rollback()


class SqlAlchemyGoogleSyncUnitOfWorkFactory:
    """Opens a fresh session per unit of work; uncommitted work is rolled back on exit."""

    def __init__(
        self, sessionmaker: async_sessionmaker[AsyncSession], cipher: FernetCipher
    ) -> None:
        self._sessionmaker = sessionmaker
        self._cipher = cipher

    @asynccontextmanager
    async def __call__(self) -> AsyncIterator[SqlAlchemyGoogleSyncUnitOfWork]:
        async with self._sessionmaker() as session:
            # Closing the session rolls back whatever was not committed.
            yield SqlAlchemyGoogleSyncUnitOfWork(session, cipher=self._cipher)
