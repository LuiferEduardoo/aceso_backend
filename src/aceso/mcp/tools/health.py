"""Health tools (read only): daily summaries, time-series samples and sleep."""

from datetime import date
from typing import Annotated

from pydantic import AwareDatetime, Field

from aceso.health.api.schemas import DailySummaryRead, HealthSampleRead, SleepSessionRead
from aceso.health.application.queries import HealthQueries
from aceso.health.domain.entities import HealthSource, SampleMetric
from aceso.health.infrastructure.repository import SqlAlchemyHealthRepository
from aceso.identity.domain.api_keys import Scope
from aceso.mcp.toolkit import ScopedToolkit

FromDate = Annotated[date, Field(description="First day, inclusive (YYYY-MM-DD)")]
ToDate = Annotated[date, Field(description="Last day, inclusive (YYYY-MM-DD); max 366 days")]
Source = Annotated[
    HealthSource | None, Field(description="Only data from this source (default: all)")
]


def register(kit: ScopedToolkit) -> None:
    @kit.tool(
        Scope.HEALTH_READ,
        "Daily health summaries (steps, distance in meters, active/total calories, active "
        "minutes, resting/avg/max heart rate in bpm, average stress 0-100) between two days.",
    )
    async def get_daily_summaries(
        start: FromDate, end: ToDate, source: Source = None
    ) -> list[DailySummaryRead]:
        async with kit.runtime.transaction() as tx:
            items = await HealthQueries(SqlAlchemyHealthRepository(tx.session)).daily_summaries(
                kit.user_id(), start, end, source
            )
        return [DailySummaryRead.model_validate(i) for i in items]

    @kit.tool(
        Scope.HEALTH_READ,
        "Time-series samples of one metric (heart_rate in bpm, stress 0-100, spo2 %, "
        "respiration in breaths/min, body_battery 0-100). `start`/`end` are ISO 8601 "
        "datetimes with an offset; the range must be at most 31 days.",
    )
    async def get_samples(
        metric: SampleMetric,
        start: AwareDatetime,
        end: AwareDatetime,
        source: Source = None,
    ) -> list[HealthSampleRead]:
        async with kit.runtime.transaction() as tx:
            items = await HealthQueries(SqlAlchemyHealthRepository(tx.session)).samples(
                kit.user_id(), metric, start, end, source
            )
        return [HealthSampleRead.model_validate(i) for i in items]

    @kit.tool(
        Scope.HEALTH_READ,
        "Sleep sessions that started between two days (UTC days), with stage durations in "
        "seconds and a 0-100 score.",
    )
    async def get_sleep(
        start: FromDate, end: ToDate, source: Source = None
    ) -> list[SleepSessionRead]:
        async with kit.runtime.transaction() as tx:
            items = await HealthQueries(SqlAlchemyHealthRepository(tx.session)).sleep_sessions(
                kit.user_id(), start, end, source
            )
        return [SleepSessionRead.model_validate(i) for i in items]
