"""Per-user Google sync lock backed by PostgreSQL session-level advisory locks."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

logger = logging.getLogger(__name__)

# First key of the two-int advisory lock: scopes these locks to the Google sync.
GOOGLE_SYNC_LOCK_NAMESPACE = 0x6753_594E  # "gSYN"
_INT4 = 2**32


def _int4(value: int) -> int:
    """Fold any integer into PostgreSQL's signed int4 range (ids past 2^31 may share a key)."""
    folded = value % _INT4
    return folded - _INT4 if folded >= 2**31 else folded


class PostgresAdvisorySyncLock:
    """`pg_try_advisory_lock(namespace, user_id)` on a dedicated connection.

    Session-level (not transaction-level) because a sync commits several times; the
    connection is held for the whole run, so the lock lives exactly as long as the
    run. Advisory locks are server-wide, so this also excludes runs in other replicas.
    If the process dies, PostgreSQL drops the connection and the lock with it.
    """

    def __init__(self, engine: AsyncEngine, namespace: int = GOOGLE_SYNC_LOCK_NAMESPACE) -> None:
        self._engine = engine
        self._namespace = _int4(namespace)

    @asynccontextmanager
    async def hold(self, user_id: int) -> AsyncIterator[bool]:
        params = {"ns": self._namespace, "key": _int4(user_id)}
        async with self._engine.connect() as conn:
            acquired = bool(
                await conn.scalar(text("SELECT pg_try_advisory_lock(:ns, :key)"), params)
            )
            await conn.commit()  # Do not sit idle in a transaction while the sync runs.
            try:
                yield acquired
            finally:
                if acquired:
                    await self._release(conn, params)

    @staticmethod
    async def _release(conn: AsyncConnection, params: dict[str, int]) -> None:
        released = False
        try:
            released = bool(await conn.scalar(text("SELECT pg_advisory_unlock(:ns, :key)"), params))
            await conn.commit()
        finally:
            if not released:
                # Never hand a connection that may still hold the lock back to the pool.
                logger.warning("Google sync lock not released cleanly; dropping connection")
                await conn.invalidate()
