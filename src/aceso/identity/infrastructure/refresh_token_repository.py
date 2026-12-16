from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from aceso.identity.domain.refresh_tokens import RefreshToken
from aceso.identity.infrastructure.models import RefreshTokenModel


def _to_entity(model: RefreshTokenModel) -> RefreshToken:
    return RefreshToken(
        id=model.id,
        user_id=model.user_id,
        family_id=model.family_id,
        token_hash=model.token_hash,
        expires_at=model.expires_at,
        family_expires_at=model.family_expires_at,
        revoked_at=model.revoked_at,
        rotated_at=model.rotated_at,
        created_at=model.created_at,
    )


class SqlAlchemyRefreshTokenRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, token: RefreshToken) -> RefreshToken:
        model = RefreshTokenModel(
            user_id=token.user_id,
            family_id=token.family_id,
            token_hash=token.token_hash,
            expires_at=token.expires_at,
            family_expires_at=token.family_expires_at,
        )
        self._session.add(model)
        await self._session.flush()
        await self._session.refresh(model)
        return _to_entity(model)

    async def get_by_hash(self, token_hash: str) -> RefreshToken | None:
        stmt = select(RefreshTokenModel).where(RefreshTokenModel.token_hash == token_hash)
        # populate_existing: a re-read after a lost rotation race must see the committed row,
        # not the stale copy cached in this session's identity map.
        model = await self._session.scalar(stmt.execution_options(populate_existing=True))
        return _to_entity(model) if model else None

    async def mark_rotated(self, token_id: int, rotated_at: datetime) -> bool:
        stmt = (
            update(RefreshTokenModel)
            .where(
                RefreshTokenModel.id == token_id,
                RefreshTokenModel.rotated_at.is_(None),
                RefreshTokenModel.revoked_at.is_(None),
            )
            .values(rotated_at=rotated_at)
            .returning(RefreshTokenModel.id)
        )
        return await self._session.scalar(stmt) is not None

    async def revoke_family(self, family_id: str, revoked_at: datetime) -> None:
        await self._session.execute(
            update(RefreshTokenModel)
            .where(
                RefreshTokenModel.family_id == family_id,
                RefreshTokenModel.revoked_at.is_(None),
            )
            .values(revoked_at=revoked_at)
        )

    async def revoke_all_for_user(self, user_id: int, revoked_at: datetime) -> None:
        await self._session.execute(
            update(RefreshTokenModel)
            .where(
                RefreshTokenModel.user_id == user_id,
                RefreshTokenModel.revoked_at.is_(None),
            )
            .values(revoked_at=revoked_at)
        )
