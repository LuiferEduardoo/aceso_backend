from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query, status

from aceso.identity.api.deps import CurrentUserIdDep, require_module_scope
from aceso.identity.domain.api_keys import ScopeModule
from aceso.planner.api.common import ResourceId, reject_nulls
from aceso.planner.api.deps import AgendaDep, CalendarServiceDep, GoogleSyncTriggerDep
from aceso.planner.api.schemas import (
    AgendaDayRead,
    CalendarEventCreate,
    CalendarEventRead,
    CalendarEventUpdate,
)
from aceso.planner.domain.entities import CalendarEvent

events_router = APIRouter(
    prefix="/planner/events",
    tags=["planner"],
    dependencies=[require_module_scope(ScopeModule.PLANNER)],
)
agenda_router = APIRouter(
    prefix="/planner/agenda",
    tags=["planner"],
    dependencies=[require_module_scope(ScopeModule.PLANNER)],
)

FromDate = Annotated[date, Query(alias="from")]
ToDate = Annotated[date, Query(alias="to")]


@events_router.post("", status_code=status.HTTP_201_CREATED)
async def create_event(
    payload: CalendarEventCreate,
    user_id: CurrentUserIdDep,
    service: CalendarServiceDep,
    google_sync: GoogleSyncTriggerDep,
) -> CalendarEventRead:
    event = await service.create(CalendarEvent(user_id=user_id, **payload.model_dump()))
    await google_sync.schedule(user_id)
    return CalendarEventRead.model_validate(event)


@events_router.get("", summary="Events overlapping the local days from..to")
async def list_events(
    start: FromDate, end: ToDate, user_id: CurrentUserIdDep, service: CalendarServiceDep
) -> list[CalendarEventRead]:
    events = await service.between(user_id, start, end)
    return [CalendarEventRead.model_validate(e) for e in events]


@events_router.get("/{event_id}")
async def get_event(
    event_id: ResourceId, user_id: CurrentUserIdDep, service: CalendarServiceDep
) -> CalendarEventRead:
    return CalendarEventRead.model_validate(await service.get(user_id, event_id))


@events_router.patch("/{event_id}")
async def update_event(
    event_id: ResourceId,
    payload: CalendarEventUpdate,
    user_id: CurrentUserIdDep,
    service: CalendarServiceDep,
    google_sync: GoogleSyncTriggerDep,
) -> CalendarEventRead:
    changes = payload.model_dump(exclude_unset=True)
    reject_nulls(changes, "title", "start_at", "end_at", "all_day")
    event = await service.update(user_id, event_id, changes)
    await google_sync.schedule(user_id)
    return CalendarEventRead.model_validate(event)


@events_router.delete("/{event_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_event(
    event_id: ResourceId,
    user_id: CurrentUserIdDep,
    service: CalendarServiceDep,
    google_sync: GoogleSyncTriggerDep,
) -> None:
    await service.delete(user_id, event_id)
    await google_sync.schedule(user_id)


@agenda_router.get("", summary="Per-day events, due/scheduled tasks and habits (local days)")
async def agenda(
    start: FromDate, end: ToDate, user_id: CurrentUserIdDep, agenda: AgendaDep
) -> list[AgendaDayRead]:
    return [AgendaDayRead.from_day(day) for day in await agenda.between(user_id, start, end)]
