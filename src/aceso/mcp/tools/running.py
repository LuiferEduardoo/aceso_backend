"""Running tools: training plans, planned runs and (synced) activities."""

from datetime import date
from typing import Annotated

from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession

from aceso.identity.domain.api_keys import Scope
from aceso.mcp.toolkit import ScopedToolkit, reject_nulls
from aceso.running.api.schemas import (
    ActivityRead,
    PlannedRunIn,
    PlannedRunRead,
    PlannedRunUpdate,
    TrainingPlanCreate,
    TrainingPlanRead,
)
from aceso.running.application.activities import ActivityQueries
from aceso.running.application.plans import TrainingPlanService
from aceso.running.domain.entities import TrainingPlan
from aceso.running.infrastructure.activity_repository import SqlAlchemyActivityRepository
from aceso.running.infrastructure.plan_repository import SqlAlchemyTrainingPlanRepository

Id = Annotated[int, Field(ge=1)]
FromDate = Annotated[date, Field(description="First day, inclusive (YYYY-MM-DD)")]
ToDate = Annotated[date, Field(description="Last day, inclusive (YYYY-MM-DD)")]


def _plans(session: AsyncSession) -> TrainingPlanService:
    return TrainingPlanService(
        SqlAlchemyTrainingPlanRepository(session), SqlAlchemyActivityRepository(session)
    )


def register(kit: ScopedToolkit) -> None:
    @kit.tool(Scope.RUNNING_READ, "List the user's training plans with their planned runs.")
    async def list_plans() -> list[TrainingPlanRead]:
        async with kit.runtime.transaction() as tx:
            plans = await _plans(tx.session).list_all(kit.user_id())
        return [TrainingPlanRead.model_validate(p) for p in plans]

    @kit.tool(Scope.RUNNING_READ, "Get one training plan with its planned runs.")
    async def get_plan(plan_id: Id) -> TrainingPlanRead:
        async with kit.runtime.transaction() as tx:
            plan = await _plans(tx.session).get(kit.user_id(), plan_id)
        return TrainingPlanRead.model_validate(plan)

    @kit.tool(Scope.RUNNING_READ, "Planned runs of all plans scheduled between two days.")
    async def list_planned_runs(start: FromDate, end: ToDate) -> list[PlannedRunRead]:
        async with kit.runtime.transaction() as tx:
            runs = await _plans(tx.session).runs_between(kit.user_id(), start, end)
        return [PlannedRunRead.model_validate(r) for r in runs]

    @kit.tool(
        Scope.RUNNING_READ,
        "Recorded activities (e.g. synced from Strava) that started between two days (UTC). "
        "Distances in meters, times in seconds, speed in m/s, heart rate in bpm.",
    )
    async def list_activities(start: FromDate, end: ToDate) -> list[ActivityRead]:
        async with kit.runtime.transaction() as tx:
            activities = await ActivityQueries(SqlAlchemyActivityRepository(tx.session)).between(
                kit.user_id(), start, end
            )
        return [ActivityRead.model_validate(a) for a in activities]

    @kit.tool(Scope.RUNNING_READ, "Get one recorded activity by id.")
    async def get_activity(activity_id: Id) -> ActivityRead:
        async with kit.runtime.transaction() as tx:
            activity = await ActivityQueries(SqlAlchemyActivityRepository(tx.session)).get(
                kit.user_id(), activity_id
            )
        return ActivityRead.model_validate(activity)

    @kit.tool(
        Scope.RUNNING_WRITE,
        "Create a training plan (start_date..end_date) with optional planned runs. Targets: "
        "distance in meters, duration in seconds, pace in seconds per km.",
    )
    async def create_plan(plan: TrainingPlanCreate) -> TrainingPlanRead:
        async with kit.runtime.transaction() as tx:
            created = await _plans(tx.session).create(
                TrainingPlan(
                    user_id=kit.user_id(),
                    runs=[run.to_entity() for run in plan.runs],
                    **plan.model_dump(exclude={"runs"}),
                )
            )
        return TrainingPlanRead.model_validate(created)

    @kit.tool(
        Scope.RUNNING_WRITE,
        "Add a planned run to a training plan. Targets: distance in meters, duration in "
        "seconds, pace in seconds per km.",
    )
    async def add_planned_run(plan_id: Id, run: PlannedRunIn) -> PlannedRunRead:
        async with kit.runtime.transaction() as tx:
            created = await _plans(tx.session).add_run(kit.user_id(), plan_id, run.to_entity())
        return PlannedRunRead.model_validate(created)

    @kit.tool(
        Scope.RUNNING_WRITE,
        "Update a planned run. Only the fields present in `changes` are modified; set "
        "completed_activity_id to link the activity that fulfilled it (null unlinks).",
    )
    async def update_planned_run(run_id: Id, changes: PlannedRunUpdate) -> PlannedRunRead:
        values = changes.model_dump(exclude_unset=True)
        reject_nulls(values, "scheduled_date", "run_type")
        async with kit.runtime.transaction() as tx:
            run = await _plans(tx.session).update_run(kit.user_id(), run_id, values)
        return PlannedRunRead.model_validate(run)
