from datetime import UTC, datetime
from typing import Any

import pytest

from aceso.planner.application.resolutions import ResolutionService
from aceso.planner.domain.entities import Resolution, ResolutionStatus
from aceso.shared.domain.errors import InvalidOperationError, NotFoundError
from tests.planner.fakes import FakeResolutionRepository

NOW = datetime(2027, 3, 1, 12, tzinfo=UTC)
ACTIVE, ACHIEVED, DROPPED = ResolutionStatus


@pytest.fixture
def service() -> ResolutionService:
    return ResolutionService(FakeResolutionRepository(), clock=lambda: NOW)


async def _read_12_books(service: ResolutionService, **fields: Any) -> int:
    defaults: dict[str, Any] = {"target_value": 12, "unit": "books"}
    created = await service.create(
        Resolution(user_id=1, year=2027, title="Read", **(defaults | fields))
    )
    assert created.id
    return created.id


@pytest.mark.parametrize(
    ("changes", "status"),
    [
        ({"current_value": 11.5}, ACTIVE),
        ({"current_value": 12}, ACHIEVED),
        ({"current_value": 15}, ACHIEVED),
        ({"current_value": 12, "status": ACTIVE}, ACTIVE),
        ({"current_value": 12, "status": DROPPED}, DROPPED),
        ({"current_value": 5, "target_value": 5}, ACHIEVED),
        ({"status": ACHIEVED}, ACHIEVED),
    ],
)
async def test_progress_and_status(
    service: ResolutionService, changes: dict[str, Any], status: ResolutionStatus
) -> None:
    updated = await service.update(1, await _read_12_books(service), changes)
    assert updated.status == status
    assert updated.achieved_at == (NOW if status == ACHIEVED else None)
    assert updated.current_value == changes.get("current_value", 0)


async def test_lowering_progress_does_not_reopen_but_the_status_does(
    service: ResolutionService,
) -> None:
    resolution_id = await _read_12_books(service, current_value=11)
    await service.update(1, resolution_id, {"current_value": 12})
    lowered = await service.update(1, resolution_id, {"current_value": 3})
    assert (lowered.status, lowered.achieved_at) == (ACHIEVED, NOW)
    reopened = await service.update(1, resolution_id, {"status": ACTIVE})
    assert (reopened.status, reopened.achieved_at) == (ACTIVE, None)


async def test_only_raising_the_progress_achieves(service: ResolutionService) -> None:
    resolution_id = await _read_12_books(service, current_value=12)
    for changes in ({"title": "Read more"}, {"current_value": 12}, {"target_value": 6}):
        assert (await service.update(1, resolution_id, changes)).status == ACTIVE

    dropped = await _read_12_books(service, status=DROPPED)
    assert (await service.update(1, dropped, {"current_value": 12})).status == DROPPED
    unmeasured = await _read_12_books(service, target_value=None, unit=None)
    assert (await service.update(1, unmeasured, {"current_value": 99})).status == ACTIVE


async def test_unit_requires_a_target(service: ResolutionService) -> None:
    with pytest.raises(InvalidOperationError):
        await _read_12_books(service, target_value=None)
    resolution_id = await _read_12_books(service)
    with pytest.raises(InvalidOperationError):
        await service.update(1, resolution_id, {"target_value": None})
    updated = await service.update(1, resolution_id, {"target_value": None, "unit": None})
    assert (updated.target_value, updated.unit) == (None, None)


async def test_other_users_resolutions_are_not_found(service: ResolutionService) -> None:
    resolution_id = await _read_12_books(service)
    with pytest.raises(NotFoundError):
        await service.get(2, resolution_id)
    with pytest.raises(NotFoundError):
        await service.update(2, resolution_id, {"title": "x"})
    with pytest.raises(NotFoundError):
        await service.delete(2, resolution_id)
    assert await service.list_all(2) == []
