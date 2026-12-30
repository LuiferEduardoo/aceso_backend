from typing import Annotated

from fastapi import APIRouter, Query, status

from aceso.identity.api.deps import CurrentUserIdDep, require_module_scope
from aceso.identity.domain.api_keys import ScopeModule
from aceso.planner.api.common import ResourceId, reject_nulls
from aceso.planner.api.deps import ResolutionServiceDep
from aceso.planner.api.schemas import (
    ResolutionCreate,
    ResolutionRead,
    ResolutionUpdate,
    ResolutionYear,
)
from aceso.planner.domain.entities import Resolution

router = APIRouter(
    prefix="/planner/resolutions",
    tags=["planner"],
    dependencies=[require_module_scope(ScopeModule.PLANNER)],
)


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_resolution(
    payload: ResolutionCreate, user_id: CurrentUserIdDep, service: ResolutionServiceDep
) -> ResolutionRead:
    resolution = await service.create(Resolution(user_id=user_id, **payload.model_dump()))
    return ResolutionRead.model_validate(resolution)


@router.get("", summary="Resolutions of a year, or of every year (latest first)")
async def list_resolutions(
    user_id: CurrentUserIdDep,
    service: ResolutionServiceDep,
    year: Annotated[ResolutionYear | None, Query()] = None,
) -> list[ResolutionRead]:
    return [ResolutionRead.model_validate(r) for r in await service.list_all(user_id, year)]


@router.get("/{resolution_id}")
async def get_resolution(
    resolution_id: ResourceId, user_id: CurrentUserIdDep, service: ResolutionServiceDep
) -> ResolutionRead:
    return ResolutionRead.model_validate(await service.get(user_id, resolution_id))


@router.patch("/{resolution_id}")
async def update_resolution(
    resolution_id: ResourceId,
    payload: ResolutionUpdate,
    user_id: CurrentUserIdDep,
    service: ResolutionServiceDep,
) -> ResolutionRead:
    changes = payload.model_dump(exclude_unset=True)
    reject_nulls(changes, "year", "title", "status", "current_value")
    return ResolutionRead.model_validate(await service.update(user_id, resolution_id, changes))


@router.delete("/{resolution_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_resolution(
    resolution_id: ResourceId, user_id: CurrentUserIdDep, service: ResolutionServiceDep
) -> None:
    await service.delete(user_id, resolution_id)
