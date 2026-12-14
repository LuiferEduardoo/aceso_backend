from datetime import datetime

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from aceso.identity.domain.api_keys import ApiKey, Scope
from aceso.identity.infrastructure.models import ApiKeyModel


def _to_entity(model: ApiKeyModel) -> ApiKey:
    return ApiKey(
        id=model.id,
        user_id=model.user_id,
        name=model.name,
        prefix=model.prefix,
        key_hash=model.key_hash,
        scopes=frozenset(Scope(value) for value in model.scopes),
        expires_at=model.expires_at,
        created_at=model.created_at,
        last_used_at=model.last_used_at,
    )


def _scope_values(scopes: frozenset[Scope]) -> list[str]:
    return sorted(scope.value for scope in scopes)


class SqlAlchemyApiKeyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, api_key: ApiKey) -> ApiKey:
        model = ApiKeyModel(
            user_id=api_key.user_id,
            name=api_key.name,
            prefix=api_key.prefix,
            key_hash=api_key.key_hash,
            scopes=_scope_values(api_key.scopes),
            expires_at=api_key.expires_at,
        )
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return _to_entity(model)

    async def _get_model(self, user_id: int, api_key_id: int) -> ApiKeyModel | None:
        stmt = select(ApiKeyModel).where(
            ApiKeyModel.id == api_key_id, ApiKeyModel.user_id == user_id
        )
        return await self._session.scalar(stmt)

    async def get(self, user_id: int, api_key_id: int) -> ApiKey | None:
        model = await self._get_model(user_id, api_key_id)
        return _to_entity(model) if model else None

    async def get_by_prefix(self, prefix: str) -> ApiKey | None:
        model = await self._session.scalar(select(ApiKeyModel).where(ApiKeyModel.prefix == prefix))
        return _to_entity(model) if model else None

    async def list_for_user(self, user_id: int) -> list[ApiKey]:
        stmt = (
            select(ApiKeyModel)
            .where(ApiKeyModel.user_id == user_id)
            .order_by(ApiKeyModel.created_at.desc(), ApiKeyModel.id.desc())
        )
        return [_to_entity(model) for model in await self._session.scalars(stmt)]

    async def update(self, api_key: ApiKey) -> ApiKey:
        assert api_key.id is not None
        model = await self._get_model(api_key.user_id, api_key.id)
        assert model is not None
        model.name = api_key.name
        model.scopes = _scope_values(api_key.scopes)
        await self._session.flush()
        return _to_entity(model)

    async def delete(self, user_id: int, api_key_id: int) -> bool:
        stmt = (
            delete(ApiKeyModel)
            .where(ApiKeyModel.id == api_key_id, ApiKeyModel.user_id == user_id)
            .returning(ApiKeyModel.id)
        )
        return await self._session.scalar(stmt) is not None

    async def mark_used(self, api_key_id: int, used_at: datetime) -> None:
        await self._session.execute(
            update(ApiKeyModel).where(ApiKeyModel.id == api_key_id).values(last_used_at=used_at)
        )
