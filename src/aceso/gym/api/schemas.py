from datetime import date, datetime
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from aceso.gym.application.catalog import CatalogMatch, CatalogMatches
from aceso.gym.domain.catalog import (
    CatalogEntry,
    CatalogImageKind,
    CatalogText,
)
from aceso.gym.domain.entities import (
    Equipment,
    Exercise,
    ExerciseSet,
    ExerciseType,
    MuscleGroup,
    Routine,
    RoutineExercise,
    SessionExercise,
    SessionStatus,
    SetInterval,
    WeekSource,
)
from aceso.gym.domain.progression import WeightTarget
from aceso.shared.api.schemas import Weekday

WORKING_WEIGHT_DESCRIPTION = "Usual weight, used when no routine sets one for the exercise."


class ExerciseCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    muscle_group: MuscleGroup
    secondary_muscles: list[MuscleGroup] = Field(
        default=[], description="Other muscles worked; unique and without the primary muscle_group."
    )
    equipment: Equipment
    exercise_type: ExerciseType
    instructions: str | None = Field(default=None, description="Technique description.")
    working_weight_kg: float | None = Field(
        default=None, gt=0, allow_inf_nan=False, description=WORKING_WEIGHT_DESCRIPTION
    )


class ExerciseUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    muscle_group: MuscleGroup | None = None
    secondary_muscles: list[MuscleGroup] | None = None
    equipment: Equipment | None = None
    exercise_type: ExerciseType | None = None
    instructions: str | None = None
    working_weight_kg: float | None = Field(
        default=None, gt=0, allow_inf_nan=False, description=WORKING_WEIGHT_DESCRIPTION
    )
    catalog_id: str | None = Field(
        default=None,
        max_length=100,
        description="Catalog entry that illustrates it (images only; nothing else changes). "
        "null unlinks it.",
    )


class CatalogImagesRead(BaseModel):
    """Public image URLs, relative to the API root and safe to cache forever."""

    thumb_url: str | None
    card_url: str | None
    animation_url: str | None = Field(description="Animated WebP; null if nothing moves in it.")
    still_url: str | None = Field(description="Full-size picture of entries without animation.")

    @classmethod
    def from_entry(cls, entry: CatalogEntry) -> "CatalogImagesRead | None":
        if not entry.images:
            return None

        def url(kind: CatalogImageKind) -> str | None:
            if kind not in entry.images:
                return None
            return f"/gym/catalog/{entry.id}/images/{entry.version}/{kind.value}.webp"

        return cls(
            thumb_url=url(CatalogImageKind.THUMB),
            card_url=url(CatalogImageKind.CARD),
            animation_url=url(CatalogImageKind.ANIMATION),
            still_url=url(CatalogImageKind.STILL),
        )


class ExerciseRead(BaseModel):
    id: int
    name: str
    muscle_group: MuscleGroup
    secondary_muscles: list[MuscleGroup]
    equipment: Equipment
    exercise_type: ExerciseType
    instructions: str | None
    working_weight_kg: float | None = Field(description=WORKING_WEIGHT_DESCRIPTION)
    image_url: str | None = Field(description="The user's own photo.")
    catalog_id: str | None
    catalog_images: CatalogImagesRead | None = Field(
        description="Images of the linked catalog entry, if it has any."
    )
    created_at: datetime

    @classmethod
    def from_entity(cls, exercise: Exercise, entry: CatalogEntry | None) -> "ExerciseRead":
        """`entry` is the linked catalog entry; None when unlinked or gone from the catalog."""
        assert exercise.id is not None and exercise.created_at is not None
        return cls(
            id=exercise.id,
            name=exercise.name,
            muscle_group=exercise.muscle_group,
            secondary_muscles=list(exercise.secondary_muscles),
            equipment=exercise.equipment,
            exercise_type=exercise.exercise_type,
            instructions=exercise.instructions,
            working_weight_kg=exercise.working_weight_kg,
            image_url=f"/gym/exercises/{exercise.id}/photo" if exercise.photo_key else None,
            catalog_id=exercise.catalog_id,
            catalog_images=CatalogImagesRead.from_entry(entry) if entry else None,
            created_at=exercise.created_at,
        )


class LinkedExerciseRead(BaseModel):
    id: int
    name: str


class CatalogItemRead(BaseModel):
    id: str
    name: str
    name_en: str
    muscle_group: MuscleGroup
    secondary_muscles: list[MuscleGroup]
    equipment: Equipment
    exercise_type: ExerciseType
    images: CatalogImagesRead | None
    linked_exercise: LinkedExerciseRead | None = Field(
        description="The user's exercise already linked to this entry, if any."
    )

    @classmethod
    def from_match(cls, match: CatalogMatch) -> Self:
        return cls(**cls._fields_of(match))

    @staticmethod
    def _fields_of(match: CatalogMatch) -> dict[str, Any]:
        entry, linked = match.entry, match.linked_exercise
        return {
            "id": entry.id,
            "name": entry.name,
            "name_en": entry.name_en,
            "muscle_group": entry.muscle_group,
            "secondary_muscles": list(entry.secondary_muscles),
            "equipment": entry.equipment,
            "exercise_type": entry.exercise_type,
            "images": CatalogImagesRead.from_entry(entry),
            "linked_exercise": (
                LinkedExerciseRead(id=linked.id, name=linked.name)
                if linked is not None and linked.id is not None
                else None
            ),
        }


class CatalogSearchRead(BaseModel):
    items: list[CatalogItemRead]
    total: int = Field(description="Matches in the whole catalog, not only in this page.")

    @classmethod
    def from_matches(cls, matches: CatalogMatches) -> "CatalogSearchRead":
        return cls(
            items=[CatalogItemRead.from_match(match) for match in matches.items],
            total=matches.total,
        )


class CatalogSourceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    source: str
    author: str
    license: str = Field(description="SPDX identifier, e.g. CC-BY-SA-4.0.")
    url: str


class CatalogCreditRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    covers: list[CatalogText]
    work: CatalogSourceRead
    based_on: CatalogSourceRead | None = Field(
        description="The original, when `work` is a translation or a rewrite."
    )


class CatalogEntryRead(CatalogItemRead):
    instructions: str | None = Field(description="Numbered steps, one per line.")
    machine_name: bool = Field(description="The Spanish name was made by or with the help of AI.")
    machine_instructions: bool = Field(
        description="The Spanish instructions were made by or with the help of AI."
    )
    credits: list[CatalogCreditRead]

    @classmethod
    def from_match(cls, match: CatalogMatch) -> Self:
        entry = match.entry
        return cls(
            **cls._fields_of(match),
            instructions=entry.instructions,
            machine_name=entry.machine_name,
            machine_instructions=entry.machine_instructions,
            credits=[CatalogCreditRead.model_validate(credit) for credit in entry.credits],
        )


class CatalogAdd(BaseModel):
    name: str | None = Field(
        default=None,
        min_length=1,
        max_length=100,
        description="Name for the new exercise; the catalog's by default.",
    )


class RoutineExerciseIn(BaseModel):
    exercise_id: int = Field(ge=1)
    target_sets: int | None = Field(default=None, ge=1, le=100)
    target_reps: int | None = Field(default=None, ge=1, le=1000)
    target_weight_kg: float | None = Field(default=None, ge=0)
    target_duration_s: int | None = Field(default=None, gt=0)
    notes: str | None = None

    def to_entity(self) -> RoutineExercise:
        return RoutineExercise(**self.model_dump())


class RoutineExerciseRead(RoutineExerciseIn):
    model_config = ConfigDict(from_attributes=True)

    id: int
    position: int


class RoutineCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = None
    weekdays: list[Weekday] = Field(
        default=[], description="Days it is usually trained on, used to plan a whole week."
    )
    exercises: list[RoutineExerciseIn] = []


class RoutineUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = None
    weekdays: list[Weekday] | None = Field(
        default=None, description="When present, replaces all the days; [] clears them."
    )
    exercises: list[RoutineExerciseIn] | None = Field(
        default=None, description="When present, replaces the whole exercise list (in order)."
    )


class RoutineRead(BaseModel):
    id: int
    name: str
    description: str | None
    weekdays: list[int] = Field(description="0=Monday .. 6=Sunday")
    exercises: list[RoutineExerciseRead]
    created_at: datetime

    @classmethod
    def from_entity(cls, routine: Routine) -> "RoutineRead":
        assert routine.id is not None and routine.created_at is not None
        return cls(
            id=routine.id,
            name=routine.name,
            description=routine.description,
            weekdays=list(routine.weekdays),
            created_at=routine.created_at,
            exercises=[
                RoutineExerciseRead(
                    id=item.id or 0,
                    position=item.position,
                    exercise_id=item.exercise_id,
                    target_sets=item.target_sets,
                    target_reps=item.target_reps,
                    target_weight_kg=item.target_weight_kg,
                    target_duration_s=item.target_duration_s,
                    notes=item.notes,
                )
                for item in routine.exercises
            ],
        )


class SetIntervalIn(BaseModel):
    duration_s: int | None = Field(default=None, gt=0)
    distance_m: float | None = Field(default=None, gt=0)
    speed: float | None = Field(default=None, ge=0, description="km/h (treadmill) or similar")
    incline_pct: float | None = Field(default=None, ge=-100, le=100)
    level: int | None = Field(default=None, ge=0, description="Machine level, e.g. stair climber")

    @model_validator(mode="after")
    def _has_length(self) -> Self:
        if self.duration_s is None and self.distance_m is None:
            raise ValueError("An interval needs duration_s or distance_m")
        return self

    def to_entity(self) -> SetInterval:
        return SetInterval(**self.model_dump())


class SetIntervalRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    position: int
    duration_s: int | None
    distance_m: float | None
    speed: float | None
    incline_pct: float | None
    level: int | None


class ExerciseSetIn(BaseModel):
    reps: int | None = Field(default=None, ge=0)
    weight_kg: float | None = Field(default=None, ge=0)
    added_weight_kg: float | None = Field(
        default=None, ge=0, description="Extra load, e.g. a backpack during bodyweight work"
    )
    duration_s: int | None = Field(default=None, gt=0)
    distance_m: float | None = Field(default=None, ge=0)
    rpe: float | None = Field(default=None, ge=1, le=10)
    completed: bool = False
    notes: str | None = None
    intervals: list[SetIntervalIn] = []

    def to_entity(self) -> ExerciseSet:
        return ExerciseSet(
            **self.model_dump(exclude={"intervals"}),
            intervals=[i.to_entity() for i in self.intervals],
        )


class ExerciseSetUpdate(BaseModel):
    reps: int | None = Field(default=None, ge=0)
    weight_kg: float | None = Field(default=None, ge=0)
    added_weight_kg: float | None = Field(default=None, ge=0)
    duration_s: int | None = Field(default=None, gt=0)
    distance_m: float | None = Field(default=None, ge=0)
    rpe: float | None = Field(default=None, ge=1, le=10)
    completed: bool | None = None
    notes: str | None = None
    intervals: list[SetIntervalIn] | None = Field(
        default=None, description="When present, replaces all intervals of the set."
    )


class ExerciseSetRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    set_number: int
    reps: int | None
    weight_kg: float | None
    added_weight_kg: float | None
    duration_s: int | None
    distance_m: float | None
    rpe: float | None
    completed: bool
    notes: str | None
    intervals: list[SetIntervalRead]


class SessionExerciseIn(BaseModel):
    exercise_id: int = Field(ge=1)
    notes: str | None = None
    sets: list[ExerciseSetIn] = []

    def to_entity(self) -> SessionExercise:
        return SessionExercise(
            exercise_id=self.exercise_id,
            notes=self.notes,
            sets=[s.to_entity() for s in self.sets],
        )


class SessionExerciseAdd(BaseModel):
    exercise_id: int = Field(ge=1)
    notes: str | None = None


class SessionExerciseRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    exercise_id: int
    position: int
    notes: str | None
    sets: list[ExerciseSetRead]


class WorkoutSessionCreate(BaseModel):
    scheduled_date: date
    status: SessionStatus = SessionStatus.PLANNED
    started_at: datetime | None = None
    finished_at: datetime | None = None
    notes: str | None = None
    exercises: list[SessionExerciseIn] = []


class WorkoutSessionUpdate(BaseModel):
    scheduled_date: date | None = None
    status: SessionStatus | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    notes: str | None = None


class WorkoutSessionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    scheduled_date: date
    status: SessionStatus
    routine_id: int | None
    started_at: datetime | None
    finished_at: datetime | None
    notes: str | None
    exercises: list[SessionExerciseRead]
    created_at: datetime


class ApplyRoutineRequest(BaseModel):
    scheduled_date: date
    notes: str | None = None


class WeekSessionsCreate(BaseModel):
    week_start: date = Field(description="Any date of the week; normalised to its Monday.")
    source: WeekSource = Field(
        description="'routines': each routine on its weekdays. 'previous_week': repeat the "
        "sessions of the week before."
    )
    not_before: date | None = Field(
        default=None,
        description="Create nothing earlier than this date (the client's today, so days "
        "already gone are not filled).",
    )


class WeekSessionsRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    week_start: date = Field(description="Monday of the week.")
    created: list[WorkoutSessionRead]
    skipped_existing: int = Field(
        description="Sessions not created because they were already on the calendar."
    )


class ExerciseHistoryEntryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    session_exercise_id: int
    session_id: int
    scheduled_date: date
    sets: list[ExerciseSetRead] = Field(description="Completed sets only.")


class WeightSuggestionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    session_exercise_id: int
    exercise_id: int
    target: WeightTarget = Field(
        description="What accepting updates: the session's routine, or the exercise's own "
        "working weight when the routine does not plan it."
    )
    current_weight_kg: float | None = Field(
        description="Weight in the target. For an exercise without a working weight, the one "
        "reached in its previous session; null when there is none yet."
    )
    suggested_weight_kg: float


class AcceptedWeightRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    session_exercise_id: int
    exercise_id: int
    target: WeightTarget
    target_weight_kg: float
