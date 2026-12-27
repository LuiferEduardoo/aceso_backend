"""Weight progression: detect that the user outgrew the weight planned in a routine."""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from aceso.gym.domain.entities import ExerciseSet, Routine, RoutineExercise, WorkoutSession

MIN_SETS_TO_SUGGEST = 2


@dataclass(frozen=True, slots=True)
class WeightSuggestion:
    session_exercise_id: int
    exercise_id: int
    routine_exercise_id: int
    current_weight_kg: float | None
    suggested_weight_kg: float


def suggest_weight(current_weight_kg: float | None, sets: Iterable[ExerciseSet]) -> float | None:
    """Return the highest weight reached in enough completed sets, if it beats the current one."""
    weights = sorted(
        (s.weight_kg for s in sets if s.completed and s.weight_kg is not None), reverse=True
    )
    if len(weights) < MIN_SETS_TO_SUGGEST:
        return None
    reached = weights[MIN_SETS_TO_SUGGEST - 1]
    # Without a target, any positive weight becomes the initial one.
    return reached if reached > (current_weight_kg or 0) else None


def suggest_weights(session: WorkoutSession, routine: Routine) -> list[WeightSuggestion]:
    """Compare each session exercise with its routine counterpart.

    An exercise may appear several times: its k-th occurrence in the session is paired with
    its k-th occurrence in the routine.
    """
    planned: defaultdict[int, list[RoutineExercise]] = defaultdict(list)
    for routine_item in routine.exercises:
        planned[routine_item.exercise_id].append(routine_item)

    suggestions: list[WeightSuggestion] = []
    for item in session.exercises:
        counterparts = planned[item.exercise_id]
        if not counterparts:
            continue
        target = counterparts.pop(0)
        weight = suggest_weight(target.target_weight_kg, item.sets)
        if weight is None:
            continue
        assert item.id is not None and target.id is not None
        suggestions.append(
            WeightSuggestion(
                session_exercise_id=item.id,
                exercise_id=item.exercise_id,
                routine_exercise_id=target.id,
                current_weight_kg=target.target_weight_kg,
                suggested_weight_kg=weight,
            )
        )
    return suggestions
