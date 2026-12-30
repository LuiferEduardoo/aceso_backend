from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from aceso.planner.domain.entities import Resolution, ResolutionStatus
from aceso.planner.domain.ports import ResolutionRepository
from aceso.shared.domain.errors import InvalidOperationError, NotFoundError

RESOLUTION_FIELDS = {
    "year",
    "title",
    "notes",
    "status",
    "target_value",
    "current_value",
    "unit",
}


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _validate(resolution: Resolution) -> None:
    if resolution.unit is not None and resolution.target_value is None:
        raise InvalidOperationError("unit requires a target_value")


class ResolutionService:
    """New Year's resolutions: CRUD, plus achieving them when their target is reached."""

    def __init__(
        self, resolutions: ResolutionRepository, clock: Callable[[], datetime] = _utcnow
    ) -> None:
        self._resolutions = resolutions
        self._clock = clock

    async def create(self, resolution: Resolution) -> Resolution:
        _validate(resolution)
        self._sync_achievement(resolution)
        return await self._resolutions.add(resolution)

    async def list_all(self, user_id: int, year: int | None = None) -> list[Resolution]:
        return await self._resolutions.list_all(user_id, year)

    async def get(self, user_id: int, resolution_id: int) -> Resolution:
        resolution = await self._resolutions.get(user_id, resolution_id)
        if resolution is None:
            raise NotFoundError("Resolution not found")
        return resolution

    async def update(self, user_id: int, resolution_id: int, changes: dict[str, Any]) -> Resolution:
        resolution = await self.get(user_id, resolution_id)
        previous_value = resolution.current_value
        for name, value in changes.items():
            if name in RESOLUTION_FIELDS:
                setattr(resolution, name, value)
        _validate(resolution)
        if (
            "status" not in changes
            and resolution.status == ResolutionStatus.ACTIVE
            and resolution.current_value > previous_value
            and resolution.reached_target
        ):
            resolution.status = ResolutionStatus.ACHIEVED
        self._sync_achievement(resolution)
        return await self._resolutions.update(resolution)

    async def delete(self, user_id: int, resolution_id: int) -> None:
        await self._resolutions.delete(await self.get(user_id, resolution_id))

    def _sync_achievement(self, resolution: Resolution) -> None:
        if resolution.status == ResolutionStatus.ACHIEVED:
            resolution.achieved_at = resolution.achieved_at or self._clock()
        else:
            resolution.achieved_at = None
