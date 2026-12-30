from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query, Response, status

from aceso.gym.api.deps import CatalogImageServiceDep, CatalogServiceDep, ExercisePresenterDep
from aceso.gym.api.schemas import (
    CatalogAdd,
    CatalogEntryRead,
    CatalogSearchRead,
    ExerciseRead,
)
from aceso.gym.application.catalog import DEFAULT_CATALOG_LIMIT, MAX_CATALOG_LIMIT
from aceso.gym.domain.catalog import CatalogFilters, CatalogImageKind
from aceso.gym.domain.entities import Equipment, ExerciseType, MuscleGroup
from aceso.identity.api.deps import CurrentUserIdDep, require_module_scope
from aceso.identity.domain.api_keys import ScopeModule
from aceso.shared.domain.errors import NotFoundError

router = APIRouter(
    prefix="/gym/catalog",
    tags=["gym"],
    dependencies=[require_module_scope(ScopeModule.GYM)],
)
# Public on purpose: openly licensed pictures, the same for everyone, shown with <img> tags,
# which cannot send the access token. Nothing here depends on a user.
images_router = APIRouter(prefix="/gym/catalog", tags=["gym"])

CatalogId = Annotated[str, Path(min_length=1, max_length=100)]

ONE_YEAR_S = 365 * 24 * 60 * 60


@router.get("", summary="Search the exercise catalog")
async def search_catalog(
    user_id: CurrentUserIdDep,
    service: CatalogServiceDep,
    q: Annotated[
        str | None,
        Query(max_length=100, description="Words of the Spanish or English name, in any order."),
    ] = None,
    muscle_group: MuscleGroup | None = None,
    equipment: Equipment | None = None,
    exercise_type: ExerciseType | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_CATALOG_LIMIT)] = DEFAULT_CATALOG_LIMIT,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CatalogSearchRead:
    filters = CatalogFilters(q, muscle_group, equipment, exercise_type)
    matches = await service.search(user_id, filters, limit=limit, offset=offset)
    return CatalogSearchRead.from_matches(matches)


@router.get("/{catalog_id}")
async def get_catalog_exercise(
    catalog_id: CatalogId, user_id: CurrentUserIdDep, service: CatalogServiceDep
) -> CatalogEntryRead:
    return CatalogEntryRead.from_match(await service.get(user_id, catalog_id))


@router.post(
    "/{catalog_id}/add",
    status_code=status.HTTP_201_CREATED,
    summary="Create one of the user's exercises from a catalog entry",
)
async def add_catalog_exercise(
    catalog_id: CatalogId,
    user_id: CurrentUserIdDep,
    service: CatalogServiceDep,
    presenter: ExercisePresenterDep,
    payload: CatalogAdd | None = None,
) -> ExerciseRead:
    exercise = await service.add(user_id, catalog_id, payload.name if payload else None)
    return await presenter.one(exercise)


@images_router.get(
    "/{catalog_id}/images/{version}/{kind}.webp",
    response_class=Response,
    responses={200: {"content": {"image/webp": {}}}, 404: {"description": "Not available"}},
)
async def get_catalog_image(
    catalog_id: CatalogId, version: str, kind: CatalogImageKind, service: CatalogImageServiceDep
) -> Response:
    try:
        content = await service.read(catalog_id, version, kind)
    except NotFoundError as exc:
        # It may be imported later, so proxies and browsers must not remember the miss.
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, exc.message, headers={"Cache-Control": "no-store"}
        ) from exc
    return Response(
        content=content,
        media_type="image/webp",
        headers={
            "Cache-Control": f"public, max-age={ONE_YEAR_S}, immutable",
            "X-Content-Type-Options": "nosniff",
        },
    )
