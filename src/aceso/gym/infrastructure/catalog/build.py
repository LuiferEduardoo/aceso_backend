"""Maintenance: rebuild the packaged catalog from the pinned open-exercises-3d release.

    uv run python -I -m aceso.gym.infrastructure.catalog.build --work-dir <empty directory>

Upstream files are untrusted input: they are only parsed as JSON or hashed, never executed
(`-I` also keeps the working directory out of the import path). Each download is checked
against the git tree of the pinned commit. The output is deterministic, so running it again
for the same release must leave no diff.
"""

import argparse
import asyncio
import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import httpx

from aceso.gym.domain.catalog import CatalogImageKind
from aceso.gym.domain.entities import Equipment, ExerciseType, MuscleGroup
from aceso.gym.infrastructure.catalog.images import ReleaseDownloader, is_webp
from aceso.gym.infrastructure.catalog.memory import normalize_text

VERSION = "1.2.0"
# What the tag points to. A moved tag would serve files that no longer match this tree.
COMMIT = "2e71b32c9f78c1c9302772638204fbfafae1e86c"
REPOSITORY = "yupipi93/open-exercises-3d"
SOURCE_URL = f"https://cdn.jsdelivr.net/gh/{REPOSITORY}@{VERSION}/"
TREE_URL = f"https://api.github.com/repos/{REPOSITORY}/git/trees/{COMMIT}?recursive=1"
SOURCE_DATA = "data/exercises.json"
DATA_DIR = Path(__file__).parent / "data"
CONCURRENCY = 8
MAX_NAME_LENGTH = 100

MUSCLES: Mapping[str, MuscleGroup] = {
    "chest": MuscleGroup.CHEST,
    "lats": MuscleGroup.BACK,
    "upper_back": MuscleGroup.BACK,
    "lower_back": MuscleGroup.BACK,
    "traps": MuscleGroup.BACK,
    "shoulders": MuscleGroup.SHOULDERS,
    "biceps": MuscleGroup.BICEPS,
    "triceps": MuscleGroup.TRICEPS,
    "forearms": MuscleGroup.FOREARMS,
    "abs": MuscleGroup.ABS,
    "obliques": MuscleGroup.ABS,
    "quads": MuscleGroup.QUADRICEPS,
    "hamstrings": MuscleGroup.HAMSTRINGS,
    "glutes": MuscleGroup.GLUTES,
    "calves": MuscleGroup.CALVES,
}
# Upstream ties glutes with these muscles; pick the one people file the movement under.
PRIMARY_BY_PATTERN = {"lunge": "quads", "deadlift": "lower_back"}

# In order of preference: the main load wins over what only supports the body.
EQUIPMENT: Mapping[str, Equipment] = {
    "machine": Equipment.MACHINE,
    "smith_machine": Equipment.MACHINE,
    "barbell": Equipment.BARBELL,
    "ez_bar": Equipment.BARBELL,
    "dumbbell": Equipment.DUMBBELL,
    "kettlebell": Equipment.KETTLEBELL,
    "cable": Equipment.CABLE,
    "band": Equipment.BAND,
    "plate": Equipment.OTHER,
    "bodyweight": Equipment.BODYWEIGHT,
    "pullup_bar": Equipment.BODYWEIGHT,
    "ball": Equipment.OTHER,
    "bench": Equipment.BODYWEIGHT,
    "mat": Equipment.BODYWEIGHT,
}
# Entries whose upstream list is wrong, or says "ball" for both fitballs and medicine balls.
EQUIPMENT_OVERRIDES = {
    "everkinetic-383": Equipment.BODYWEIGHT,  # chin-ups, tagged barbell
    "everkinetic-1013": Equipment.OTHER,  # medicine ball
    "everkinetic-1019": Equipment.OTHER,  # medicine ball
    "wger-279": Equipment.OTHER,  # hand gripper
    "wger-976": Equipment.OTHER,  # medicine ball
    "wger-1089": Equipment.OTHER,  # medicine ball
    "wger-1100": Equipment.OTHER,  # medicine ball
    "wger-1143": Equipment.MACHINE,  # back extension machine, tagged bench
    "wger-1573": Equipment.OTHER,  # ab wheel
    "wger-1582": Equipment.DUMBBELL,  # tagged barbell too
    "wger-1641": Equipment.KETTLEBELL,  # tagged dumbbell too
    "wger-1735": Equipment.MACHINE,  # leg press, tagged bench
}

# Repeated names get what tells the exercises apart; the last two only fix the wording.
NAME_OVERRIDES = {
    "everkinetic-167": "Press de hombro de pie con mancuerna a un brazo",
    "wger-76": "Press de banca con agarre cerrado (ancho de hombros)",
    "everkinetic-350": "Press inclinado con mancuernas (banco a 45°)",
    "wger-366": "Curl femoral sentado (muslos sujetos)",
    "wger-367": "Curl femoral de pie (muslo apoyado)",
    "gw-neutral-pulldown-upright": "Jalón al pecho con agarre neutro (torso erguido)",
    "wger-1448": "Curl inclinado con mancuernas (banco a 60°)",
    "wger-1089": "Abdominales rusas con balón medicinal",
    "wger-1186": "Remo a un brazo en polea (torso inclinado)",
    "wger-1695": "Dominadas pronas (agarre ancho)",
    "wger-1744": "Elevación lateral en máquina (codos a 90°)",
    "wger-927": "Flexiones en TRX",
    "wger-1112": "Flexiones declinadas",
}

EXCLUDED_MOBILITY = "mobility"
EXCLUDED_NO_MUSCLE = "no mappable primary muscle"
_TYPES = {"compound": ExerciseType.COMPOUND, "isolation": ExerciseType.ISOLATION}
_ID_PATTERN = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")


def exclusion_reason(record: Mapping[str, Any]) -> str | None:
    if record["movement"]["kind"] == "mobility":
        return EXCLUDED_MOBILITY
    if record["movement"]["kind"] != "cardio" and primary_muscle(record) is None:
        return EXCLUDED_NO_MUSCLE
    return None


def primary_muscle(record: Mapping[str, Any]) -> MuscleGroup | None:
    muscles = record["muscles"]
    tagged = muscles["source_tag"]["primary"]
    candidates = [muscle for muscle in muscles["primary"] if muscle in MUSCLES]
    if not candidates:
        candidates = [muscle for muscle in tagged if muscle in MUSCLES]
    if not candidates:
        return None
    preferred = PRIMARY_BY_PATTERN.get(record["movement"]["pattern"] or "")
    if preferred in candidates:
        return MUSCLES[preferred]
    # Upstream lists ties alphabetically; its original tag says which one matters most.
    return MUSCLES[next((muscle for muscle in tagged if muscle in candidates), candidates[0])]


def map_muscles(record: Mapping[str, Any]) -> tuple[MuscleGroup, list[MuscleGroup]]:
    muscles = record["muscles"]
    primary = (
        MuscleGroup.CARDIO if record["movement"]["kind"] == "cardio" else primary_muscle(record)
    )
    if primary is None:
        raise ValueError(f"{record['id']} has no mappable primary muscle")
    worked = [*muscles["primary"], *muscles["secondary"]]
    if not worked:
        worked = [*muscles["source_tag"]["primary"], *muscles["source_tag"]["secondary"]]
    mapped = dict.fromkeys(MUSCLES[muscle] for muscle in worked if muscle in MUSCLES)
    mapped.pop(primary, None)
    return primary, list(mapped)


def map_equipment(record: Mapping[str, Any]) -> Equipment:
    if override := EQUIPMENT_OVERRIDES.get(record["id"]):
        return override
    items = record["equipment"]
    if unknown := set(items) - set(EQUIPMENT):
        raise ValueError(f"{record['id']} uses unknown equipment {sorted(unknown)}")
    mapped = next((EQUIPMENT[item] for item in EQUIPMENT if item in items), Equipment.OTHER)
    if mapped is Equipment.MACHINE and record["movement"]["kind"] == "cardio":
        return Equipment.CARDIO_MACHINE
    return mapped


def map_type(record: Mapping[str, Any]) -> ExerciseType:
    kind = record["movement"]["kind"]
    return ExerciseType.CARDIO if kind == "cardio" else _TYPES[kind]


def _instructions(record: Mapping[str, Any]) -> tuple[str | None, Mapping[str, Any] | None]:
    """Numbered Spanish steps (or the description when there are none) and their provenance."""
    if steps := record["steps"].get("es"):
        text = "\n".join(f"{number}. {step.strip()}" for number, step in enumerate(steps, 1))
        return text, record["provenance"]["steps"]["es"]
    if description := record["description"].get("es"):
        return description.strip(), record["provenance"]["description"]["es"]
    return None, None


def _is_machine_made(provenance: Mapping[str, Any]) -> bool:
    # "machine" was written or translated by an AI model, "project" was written with AI help.
    return provenance["status"] in ("machine", "project")


def _work(raw: Mapping[str, Any], fallback_url: str) -> dict[str, str]:
    return {
        "source": raw["source"],
        "author": raw["author"],
        "license": raw["license"],
        "url": raw.get("url") or fallback_url,
    }


def _credit(provenance: Mapping[str, Any], origin: Mapping[str, Any]) -> dict[str, Any]:
    project_url = f"https://github.com/{REPOSITORY}"
    based_on = provenance.get("based_on")
    if based_on is None and provenance["status"] != "source" and origin["source"] != "gym-week":
        # Upstream leaves the original of a translated name implicit: it is the record's origin.
        based_on = origin
    return {
        "work": _work(provenance, project_url),
        "based_on": _work(based_on, origin.get("url") or project_url) if based_on else None,
    }


def _credits(record: Mapping[str, Any], instructions: Mapping[str, Any] | None) -> list[Any]:
    origin = record["origin"]
    name = _credit(record["provenance"]["name"]["es"], origin)
    if instructions is None:
        return [{"covers": ["name"], **name}]
    steps = _credit(instructions, origin)
    if name == steps:
        return [{"covers": ["name", "instructions"], **name}]
    return [{"covers": ["name"], **name}, {"covers": ["instructions"], **steps}]


def image_kinds(record: Mapping[str, Any]) -> list[CatalogImageKind]:
    images = record["images"] or {}
    kinds = [kind for kind in CatalogImageKind if images.get(kind.value)]
    if CatalogImageKind.ANIMATION in kinds and CatalogImageKind.STILL in kinds:
        kinds.remove(CatalogImageKind.STILL)
    for kind in kinds:
        if images[kind.value] != f"images/{record['id']}/{kind.value}.webp":
            raise ValueError(f"{record['id']} has an unexpected image path")
    return kinds


def build_entry(record: Mapping[str, Any]) -> dict[str, Any]:
    if not _ID_PATTERN.fullmatch(record["id"]):
        raise ValueError(f"Unsafe id {record['id']!r}")
    primary, secondary = map_muscles(record)
    instructions, provenance = _instructions(record)
    return {
        "id": record["id"],
        "name": NAME_OVERRIDES.get(record["id"], record["name"]["es"].strip()),
        "name_en": record["name"]["en"].strip(),
        "muscle_group": primary.value,
        "secondary_muscles": [muscle.value for muscle in secondary],
        "equipment": map_equipment(record).value,
        "exercise_type": map_type(record).value,
        "instructions": instructions,
        "machine_name": _is_machine_made(record["provenance"]["name"]["es"]),
        "machine_instructions": provenance is not None and _is_machine_made(provenance),
        "images": [kind.value for kind in image_kinds(record)],
        "credits": _credits(record, provenance),
    }


def ensure_unique_names(entries: Iterable[Mapping[str, Any]]) -> None:
    by_name: defaultdict[str, list[str]] = defaultdict(list)
    for entry in entries:
        if not 1 <= len(entry["name"]) <= MAX_NAME_LENGTH:
            raise ValueError(f"{entry['id']} has a name of {len(entry['name'])} characters")
        by_name[normalize_text(entry["name"])].append(entry["id"])
    if repeated := [ids for ids in by_name.values() if len(ids) > 1]:
        raise ValueError(f"Repeated names, add them to NAME_OVERRIDES: {repeated}")


def build_catalog(
    records: Iterable[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, list[str]]]:
    """The included entries, sorted by id, and the excluded ids by reason."""
    entries: list[dict[str, Any]] = []
    excluded: defaultdict[str, list[str]] = defaultdict(list)
    for record in records:
        if reason := exclusion_reason(record):
            excluded[reason].append(record["id"])
        else:
            entries.append(build_entry(record))
    entries.sort(key=lambda entry: entry["id"])
    ensure_unique_names(entries)
    return entries, dict(excluded)


def git_blob_sha(content: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(content) + content, usedforsecurity=False).hexdigest()


class ReleaseFiles:
    """Files of the pinned release, cached in the work directory and checked against git."""

    def __init__(
        self, work_dir: Path, tree: Mapping[str, Mapping[str, Any]], downloader: ReleaseDownloader
    ) -> None:
        self._work_dir = work_dir
        self._tree = tree
        self._downloader = downloader

    async def read(self, path: str) -> bytes:
        blob = self._tree[path]
        cached = self._work_dir / blob["sha"]
        if cached.is_file():
            content = cached.read_bytes()
        else:
            content = await self._downloader.fetch(path, blob["size"])
        if git_blob_sha(content) != blob["sha"]:
            raise ValueError(f"{path} is not the file of commit {COMMIT}")
        cached.write_bytes(content)
        return content


async def _fetch_tree() -> dict[str, Mapping[str, Any]]:
    async with httpx.AsyncClient(timeout=60) as client:
        response = (await client.get(TREE_URL)).raise_for_status().json()
    if response["truncated"]:
        raise ValueError("GitHub returned a truncated tree")
    return {item["path"]: item for item in response["tree"] if item["type"] == "blob"}


async def _image_manifest(entries: Iterable[Mapping[str, Any]], files: ReleaseFiles) -> Any:
    semaphore = asyncio.Semaphore(CONCURRENCY)

    async def describe(entry_id: str, kind: str) -> list[Any]:
        path = f"images/{entry_id}/{kind}.webp"
        async with semaphore:
            content = await files.read(path)
        if not is_webp(content):
            raise ValueError(f"{path} is not a WebP image")
        return [len(content), hashlib.sha256(content).hexdigest()]

    pairs = [(entry["id"], kind) for entry in entries for kind in entry["images"]]
    described = await asyncio.gather(*(describe(*pair) for pair in pairs))
    images: defaultdict[str, dict[str, Any]] = defaultdict(dict)
    for (entry_id, kind), description in zip(pairs, described, strict=True):
        images[entry_id][kind] = description
    return images


def _compact(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _write_exercises(entries: list[dict[str, Any]]) -> None:
    # One entry per line keeps the diffs of a new release readable.
    lines = ",\n".join(_compact(entry) for entry in entries)
    header = f'"version":{_compact(VERSION)},"license":"CC-BY-SA-4.0"'
    (DATA_DIR / "exercises.json").write_text(
        f'{{{header},"exercises":[\n{lines}\n]}}\n', encoding="utf-8"
    )


def _write_manifest(images: Mapping[str, Any]) -> None:
    lines = ",\n".join(f"{_compact(entry_id)}:{_compact(images[entry_id])}" for entry_id in images)
    header = f'"version":{_compact(VERSION)},"source_url":{_compact(SOURCE_URL)}'
    (DATA_DIR / "images.json").write_text(
        f'{{{header},"images":{{\n{lines}\n}}}}\n', encoding="utf-8"
    )


async def build(work_dir: Path) -> None:
    tree = await _fetch_tree()
    async with ReleaseDownloader(SOURCE_URL) as downloader:
        files = ReleaseFiles(work_dir, tree, downloader)
        source = json.loads(await files.read(SOURCE_DATA))
        entries, excluded = build_catalog(source["exercises"])
        images = await _image_manifest(entries, files)
    _write_exercises(entries)
    _write_manifest(images)
    print(f"Included {len(entries)} of {len(source['exercises'])} exercises")
    for reason, ids in excluded.items():
        print(f"Excluded {len(ids)}: {reason}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Rebuild the packaged exercise catalog.")
    parser.add_argument("--work-dir", type=Path, required=True, help="download cache (about 55 MB)")
    work_dir: Path = parser.parse_args().work_dir
    work_dir.mkdir(parents=True, exist_ok=True)
    asyncio.run(build(work_dir))


if __name__ == "__main__":
    main()
