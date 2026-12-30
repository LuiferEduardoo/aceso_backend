import hashlib
from typing import Any

from aceso.gym.domain.catalog import CatalogEntry, CatalogImageKind
from aceso.gym.domain.entities import Equipment, ExerciseType, MuscleGroup
from aceso.gym.infrastructure.catalog.images import CatalogImage, ImageManifest


def make_entry(entry_id: str, name: str, name_en: str = "", **overrides: Any) -> CatalogEntry:
    fields: dict[str, Any] = {
        "version": "1.0",
        "muscle_group": MuscleGroup.CHEST,
        "secondary_muscles": (),
        "equipment": Equipment.BARBELL,
        "exercise_type": ExerciseType.COMPOUND,
    }
    return CatalogEntry(id=entry_id, name=name, name_en=name_en or name, **(fields | overrides))


def webp(payload: bytes) -> bytes:
    return b"RIFF\x00\x00\x00\x00WEBP" + payload


def make_manifest(files: dict[tuple[str, str], bytes]) -> ImageManifest:
    return ImageManifest(
        version="1.0",
        source_url="https://cdn.test/release/",
        images=tuple(
            CatalogImage(
                entry_id, CatalogImageKind(kind), len(data), hashlib.sha256(data).hexdigest()
            )
            for (entry_id, kind), data in files.items()
        ),
    )


def source_record(record_id: str = "wger-1", **overrides: Any) -> dict[str, Any]:
    """An upstream record with only the fields the build reads."""
    source = {
        "source": "wger",
        "author": "ana (wger.de)",
        "license": "CC-BY-SA-3.0",
        "url": "https://wger.de/en/exercise/1/view/",
    }
    machine = {
        "status": "machine",
        "source": "open-exercises-3d",
        "author": "open-exercises-3d (AI-assisted)",
        "license": "CC-BY-SA-4.0",
        "based_on": source,
    }
    record: dict[str, Any] = {
        "id": record_id,
        "name": {"en": "Bench Press", "es": "Press de banca"},
        "steps": {"es": ["Baja la barra.", "Empuja."]},
        "description": {"es": "Descripción."},
        "muscles": muscles(["chest"], ["triceps"]),
        "equipment": ["barbell", "bench"],
        "movement": {"kind": "compound", "pattern": "bench press"},
        "images": {
            kind: f"images/{record_id}/{kind}.webp" for kind in ("thumb", "card", "animation")
        },
        "origin": source,
        "provenance": {
            "name": {"es": {"status": "source", **source}},
            "steps": {"es": machine},
            "description": {"es": {"status": "source", **source}},
        },
    }
    return record | overrides


def muscles(
    primary: list[str], secondary: list[str] | None = None, tag: list[str] | None = None
) -> dict[str, Any]:
    return {
        "primary": primary,
        "secondary": secondary or [],
        "source_tag": {"primary": tag or [], "secondary": []},
    }
