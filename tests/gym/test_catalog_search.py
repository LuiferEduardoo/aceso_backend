import pytest

from aceso.gym.domain.catalog import CatalogFilters
from aceso.gym.domain.entities import Equipment, ExerciseType, MuscleGroup
from aceso.gym.infrastructure.catalog.memory import InMemoryExerciseCatalog
from tests.gym.catalog_factories import make_entry

CATALOG = InMemoryExerciseCatalog(
    [
        make_entry("press", "Press de banca con barra", "Barbell Bench Press"),
        make_entry(
            "incline", "Press inclinado", "Incline Bench Press", equipment=Equipment.DUMBBELL
        ),
        make_entry(
            "curl",
            "Curl de bíceps",
            "Biceps Curl",
            muscle_group=MuscleGroup.BICEPS,
            exercise_type=ExerciseType.ISOLATION,
        ),
        make_entry("ext", "Extensión en banco (press)", "Bench Extension"),
        make_entry("squat", "Sentadilla", "Squat", muscle_group=MuscleGroup.QUADRICEPS),
    ]
)


async def ids(text: str | None = None, limit: int = 10, offset: int = 0, **filters) -> list[str]:
    page = await CATALOG.search(CatalogFilters(text, **filters), limit=limit, offset=offset)
    return [entry.id for entry in page.items]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("BICEPS", ["curl"]),
        ("bíceps curl", ["curl"]),  # any order, with or without accents
        ("bench press", ["press", "incline", "ext"]),
        ("banca press", ["press"]),
        ("press para banca con la barra", ["press"]),  # connectors are ignored
        ("sentadillas", ["squat"]),  # plurals too
        ("press inclinado", ["incline"]),
        ("dominadas", []),
        ("(press)", ["press", "incline", "ext"]),  # names that start with it go first
    ],
)
async def test_text_search(text: str, expected: list[str]) -> None:
    assert await ids(text) == expected


async def test_exact_and_prefix_matches_go_first() -> None:
    assert await ids("press") == ["press", "incline", "ext"]
    assert (await ids("bench extension"))[0] == "ext"


async def test_filters_combine() -> None:
    assert await ids(muscle_group=MuscleGroup.BICEPS) == ["curl"]
    assert await ids(equipment=Equipment.DUMBBELL) == ["incline"]
    assert await ids(exercise_type=ExerciseType.ISOLATION) == ["curl"]
    assert await ids("press", equipment=Equipment.DUMBBELL) == ["incline"]
    assert await ids("press", muscle_group=MuscleGroup.BICEPS) == []


async def test_paging_covers_everything_once_with_the_full_total() -> None:
    everything = await ids()
    assert everything == ["curl", "ext", "press", "incline", "squat"]
    page = await CATALOG.search(CatalogFilters(), limit=2, offset=2)
    assert ([e.id for e in page.items], page.total) == (["press", "incline"], 5)
    assert await ids(limit=2, offset=10) == []


async def test_get() -> None:
    entry = await CATALOG.get("squat")
    assert entry is not None and entry.name == "Sentadilla"
    assert await CATALOG.get("nope") is None
