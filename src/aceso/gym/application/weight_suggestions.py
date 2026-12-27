from aceso.gym.domain.entities import RoutineExercise
from aceso.gym.domain.ports import RoutineRepository, WorkoutSessionRepository
from aceso.gym.domain.progression import WeightSuggestion, suggest_weights
from aceso.shared.domain.errors import InvalidOperationError, NotFoundError


class WeightSuggestionService:
    """Suggest raising a routine's target weights; they only change when the user accepts."""

    def __init__(self, sessions: WorkoutSessionRepository, routines: RoutineRepository) -> None:
        self._sessions = sessions
        self._routines = routines

    async def list_for_session(self, user_id: int, session_id: int) -> list[WeightSuggestion]:
        session = await self._sessions.get(user_id, session_id)
        if session is None:
            raise NotFoundError("Workout session not found")
        if session.routine_id is None:
            return []
        routine = await self._routines.get(user_id, session.routine_id)
        return suggest_weights(session, routine) if routine else []

    async def accept(self, user_id: int, session_exercise_id: int) -> RoutineExercise:
        """Apply the suggestion, recomputed from the logged sets, to the routine exercise."""
        item = await self._sessions.get_exercise(user_id, session_exercise_id)
        if item is None:
            raise NotFoundError("Session exercise not found")
        assert item.session_id is not None
        suggestions = await self.list_for_session(user_id, item.session_id)
        suggestion = next(
            (s for s in suggestions if s.session_exercise_id == session_exercise_id), None
        )
        if suggestion is None:
            raise InvalidOperationError("There is no weight suggestion for this exercise")
        updated = await self._routines.set_target_weight(
            user_id, suggestion.routine_exercise_id, suggestion.suggested_weight_kg
        )
        if updated is None:
            raise NotFoundError("Routine exercise not found")
        return updated
