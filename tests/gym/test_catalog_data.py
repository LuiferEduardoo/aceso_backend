"""The catalog file shipped with the app: every entry must be usable as an exercise."""

import json
import re
from typing import Any

import pytest

from aceso.gym.domain.catalog import CatalogEntry, CatalogImageKind, CatalogText
from aceso.gym.domain.entities import Equipment, ExerciseType, MuscleGroup
from aceso.gym.infrastructure.catalog.images import packaged_manifest
from aceso.gym.infrastructure.catalog.memory import (
    data_file,
    entry_from_json,
    normalize_text,
    packaged_catalog,
)

LICENSES = {"CC-BY-SA-4.0", "CC-BY-SA-3.0", "CC0-1.0", "MIT"}


@pytest.fixture(scope="module")
def raw() -> dict[str, Any]:
    return json.loads(data_file("exercises.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def entries(raw: dict[str, Any]) -> list[CatalogEntry]:
    return [entry_from_json(entry, raw["version"]) for entry in raw["exercises"]]


def test_every_entry_is_a_valid_exercise(entries: list[CatalogEntry]) -> None:
    assert len(entries) == 507
    for entry in entries:
        exercise = entry.to_exercise(user_id=1)
        assert exercise.muscle_errors() == [], entry.id
        assert 1 <= len(entry.name) <= 100, entry.id
        assert entry.name == entry.name.strip() and entry.name_en, entry.id
        assert entry.instructions, entry.id


def test_ids_and_names_are_unique(entries: list[CatalogEntry]) -> None:
    assert len({entry.id for entry in entries}) == len(entries)
    assert len({normalize_text(entry.name) for entry in entries}) == len(entries)
    assert all(re.fullmatch(r"[a-z0-9-]+", entry.id) for entry in entries)


def test_cardio_type_and_group_go_together(entries: list[CatalogEntry]) -> None:
    for entry in entries:
        is_cardio = entry.exercise_type is ExerciseType.CARDIO
        assert is_cardio == (entry.muscle_group is MuscleGroup.CARDIO), entry.id
        assert entry.equipment is not Equipment.CARDIO_MACHINE or is_cardio, entry.id


def test_images_match_the_manifest(entries: list[CatalogEntry]) -> None:
    manifest = packaged_manifest()
    listed = {(image.catalog_id, image.kind) for image in manifest.images}
    assert {(entry.id, kind) for entry in entries for kind in entry.images} == listed
    assert {entry.version for entry in entries} == {manifest.version}
    assert manifest.source_url.startswith("https://") and manifest.version in manifest.source_url
    assert all(re.fullmatch(r"[0-9a-f]{64}", image.sha256) for image in manifest.images)
    for entry in entries:
        moving = {CatalogImageKind.ANIMATION, CatalogImageKind.STILL} & entry.images
        assert len(moving) == (1 if entry.images else 0), entry.id


def test_every_text_is_credited(entries: list[CatalogEntry]) -> None:
    for entry in entries:
        covered = [text for credit in entry.credits for text in credit.covers]
        assert sorted(covered) == sorted(CatalogText), entry.id
        works = [credit.work for credit in entry.credits]
        works += [credit.based_on for credit in entry.credits if credit.based_on]
        for work in works:
            assert work.author and work.source, entry.id
            assert work.license in LICENSES and work.url.startswith("https://"), entry.id


def test_licences_ship_next_to_the_data(raw: dict[str, Any]) -> None:
    assert raw["license"] == "CC-BY-SA-4.0"
    attribution = data_file("ATTRIBUTION.md").read_text(encoding="utf-8")
    for text in ("CC BY-SA 4.0", "adaptation", "Changes made", "Z-Anatomy", "BodyParts3D"):
        assert text in attribution
    for name in re.findall(r"`(licenses/[^`]+)`", attribution):
        assert data_file(name).read_text(encoding="utf-8")


async def test_packaged_catalog_is_loaded_once(entries: list[CatalogEntry]) -> None:
    catalog = packaged_catalog()
    assert catalog is packaged_catalog()
    assert await catalog.get("wger-91") == next(e for e in entries if e.id == "wger-91")
