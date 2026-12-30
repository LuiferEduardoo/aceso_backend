"""In-memory exercise catalog, loaded once from the JSON file packaged with the app."""

import json
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files
from importlib.resources.abc import Traversable
from typing import Any

from aceso.gym.domain.catalog import (
    CatalogCredit,
    CatalogEntry,
    CatalogFilters,
    CatalogImageKind,
    CatalogPage,
    CatalogSource,
    CatalogText,
)
from aceso.gym.domain.entities import Equipment, ExerciseType, MuscleGroup

# Connectors that would only make a search miss ("press DE banca CON barra").
_STOP_WORDS = frozenset(
    {"a", "al", "con", "de", "del", "e", "el", "en", "la", "las", "los", "para", "por", "un"}
    | {"una", "y", "and", "of", "on", "the", "to", "with"}
)


def data_file(name: str) -> Traversable:
    return files("aceso.gym.infrastructure.catalog") / "data" / name


def normalize_text(value: str) -> str:
    """Lowercase words without accents or punctuation, separated by single spaces."""
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(re.findall(r"[^\W_]+", plain))


def _search_words(text: str) -> list[str]:
    words = normalize_text(text).split()
    words = [word for word in words if word not in _STOP_WORDS] or words
    # Match plurals too: "sentadillas" must find "Sentadilla".
    return [word[:-1] if len(word) > 3 and word.endswith("s") else word for word in words]


@dataclass(frozen=True, slots=True)
class _IndexedEntry:
    entry: CatalogEntry
    name: str
    name_en: str

    def matches(self, filters: CatalogFilters, words: list[str]) -> bool:
        entry = self.entry
        return (
            filters.muscle_group in (None, entry.muscle_group)
            and filters.equipment in (None, entry.equipment)
            and filters.exercise_type in (None, entry.exercise_type)
            and all(word in self.name or word in self.name_en for word in words)
        )

    def relevance(self, phrase: str, words: list[str]) -> int:
        """Lower is better."""
        for rank, name in ((0, self.name), (1, self.name_en)):
            if name == phrase:
                return rank
        for rank, name in ((2, self.name), (3, self.name_en)):
            if name.startswith(phrase):
                return rank
        for rank, name in ((4, self.name), (5, self.name_en)):
            if all(f" {word}" in f" {name}" for word in words):
                return rank
        return 6


class InMemoryExerciseCatalog:
    def __init__(self, entries: Iterable[CatalogEntry]) -> None:
        self._index = sorted(
            (
                _IndexedEntry(entry, normalize_text(entry.name), normalize_text(entry.name_en))
                for entry in entries
            ),
            key=lambda item: (item.name, item.entry.id),
        )
        self._by_id = {item.entry.id: item.entry for item in self._index}

    async def search(self, filters: CatalogFilters, *, limit: int, offset: int) -> CatalogPage:
        phrase = normalize_text(filters.text or "")
        words = _search_words(filters.text or "")
        found = [item for item in self._index if item.matches(filters, words)]
        if words:
            # Stable sort: equally relevant entries stay in alphabetical order.
            found.sort(key=lambda item: item.relevance(phrase, words))
        page = found[offset : offset + limit]
        return CatalogPage(items=[item.entry for item in page], total=len(found))

    async def get(self, catalog_id: str) -> CatalogEntry | None:
        return self._by_id.get(catalog_id)


def _source_from_json(raw: dict[str, Any]) -> CatalogSource:
    return CatalogSource(
        source=raw["source"], author=raw["author"], license=raw["license"], url=raw["url"]
    )


def entry_from_json(raw: dict[str, Any], version: str) -> CatalogEntry:
    return CatalogEntry(
        id=raw["id"],
        version=version,
        name=raw["name"],
        name_en=raw["name_en"],
        muscle_group=MuscleGroup(raw["muscle_group"]),
        secondary_muscles=tuple(MuscleGroup(m) for m in raw["secondary_muscles"]),
        equipment=Equipment(raw["equipment"]),
        exercise_type=ExerciseType(raw["exercise_type"]),
        instructions=raw["instructions"],
        machine_name=raw["machine_name"],
        machine_instructions=raw["machine_instructions"],
        images=frozenset(CatalogImageKind(kind) for kind in raw["images"]),
        credits=tuple(
            CatalogCredit(
                covers=tuple(CatalogText(text) for text in credit["covers"]),
                work=_source_from_json(credit["work"]),
                based_on=_source_from_json(credit["based_on"]) if credit["based_on"] else None,
            )
            for credit in raw["credits"]
        ),
    )


@lru_cache
def packaged_catalog() -> InMemoryExerciseCatalog:
    raw = json.loads(data_file("exercises.json").read_text(encoding="utf-8"))
    return InMemoryExerciseCatalog(
        entry_from_json(entry, raw["version"]) for entry in raw["exercises"]
    )
