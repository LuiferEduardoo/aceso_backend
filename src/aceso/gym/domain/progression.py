"""Weight progression: detect that the user outgrew the weight they are training with."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from aceso.gym.domain.entities import (
    ExerciseSet,
    Routine,
    RoutineExercise,
    SessionExercise,
    WorkoutSession,
)

MIN_SETS_TO_SUGGEST = 2


class WeightTarget(StrEnum):
    """Where the current weight lives, and so what accepting a suggestion updates."""

    ROUTINE = "routine"
    EXERCISE = "exercise"


@dataclass(frozen=True, slots=True)
class WeightSuggestion:
    session_exercise_id: int
    exercise_id: int
    target: WeightTarget
    current_weight_kg: float | None
    suggested_weight_kg: float
    # Only when the target is the routine.
    routine_exercise_id: int | None = None


@dataclass(frozen=True, slots=True)
class AcceptedWeight:
    session_exercise_id: int
    exercise_id: int
    target: WeightTarget
    target_weight_kg: float


def reached_weight(weights: Iterable[float]) -> float | None:
    """The highest weight lifted in enough sets; None when there are too few."""
    ordered = sorted(weights, reverse=True)
    return ordered[MIN_SETS_TO_SUGGEST - 1] if len(ordered) >= MIN_SETS_TO_SUGGEST else None


def suggest_weight(current_weight_kg: float | None, sets: Iterable[ExerciseSet]) -> float | None:
    """Return the highest weight reached in enough completed sets, if it beats the current one."""
    reached = reached_weight(s.weight_kg for s in sets if s.completed and s.weight_kg is not None)
    # Without a current weight, any positive one becomes the initial one.
    return reached if reached is not None and reached > (current_weight_kg or 0) else None


def pair_with_routine(
    session: WorkoutSession, routine: Routine | None
) -> tuple[list[tuple[SessionExercise, RoutineExercise]], list[SessionExercise]]:
    """Split the session's exercises into those the routine plans, with their plan, and the rest.

    An exercise may appear several times: its k-th occurrence in the session is paired with
    its k-th occurrence in the routine.
    """
    planned: defaultdict[int, list[RoutineExercise]] = defaultdict(list)
    for routine_item in routine.exercises if routine else []:
        planned[routine_item.exercise_id].append(routine_item)

    paired: list[tuple[SessionExercise, RoutineExercise]] = []
    unplanned: list[SessionExercise] = []
    for item in session.exercises:
        counterparts = planned[item.exercise_id]
        if counterparts:
            paired.append((item, counterparts.pop(0)))
        else:
            unplanned.append(item)
    return paired, unplanned
