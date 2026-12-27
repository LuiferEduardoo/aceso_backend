from datetime import date
from typing import Protocol

from aceso.gym.domain.entities import (
    Exercise,
    ExerciseHistoryEntry,
    ExerciseSet,
    Routine,
    RoutineExercise,
    SessionExercise,
    WorkoutSession,
)


class ExerciseRepository(Protocol):
    async def add(self, exercise: Exercise) -> Exercise: ...

    async def get(self, user_id: int, exercise_id: int) -> Exercise | None: ...

    async def list_all(self, user_id: int) -> list[Exercise]: ...

    async def update(self, exercise: Exercise) -> Exercise: ...

    async def delete(self, exercise: Exercise) -> None: ...


class RoutineRepository(Protocol):
    async def add(self, routine: Routine) -> Routine: ...

    async def get(self, user_id: int, routine_id: int) -> Routine | None: ...

    async def list_all(self, user_id: int) -> list[Routine]: ...

    async def update(self, routine: Routine) -> Routine:
        """Persist name/description and replace the routine exercises."""
        ...

    async def set_target_weight(
        self, user_id: int, routine_exercise_id: int, weight_kg: float
    ) -> RoutineExercise | None:
        """Change only the target weight of one routine exercise; None if it is not the user's."""
        ...

    async def delete(self, routine: Routine) -> None: ...


class WorkoutSessionRepository(Protocol):
    async def add(self, session: WorkoutSession) -> WorkoutSession:
        """Insert the session with its nested exercises, sets and intervals."""
        ...

    async def get(self, user_id: int, session_id: int) -> WorkoutSession | None: ...

    async def list_range(self, user_id: int, start: date, end: date) -> list[WorkoutSession]: ...

    async def list_exercise_history(
        self,
        user_id: int,
        exercise_id: int,
        *,
        start: date | None,
        end: date | None,
        limit: int,
        offset: int,
    ) -> list[ExerciseHistoryEntry]:
        """Newest first; only entries with completed sets, carrying just those sets."""
        ...

    async def update(self, session: WorkoutSession) -> WorkoutSession:
        """Persist the session's own fields (not its exercises)."""
        ...

    async def delete(self, session: WorkoutSession) -> None: ...

    async def add_exercise(self, session_id: int, item: SessionExercise) -> SessionExercise: ...

    async def get_exercise(
        self, user_id: int, session_exercise_id: int
    ) -> SessionExercise | None: ...

    async def delete_exercise(self, user_id: int, session_exercise_id: int) -> None: ...

    async def add_set(self, session_exercise_id: int, exercise_set: ExerciseSet) -> ExerciseSet: ...

    async def get_set(self, user_id: int, set_id: int) -> ExerciseSet | None: ...

    async def update_set(self, user_id: int, exercise_set: ExerciseSet) -> ExerciseSet:
        """Persist set fields and replace its intervals."""
        ...

    async def delete_set(self, user_id: int, set_id: int) -> None: ...


class ImageDownloader(Protocol):
    async def download(self, url: str, max_bytes: int) -> bytes:
        """Fetch a user-supplied (untrusted) URL; implementations must prevent SSRF."""
        ...
