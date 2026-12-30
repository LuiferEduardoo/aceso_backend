from collections import defaultdict

from aceso.gym.domain.entities import RoutineExercise, SessionExercise, WorkoutSession
from aceso.gym.domain.ports import (
    ExerciseRepository,
    RoutineRepository,
    WorkoutSessionRepository,
)
from aceso.gym.domain.progression import (
    MIN_SETS_TO_SUGGEST,
    AcceptedWeight,
    WeightSuggestion,
    WeightTarget,
    pair_with_routine,
    reached_weight,
    suggest_weight,
)
from aceso.shared.domain.errors import InvalidOperationError, NotFoundError


class WeightSuggestionService:
    """Suggest raising the weight of an exercise; it only changes when the user accepts.

    The weight lives in the session's routine or, when the routine does not plan the exercise
    (or there is none), in the exercise itself.
    """

    def __init__(
        self,
        sessions: WorkoutSessionRepository,
        routines: RoutineRepository,
        exercises: ExerciseRepository,
    ) -> None:
        self._sessions = sessions
        self._routines = routines
        self._exercises = exercises

    async def list_for_session(self, user_id: int, session_id: int) -> list[WeightSuggestion]:
        return await self._suggest(await self._get_session(user_id, session_id))

    async def accept(self, user_id: int, session_exercise_id: int) -> AcceptedWeight:
        """Apply the suggestion, recomputed from the logged sets, to its target."""
        item = await self._sessions.get_exercise(user_id, session_exercise_id)
        if item is None:
            raise NotFoundError("Session exercise not found")
        assert item.session_id is not None
        session = await self._get_session(user_id, item.session_id)
        suggestion = next(
            (
                s
                for s in await self._suggest(session)
                if s.session_exercise_id == session_exercise_id
            ),
            None,
        )
        if suggestion is None:
            raise InvalidOperationError("There is no weight suggestion for this exercise")
        if suggestion.target == WeightTarget.ROUTINE:
            await self._update_routine(user_id, suggestion)
        else:
            await self._update_exercise(session, suggestion)
        return AcceptedWeight(
            session_exercise_id=suggestion.session_exercise_id,
            exercise_id=suggestion.exercise_id,
            target=suggestion.target,
            target_weight_kg=suggestion.suggested_weight_kg,
        )

    async def _get_session(self, user_id: int, session_id: int) -> WorkoutSession:
        session = await self._sessions.get(user_id, session_id)
        if session is None:
            raise NotFoundError("Workout session not found")
        return session

    async def _suggest(self, session: WorkoutSession) -> list[WeightSuggestion]:
        routine = (
            await self._routines.get(session.user_id, session.routine_id)
            if session.routine_id is not None
            else None
        )
        paired, unplanned = pair_with_routine(session, routine)
        suggestions = _against_routine(paired)
        suggestions += await self._against_exercises(session, unplanned)
        order = {item.id: index for index, item in enumerate(session.exercises)}
        return sorted(suggestions, key=lambda s: order[s.session_exercise_id])

    async def _against_exercises(
        self, session: WorkoutSession, items: list[SessionExercise]
    ) -> list[WeightSuggestion]:
        """At most one suggestion per exercise, over all its sets and shown on its first item."""
        by_exercise: defaultdict[int, list[SessionExercise]] = defaultdict(list)
        for item in items:
            by_exercise[item.exercise_id].append(item)
        reached = {
            exercise_id: weight
            for exercise_id, group in by_exercise.items()
            if (weight := suggest_weight(None, [s for item in group for s in item.sets]))
        }
        if not reached:
            return []

        current: dict[int, float] = {
            e.id: e.working_weight_kg
            for e in await self._exercises.list_all(session.user_id)
            if e.id in reached and e.working_weight_kg is not None
        }
        if without_weight := reached.keys() - current.keys():
            previous = await self._sessions.previous_weights(
                session, without_weight, MIN_SETS_TO_SUGGEST
            )
            for exercise_id, weights in previous.items():
                if (weight := reached_weight(weights)) is not None:
                    current[exercise_id] = weight

        suggestions: list[WeightSuggestion] = []
        for exercise_id, weight in reached.items():
            if weight <= current.get(exercise_id, 0):
                continue
            first = by_exercise[exercise_id][0]
            assert first.id is not None
            suggestions.append(
                WeightSuggestion(
                    session_exercise_id=first.id,
                    exercise_id=exercise_id,
                    target=WeightTarget.EXERCISE,
                    current_weight_kg=current.get(exercise_id),
                    suggested_weight_kg=weight,
                )
            )
        return suggestions

    async def _update_routine(self, user_id: int, suggestion: WeightSuggestion) -> None:
        assert suggestion.routine_exercise_id is not None
        updated = await self._routines.set_target_weight(
            user_id, suggestion.routine_exercise_id, suggestion.suggested_weight_kg
        )
        if updated is None:
            raise NotFoundError("Routine exercise not found")

    async def _update_exercise(self, session: WorkoutSession, suggestion: WeightSuggestion) -> None:
        exercise = await self._exercises.get(session.user_id, suggestion.exercise_id)
        if exercise is None:
            raise NotFoundError("Exercise not found")
        exercise.working_weight_kg = suggestion.suggested_weight_kg
        await self._exercises.update(exercise)
        if suggestion.current_weight_kg is not None:
            # Other weights, such as warm-ups, stay as planned.
            await self._sessions.replace_planned_weight(
                session,
                suggestion.exercise_id,
                suggestion.current_weight_kg,
                suggestion.suggested_weight_kg,
            )


def _against_routine(
    paired: list[tuple[SessionExercise, RoutineExercise]],
) -> list[WeightSuggestion]:
    suggestions: list[WeightSuggestion] = []
    for item, planned in paired:
        weight = suggest_weight(planned.target_weight_kg, item.sets)
        if weight is None:
            continue
        assert item.id is not None and planned.id is not None
        suggestions.append(
            WeightSuggestion(
                session_exercise_id=item.id,
                exercise_id=item.exercise_id,
                target=WeightTarget.ROUTINE,
                routine_exercise_id=planned.id,
                current_weight_kg=planned.target_weight_kg,
                suggested_weight_kg=weight,
            )
        )
    return suggestions
