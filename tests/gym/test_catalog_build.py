import pytest

from aceso.gym.domain.entities import Equipment, ExerciseType, MuscleGroup
from aceso.gym.infrastructure.catalog.build import (
    EXCLUDED_MOBILITY,
    EXCLUDED_NO_MUSCLE,
    build_catalog,
    build_entry,
    git_blob_sha,
    map_equipment,
    map_muscles,
)
from tests.gym.catalog_factories import muscles, source_record

M = MuscleGroup


def test_builds_an_entry_in_our_own_format() -> None:
    entry = build_entry(source_record())
    credits = entry.pop("credits")
    assert entry == {
        "id": "wger-1",
        "name": "Press de banca",
        "name_en": "Bench Press",
        "muscle_group": "chest",
        "secondary_muscles": ["triceps"],
        "equipment": "barbell",
        "exercise_type": "compound",
        "instructions": "1. Baja la barra.\n2. Empuja.",
        "machine_name": False,
        "machine_instructions": True,
        "images": ["thumb", "card", "animation"],
    }
    assert [credit["covers"] for credit in credits] == [["name"], ["instructions"]]
    assert credits[0]["work"]["author"] == "ana (wger.de)" and credits[0]["based_on"] is None
    assert credits[1]["work"]["license"] == "CC-BY-SA-4.0"
    assert credits[1]["based_on"]["license"] == "CC-BY-SA-3.0"


@pytest.mark.parametrize(
    ("worked", "pattern", "expected"),
    [
        # Fine-grained muscles collapse; the primary and unmappable ones are dropped.
        (
            muscles(["lats"], ["traps", "biceps", "adductors", "lower_back"]),
            "row",
            (M.BACK, [M.BICEPS]),
        ),
        (muscles(["quads"], ["obliques", "abs"]), "squat", (M.QUADRICEPS, [M.ABS])),
        # An unmappable first primary falls through to the next one, then to the source tag.
        (muscles(["adductors", "glutes"]), "sumo", (M.GLUTES, [])),
        (
            muscles(["adductors"], ["glutes"], tag=["quads"]),
            "adduction",
            (M.QUADRICEPS, [M.GLUTES]),
        ),
        # Ties: the usual group of the pattern, then the source tag, then the order.
        (muscles(["glutes", "quads"], tag=["glutes"]), "lunge", (M.QUADRICEPS, [M.GLUTES])),
        (muscles(["glutes", "traps"], tag=["traps"]), "clean", (M.BACK, [M.GLUTES])),
        (muscles(["glutes", "traps"], tag=["quads"]), None, (M.GLUTES, [M.BACK])),
    ],
)
def test_maps_muscles(worked: dict, pattern: str | None, expected: tuple) -> None:
    record = source_record(muscles=worked, movement={"kind": "compound", "pattern": pattern})
    assert map_muscles(record) == expected


@pytest.mark.parametrize(
    ("items", "expected"),
    [
        (["smith_machine", "bench"], Equipment.MACHINE),
        (["bench", "ez_bar"], Equipment.BARBELL),
        (["barbell", "plate"], Equipment.BARBELL),
        (["machine", "cable"], Equipment.MACHINE),
        (["bodyweight", "band", "mat"], Equipment.BAND),
        (["dumbbell", "bodyweight", "ball", "mat"], Equipment.DUMBBELL),
        (["bodyweight", "ball"], Equipment.BODYWEIGHT),
        (["pullup_bar"], Equipment.BODYWEIGHT),
        (["bench"], Equipment.BODYWEIGHT),
        (["plate"], Equipment.OTHER),
    ],
)
def test_picks_the_main_load_as_equipment(items: list[str], expected: Equipment) -> None:
    assert map_equipment(source_record(equipment=items)) is expected


def test_unknown_equipment_stops_the_build() -> None:
    with pytest.raises(ValueError, match="sled"):
        map_equipment(source_record(equipment=["sled"]))


def test_cardio_becomes_its_own_group_and_type() -> None:
    entry = build_entry(
        source_record(
            movement={"kind": "cardio", "pattern": None},
            equipment=["machine", "bodyweight"],
            muscles=muscles([], tag=["quads"]),
        )
    )
    assert entry["muscle_group"] == MuscleGroup.CARDIO
    assert entry["exercise_type"] == ExerciseType.CARDIO
    assert entry["equipment"] == Equipment.CARDIO_MACHINE
    assert entry["secondary_muscles"] == ["quadriceps"]


def test_excludes_mobility_and_entries_without_a_known_muscle() -> None:
    stretch = source_record("a-1", movement={"kind": "mobility", "pattern": "stretch"})
    unknown = source_record("a-2", muscles=muscles(["neck"], tag=["neck"]))
    entries, excluded = build_catalog([stretch, unknown, source_record("a-3")])
    assert [entry["id"] for entry in entries] == ["a-3"]
    assert excluded == {EXCLUDED_MOBILITY: ["a-1"], EXCLUDED_NO_MUSCLE: ["a-2"]}


def test_repeated_names_are_renamed_or_stop_the_build() -> None:
    twin = {"en": "Medicine ball twist", "es": "Abdominales rusas"}
    entries, _ = build_catalog(
        [source_record("wger-1089", name=twin), source_record("wger-1193", name=twin)]
    )
    names = [entry["name"] for entry in entries]
    assert names == ["Abdominales rusas con balón medicinal", "Abdominales rusas"]
    accented = {"en": "x", "es": "PRESS de bánca"}
    with pytest.raises(ValueError, match="Repeated names"):
        build_catalog([source_record("a-1"), source_record("a-2", name=accented)])


def test_uses_the_description_without_steps_and_a_still_without_animation() -> None:
    record = source_record(
        steps={}, images={kind: f"images/wger-1/{kind}.webp" for kind in ("thumb", "still")}
    )
    entry = build_entry(record)
    assert entry["instructions"] == "Descripción."
    assert entry["machine_instructions"] is False
    assert entry["images"] == ["thumb", "still"]
    # Name and description come from the same work, so one credit covers both.
    assert [credit["covers"] for credit in entry["credits"]] == [["name", "instructions"]]
    assert build_entry(source_record(images=None))["images"] == []


@pytest.mark.parametrize(
    "record",
    [
        source_record("../evil"),
        source_record(images={"thumb": "images/../../etc/passwd"}),
    ],
)
def test_rejects_unsafe_ids_and_paths(record: dict) -> None:
    with pytest.raises(ValueError):
        build_entry(record)


def test_git_blob_sha() -> None:
    # `printf 'hello\n' | git hash-object --stdin`
    assert git_blob_sha(b"hello\n") == "ce013625030ba8dba906f756967f9e9ca394464a"
