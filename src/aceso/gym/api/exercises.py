from datetime import date
from typing import Annotated

from fastapi import APIRouter, File, Path, Query, Response, UploadFile, status

from aceso.gym.api.deps import ExercisePresenterDep, ExerciseServiceDep, WorkoutSessionServiceDep
from aceso.gym.api.schemas import (
    ExerciseCreate,
    ExerciseHistoryEntryRead,
    ExerciseRead,
    ExerciseUpdate,
)
from aceso.gym.application.sessions import DEFAULT_HISTORY_LIMIT, MAX_HISTORY_LIMIT
from aceso.gym.domain.entities import Exercise
from aceso.identity.api.deps import CurrentUserIdDep, require_module_scope
from aceso.identity.domain.api_keys import ScopeModule
from aceso.shared.api.deps import SettingsDep
from aceso.shared.domain.errors import InvalidOperationError

router = APIRouter(
    prefix="/gym/exercises",
    tags=["gym"],
    dependencies=[require_module_scope(ScopeModule.GYM)],
)

ExerciseId = Annotated[int, Path(ge=1)]

NON_NULLABLE_FIELDS = ("name", "muscle_group", "secondary_muscles", "equipment", "exercise_type")


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_exercise(
    payload: ExerciseCreate,
    user_id: CurrentUserIdDep,
    service: ExerciseServiceDep,
    presenter: ExercisePresenterDep,
) -> ExerciseRead:
    exercise = await service.create(Exercise(user_id=user_id, **payload.model_dump()))
    return await presenter.one(exercise)


@router.get("")
async def list_exercises(
    user_id: CurrentUserIdDep,
    service: ExerciseServiceDep,
    presenter: ExercisePresenterDep,
) -> list[ExerciseRead]:
    return await presenter.many(await service.list_all(user_id))


@router.get("/{exercise_id}")
async def get_exercise(
    exercise_id: ExerciseId,
    user_id: CurrentUserIdDep,
    service: ExerciseServiceDep,
    presenter: ExercisePresenterDep,
) -> ExerciseRead:
    return await presenter.one(await service.get(user_id, exercise_id))


@router.get(
    "/{exercise_id}/history",
    summary="Completed sets (weights, intervals...) per session, newest first",
)
async def get_exercise_history(
    exercise_id: ExerciseId,
    user_id: CurrentUserIdDep,
    service: WorkoutSessionServiceDep,
    start: Annotated[date | None, Query(alias="from")] = None,
    end: Annotated[date | None, Query(alias="to")] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_HISTORY_LIMIT)] = DEFAULT_HISTORY_LIMIT,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[ExerciseHistoryEntryRead]:
    entries = await service.exercise_history(
        user_id, exercise_id, start=start, end=end, limit=limit, offset=offset
    )
    return [ExerciseHistoryEntryRead.model_validate(e) for e in entries]


@router.patch("/{exercise_id}")
async def update_exercise(
    exercise_id: ExerciseId,
    payload: ExerciseUpdate,
    user_id: CurrentUserIdDep,
    service: ExerciseServiceDep,
    presenter: ExercisePresenterDep,
) -> ExerciseRead:
    changes = payload.model_dump(exclude_unset=True)
    for field in NON_NULLABLE_FIELDS:
        if field in changes and changes[field] is None:
            raise InvalidOperationError(f"{field} cannot be null")
    return await presenter.one(await service.update(user_id, exercise_id, changes))


@router.delete("/{exercise_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_exercise(
    exercise_id: ExerciseId, user_id: CurrentUserIdDep, service: ExerciseServiceDep
) -> None:
    await service.delete(user_id, exercise_id)


@router.put("/{exercise_id}/photo")
async def upload_exercise_photo(
    exercise_id: ExerciseId,
    photo: Annotated[UploadFile, File()],
    user_id: CurrentUserIdDep,
    service: ExerciseServiceDep,
    presenter: ExercisePresenterDep,
    settings: SettingsDep,
) -> ExerciseRead:
    content = await photo.read(settings.max_upload_bytes + 1)
    if len(content) > settings.max_upload_bytes:
        raise InvalidOperationError("Photo is too large")
    exercise = await service.set_photo(user_id, exercise_id, photo.content_type, content)
    return await presenter.one(exercise)


@router.get("/{exercise_id}/photo", response_class=Response)
async def get_exercise_photo(
    exercise_id: ExerciseId, user_id: CurrentUserIdDep, service: ExerciseServiceDep
) -> Response:
    content, media_type = await service.get_photo(user_id, exercise_id)
    return Response(content=content, media_type=media_type)


@router.delete("/{exercise_id}/photo")
async def delete_exercise_photo(
    exercise_id: ExerciseId,
    user_id: CurrentUserIdDep,
    service: ExerciseServiceDep,
    presenter: ExercisePresenterDep,
) -> ExerciseRead:
    return await presenter.one(await service.remove_photo(user_id, exercise_id))
