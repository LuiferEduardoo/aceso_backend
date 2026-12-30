"""Browse the exercise catalog and turn its entries into the user's own exercises."""

from collections.abc import Iterable
from dataclasses import dataclass

from aceso.gym.domain.catalog import (
    CatalogEntry,
    CatalogFilters,
    CatalogImageKind,
    catalog_image_key,
)
from aceso.gym.domain.entities import Exercise
from aceso.gym.domain.ports import ExerciseCatalog, ExerciseRepository
from aceso.shared.domain.errors import ConflictError, NotFoundError
from aceso.shared.domain.storage import FileStorage

DEFAULT_CATALOG_LIMIT = 24
MAX_CATALOG_LIMIT = 100


@dataclass(frozen=True, slots=True)
class CatalogMatch:
    """A catalog entry and the user's exercise already linked to it, if any."""

    entry: CatalogEntry
    linked_exercise: Exercise | None


@dataclass(frozen=True, slots=True)
class CatalogMatches:
    items: list[CatalogMatch]
    total: int


class CatalogService:
    def __init__(self, catalog: ExerciseCatalog, exercises: ExerciseRepository) -> None:
        self._catalog = catalog
        self._exercises = exercises

    async def search(
        self, user_id: int, filters: CatalogFilters, *, limit: int, offset: int
    ) -> CatalogMatches:
        page = await self._catalog.search(filters, limit=limit, offset=offset)
        linked = _by_catalog_id(await self._exercises.list_all(user_id))
        return CatalogMatches(
            items=[CatalogMatch(entry, linked.get(entry.id)) for entry in page.items],
            total=page.total,
        )

    async def get(self, user_id: int, catalog_id: str) -> CatalogMatch:
        entry = await self._get_entry(catalog_id)
        linked = _by_catalog_id(await self._exercises.list_all(user_id))
        return CatalogMatch(entry, linked.get(entry.id))

    async def add(self, user_id: int, catalog_id: str, name: str | None = None) -> Exercise:
        match = await self.get(user_id, catalog_id)
        if match.linked_exercise is not None:
            raise ConflictError(
                f"This catalog exercise is already added as '{match.linked_exercise.name}'"
            )
        return await self._exercises.add(match.entry.to_exercise(user_id, name))

    async def _get_entry(self, catalog_id: str) -> CatalogEntry:
        entry = await self._catalog.get(catalog_id)
        if entry is None:
            raise NotFoundError("Catalog exercise not found")
        return entry


class CatalogImageService:
    """Serves only the images the catalog knows; callers never choose a storage key."""

    def __init__(self, catalog: ExerciseCatalog, storage: FileStorage) -> None:
        self._catalog = catalog
        self._storage = storage

    async def read(self, catalog_id: str, version: str, kind: CatalogImageKind) -> bytes:
        entry = await self._catalog.get(catalog_id)
        if entry is not None and entry.version == version and kind in entry.images:
            content = await self._storage.read(catalog_image_key(entry.version, entry.id, kind))
            if content is not None:
                return content
        raise NotFoundError("Catalog image not found")


def _by_catalog_id(exercises: Iterable[Exercise]) -> dict[str, Exercise]:
    """The user's linked exercises; the oldest one when several share an entry."""
    linked: dict[str, Exercise] = {}
    for exercise in sorted(exercises, key=lambda e: e.id or 0):
        if exercise.catalog_id is not None:
            linked.setdefault(exercise.catalog_id, exercise)
    return linked
