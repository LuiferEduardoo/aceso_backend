from typing import Annotated

from fastapi import Depends

from aceso.gym.api.presenters import ExercisePresenter
from aceso.gym.application.apply_routine import ApplyRoutine
from aceso.gym.application.catalog import CatalogImageService, CatalogService
from aceso.gym.application.exercises import ExerciseService
from aceso.gym.application.routines import RoutineService
from aceso.gym.application.sessions import WorkoutSessionService
from aceso.gym.application.week_sessions import AddWeekSessions
from aceso.gym.application.weight_suggestions import WeightSuggestionService
from aceso.gym.domain.ports import ExerciseCatalog, ImageDownloader
from aceso.gym.infrastructure.catalog.memory import packaged_catalog
from aceso.gym.infrastructure.exercise_repository import SqlAlchemyExerciseRepository
from aceso.gym.infrastructure.image_downloader import HttpxImageDownloader
from aceso.gym.infrastructure.routine_repository import SqlAlchemyRoutineRepository
from aceso.gym.infrastructure.session_repository import SqlAlchemyWorkoutSessionRepository
from aceso.shared.api.deps import FileStorageDep, SessionDep


def get_exercise_catalog() -> ExerciseCatalog:
    return packaged_catalog()


ExerciseCatalogDep = Annotated[ExerciseCatalog, Depends(get_exercise_catalog)]


def get_exercise_presenter(catalog: ExerciseCatalogDep) -> ExercisePresenter:
    return ExercisePresenter(catalog)


ExercisePresenterDep = Annotated[ExercisePresenter, Depends(get_exercise_presenter)]


def get_exercise_service(
    session: SessionDep, storage: FileStorageDep, catalog: ExerciseCatalogDep
) -> ExerciseService:
    return ExerciseService(SqlAlchemyExerciseRepository(session), storage, catalog)


ExerciseServiceDep = Annotated[ExerciseService, Depends(get_exercise_service)]


def get_catalog_service(session: SessionDep, catalog: ExerciseCatalogDep) -> CatalogService:
    return CatalogService(catalog, SqlAlchemyExerciseRepository(session))


CatalogServiceDep = Annotated[CatalogService, Depends(get_catalog_service)]


def get_catalog_image_service(
    catalog: ExerciseCatalogDep, storage: FileStorageDep
) -> CatalogImageService:
    return CatalogImageService(catalog, storage)


CatalogImageServiceDep = Annotated[CatalogImageService, Depends(get_catalog_image_service)]


def get_image_downloader() -> ImageDownloader:
    return HttpxImageDownloader()


def get_routine_service(session: SessionDep) -> RoutineService:
    return RoutineService(
        SqlAlchemyRoutineRepository(session), SqlAlchemyExerciseRepository(session)
    )


RoutineServiceDep = Annotated[RoutineService, Depends(get_routine_service)]


def get_workout_session_service(session: SessionDep) -> WorkoutSessionService:
    return WorkoutSessionService(
        SqlAlchemyWorkoutSessionRepository(session), SqlAlchemyExerciseRepository(session)
    )


WorkoutSessionServiceDep = Annotated[WorkoutSessionService, Depends(get_workout_session_service)]


def get_apply_routine(session: SessionDep) -> ApplyRoutine:
    return ApplyRoutine(
        SqlAlchemyRoutineRepository(session), SqlAlchemyWorkoutSessionRepository(session)
    )


ApplyRoutineDep = Annotated[ApplyRoutine, Depends(get_apply_routine)]


def get_add_week_sessions(session: SessionDep) -> AddWeekSessions:
    return AddWeekSessions(
        SqlAlchemyRoutineRepository(session), SqlAlchemyWorkoutSessionRepository(session)
    )


AddWeekSessionsDep = Annotated[AddWeekSessions, Depends(get_add_week_sessions)]


def get_weight_suggestion_service(session: SessionDep) -> WeightSuggestionService:
    return WeightSuggestionService(
        SqlAlchemyWorkoutSessionRepository(session),
        SqlAlchemyRoutineRepository(session),
        SqlAlchemyExerciseRepository(session),
    )


WeightSuggestionServiceDep = Annotated[
    WeightSuggestionService, Depends(get_weight_suggestion_service)
]
