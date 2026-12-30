from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from aceso.gym.domain.entities import Equipment, Exercise, ExerciseType, MuscleGroup
from aceso.gym.infrastructure.models import ExerciseModel
from aceso.shared.domain.errors import ConflictError


def _to_entity(model: ExerciseModel) -> Exercise:
    return Exercise(
        id=model.id,
        user_id=model.user_id,
        name=model.name,
        muscle_group=MuscleGroup(model.muscle_group),
        secondary_muscles=[MuscleGroup(m) for m in model.secondary_muscles],
        equipment=Equipment(model.equipment),
        exercise_type=ExerciseType(model.exercise_type),
        instructions=model.instructions,
        photo_key=model.photo_key,
        catalog_id=model.catalog_id,
        working_weight_kg=model.working_weight_kg,
        created_at=model.created_at,
    )


class SqlAlchemyExerciseRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, exercise: Exercise) -> Exercise:
        model = ExerciseModel(
            user_id=exercise.user_id,
            name=exercise.name,
            muscle_group=MuscleGroup(exercise.muscle_group).value,
            secondary_muscles=[MuscleGroup(m).value for m in exercise.secondary_muscles],
            equipment=Equipment(exercise.equipment).value,
            exercise_type=ExerciseType(exercise.exercise_type).value,
            instructions=exercise.instructions,
            photo_key=exercise.photo_key,
            catalog_id=exercise.catalog_id,
            working_weight_kg=exercise.working_weight_kg,
        )
        self._session.add(model)
        await self._flush()
        await self._session.refresh(model)
        return _to_entity(model)

    async def get(self, user_id: int, exercise_id: int) -> Exercise | None:
        model = await self._get_model(user_id, exercise_id)
        return _to_entity(model) if model else None

    async def list_all(self, user_id: int) -> list[Exercise]:
        stmt = (
            select(ExerciseModel)
            .where(ExerciseModel.user_id == user_id)
            .order_by(ExerciseModel.name, ExerciseModel.id)
        )
        return [_to_entity(m) for m in await self._session.scalars(stmt)]

    async def update(self, exercise: Exercise) -> Exercise:
        assert exercise.id is not None
        model = await self._get_model(exercise.user_id, exercise.id)
        assert model is not None
        model.name = exercise.name
        model.muscle_group = MuscleGroup(exercise.muscle_group).value
        model.secondary_muscles = [MuscleGroup(m).value for m in exercise.secondary_muscles]
        model.equipment = Equipment(exercise.equipment).value
        model.exercise_type = ExerciseType(exercise.exercise_type).value
        model.instructions = exercise.instructions
        model.photo_key = exercise.photo_key
        model.catalog_id = exercise.catalog_id
        model.working_weight_kg = exercise.working_weight_kg
        await self._flush()
        return _to_entity(model)

    async def delete(self, exercise: Exercise) -> None:
        assert exercise.id is not None
        model = await self._get_model(exercise.user_id, exercise.id)
        if model is not None:
            await self._session.delete(model)
            await self._flush("Exercise is used by routines or sessions")

    async def _get_model(self, user_id: int, exercise_id: int) -> ExerciseModel | None:
        stmt = select(ExerciseModel).where(
            ExerciseModel.id == exercise_id, ExerciseModel.user_id == user_id
        )
        return await self._session.scalar(stmt)

    async def _flush(self, conflict_message: str = "Exercise name already exists") -> None:
        try:
            await self._session.flush()
        except IntegrityError as exc:
            raise ConflictError(conflict_message) from exc
