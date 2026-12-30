"""Exercise catalog: ready-made exercises (with animations) users can add to their own."""

from dataclasses import dataclass, field
from enum import StrEnum

from aceso.gym.domain.entities import Equipment, Exercise, ExerciseType, MuscleGroup


class CatalogImageKind(StrEnum):
    THUMB = "thumb"
    CARD = "card"
    ANIMATION = "animation"
    # Full-size picture of the exercises that have no movement to animate (e.g. planks).
    STILL = "still"


class CatalogText(StrEnum):
    """The texts of an entry a credit can cover."""

    NAME = "name"
    INSTRUCTIONS = "instructions"


@dataclass(frozen=True, slots=True)
class CatalogSource:
    source: str
    author: str
    license: str
    url: str


@dataclass(frozen=True, slots=True)
class CatalogCredit:
    """Who wrote some texts of an entry and, for translations or rewrites, the original work."""

    covers: tuple[CatalogText, ...]
    work: CatalogSource
    based_on: CatalogSource | None = None


@dataclass(frozen=True, slots=True)
class CatalogEntry:
    id: str
    # Catalog release the entry (and its images) belongs to.
    version: str
    name: str
    name_en: str
    muscle_group: MuscleGroup
    secondary_muscles: tuple[MuscleGroup, ...]
    equipment: Equipment
    exercise_type: ExerciseType
    instructions: str | None = None
    # The Spanish text was written or translated by, or with the help of, an AI model.
    machine_name: bool = False
    machine_instructions: bool = False
    images: frozenset[CatalogImageKind] = frozenset()
    credits: tuple[CatalogCredit, ...] = ()

    def to_exercise(self, user_id: int, name: str | None = None) -> Exercise:
        """A new exercise of the user, prefilled from this entry and linked to it."""
        return Exercise(
            user_id=user_id,
            name=name if name is not None else self.name,
            muscle_group=self.muscle_group,
            secondary_muscles=list(self.secondary_muscles),
            equipment=self.equipment,
            exercise_type=self.exercise_type,
            instructions=self.instructions,
            catalog_id=self.id,
        )


@dataclass(frozen=True, slots=True)
class CatalogFilters:
    text: str | None = None
    muscle_group: MuscleGroup | None = None
    equipment: Equipment | None = None
    exercise_type: ExerciseType | None = None


@dataclass(frozen=True, slots=True)
class CatalogPage:
    """One page of a search; `total` counts every match."""

    items: list[CatalogEntry] = field(default_factory=list)
    total: int = 0


def catalog_image_key(version: str, catalog_id: str, kind: CatalogImageKind) -> str:
    """Storage key of an image; versioned, so a new release never overwrites the old files."""
    return f"catalog/{version}/{catalog_id}/{kind.value}.webp"
