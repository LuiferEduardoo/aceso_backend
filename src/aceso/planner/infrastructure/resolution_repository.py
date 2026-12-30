from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from aceso.planner.domain.entities import Resolution, ResolutionStatus
from aceso.planner.infrastructure.models import ResolutionModel

_FIELDS = (
    "year",
    "title",
    "notes",
    "target_value",
    "current_value",
    "unit",
    "achieved_at",
)


def _to_entity(model: ResolutionModel) -> Resolution:
    return Resolution(
        id=model.id,
        user_id=model.user_id,
        status=ResolutionStatus(model.status),
        created_at=model.created_at,
        updated_at=model.updated_at,
        **{f: getattr(model, f) for f in _FIELDS},
    )


def _apply(model: ResolutionModel, resolution: Resolution) -> ResolutionModel:
    for name in _FIELDS:
        setattr(model, name, getattr(resolution, name))
    model.status = ResolutionStatus(resolution.status).value
    return model


class SqlAlchemyResolutionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, resolution: Resolution) -> Resolution:
        model = _apply(ResolutionModel(user_id=resolution.user_id), resolution)
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return _to_entity(model)

    async def get(self, user_id: int, resolution_id: int) -> Resolution | None:
        model = await self._load(user_id, resolution_id)
        return _to_entity(model) if model else None

    async def list_all(self, user_id: int, year: int | None = None) -> list[Resolution]:
        stmt = select(ResolutionModel).where(ResolutionModel.user_id == user_id)
        if year is not None:
            stmt = stmt.where(ResolutionModel.year == year)
        stmt = stmt.order_by(ResolutionModel.year.desc(), ResolutionModel.id)
        return [_to_entity(m) for m in await self._session.scalars(stmt)]

    async def update(self, resolution: Resolution) -> Resolution:
        assert resolution.id is not None
        model = await self._load(resolution.user_id, resolution.id)
        assert model is not None
        _apply(model, resolution)
        await self._session.flush()
        await self._session.refresh(model)
        return _to_entity(model)

    async def delete(self, resolution: Resolution) -> None:
        assert resolution.id is not None
        model = await self._load(resolution.user_id, resolution.id)
        if model is not None:
            await self._session.delete(model)
            await self._session.flush()

    async def _load(self, user_id: int, resolution_id: int) -> ResolutionModel | None:
        stmt = select(ResolutionModel).where(
            ResolutionModel.id == resolution_id, ResolutionModel.user_id == user_id
        )
        return await self._session.scalar(stmt)
