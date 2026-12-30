"""Exercises as the API shows them: the user's data plus the images of the linked entry."""

from collections.abc import Iterable

from aceso.gym.api.schemas import ExerciseRead
from aceso.gym.domain.entities import Exercise
from aceso.gym.domain.ports import ExerciseCatalog


class ExercisePresenter:
    def __init__(self, catalog: ExerciseCatalog) -> None:
        self._catalog = catalog

    async def one(self, exercise: Exercise) -> ExerciseRead:
        entry = await self._catalog.get(exercise.catalog_id) if exercise.catalog_id else None
        return ExerciseRead.from_entity(exercise, entry)

    async def many(self, exercises: Iterable[Exercise]) -> list[ExerciseRead]:
        return [await self.one(exercise) for exercise in exercises]
