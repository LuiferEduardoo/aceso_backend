"""Copy the catalog images from the pinned upstream release into the app's file storage.

Every file is checked against the manifest packaged with the catalog (size and SHA-256), so
the result never depends on what upstream serves later. A file already stored intact is
skipped, which makes the import idempotent and resumable.
"""

import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from types import TracebackType
from typing import Any, Self

import httpx

from aceso.gym.domain.catalog import CatalogImageKind, catalog_image_key
from aceso.gym.infrastructure.catalog.memory import data_file
from aceso.shared.domain.storage import FileStorage

DOWNLOAD_ATTEMPTS = 4
DOWNLOAD_TIMEOUT_S = 30.0
_RETRIED_STATUS = {408, 425, 429, 500, 502, 503, 504}


class ImageRejectedError(Exception):
    """One image could not be fetched or is not the expected file."""


class StorageUnavailableError(Exception):
    """The storage itself failed: retrying the remaining images would be pointless."""


@dataclass(frozen=True, slots=True)
class CatalogImage:
    catalog_id: str
    kind: CatalogImageKind
    size: int
    sha256: str

    @property
    def source_path(self) -> str:
        return f"images/{self.catalog_id}/{self.kind.value}.webp"


@dataclass(frozen=True, slots=True)
class ImageManifest:
    version: str
    source_url: str
    images: tuple[CatalogImage, ...]

    @property
    def total_bytes(self) -> int:
        return sum(image.size for image in self.images)


def manifest_from_json(raw: dict[str, Any]) -> ImageManifest:
    return ImageManifest(
        version=raw["version"],
        source_url=raw["source_url"],
        images=tuple(
            CatalogImage(catalog_id, CatalogImageKind(kind), size, sha256)
            for catalog_id, kinds in raw["images"].items()
            for kind, (size, sha256) in kinds.items()
        ),
    )


def packaged_manifest() -> ImageManifest:
    return manifest_from_json(json.loads(data_file("images.json").read_text(encoding="utf-8")))


def is_webp(content: bytes) -> bool:
    return content[:4] == b"RIFF" and content[8:12] == b"WEBP"


def image_problem(content: bytes, expected: CatalogImage) -> str | None:
    """Why `content` is not the expected image, or None when it is."""
    if len(content) != expected.size:
        return f"size is {len(content)} bytes, expected {expected.size}"
    if not is_webp(content):
        return "not a WebP image"
    if hashlib.sha256(content).hexdigest() != expected.sha256:
        return "SHA-256 does not match the manifest"
    return None


class ReleaseDownloader:
    """Downloads files of the pinned release, retrying transient failures."""

    def __init__(
        self,
        base_url: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url, transport=transport, timeout=DOWNLOAD_TIMEOUT_S
        )
        self._sleep = sleep

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self._client.aclose()

    async def fetch(self, path: str, max_bytes: int) -> bytes:
        for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
            try:
                async with self._client.stream("GET", path) as response:
                    if response.status_code == httpx.codes.OK:
                        return await _read_limited(response, max_bytes)
                    problem = f"HTTP {response.status_code}"
                    transient = response.status_code in _RETRIED_STATUS
            except httpx.HTTPError as exc:
                problem, transient = type(exc).__name__, True
            if not transient:
                break
            if attempt < DOWNLOAD_ATTEMPTS:
                await self._sleep(2 ** (attempt - 1))
        raise ImageRejectedError(f"download failed ({problem})")


async def _read_limited(response: httpx.Response, max_bytes: int) -> bytes:
    content = bytearray()
    async for chunk in response.aiter_bytes():
        content += chunk
        if len(content) > max_bytes:
            raise ImageRejectedError(f"larger than the expected {max_bytes} bytes")
    return bytes(content)


@dataclass(slots=True)
class ImportReport:
    total: int = 0
    already_stored: int = 0
    # Imported, or only missing/damaged when it was a dry run.
    imported: int = 0
    imported_bytes: int = 0
    failures: list[str] = field(default_factory=list)


class CatalogImageImporter:
    def __init__(
        self,
        manifest: ImageManifest,
        storage: FileStorage,
        downloader: ReleaseDownloader,
        *,
        concurrency: int,
        on_progress: Callable[[ImportReport], None] = lambda report: None,
    ) -> None:
        self._manifest = manifest
        self._storage = storage
        self._downloader = downloader
        self._concurrency = concurrency
        self._on_progress = on_progress

    async def run(self, *, dry_run: bool = False) -> ImportReport:
        report = ImportReport(total=len(self._manifest.images))
        pending = iter(self._manifest.images)

        async def worker() -> None:
            for image in pending:  # shared iterator: each image goes to exactly one worker
                await self._import_one(image, report, dry_run)
                self._on_progress(report)

        try:
            async with asyncio.TaskGroup() as group:
                for _ in range(self._concurrency):
                    group.create_task(worker())
        except* StorageUnavailableError as errors:
            raise errors.exceptions[0] from None
        return report

    async def _import_one(self, image: CatalogImage, report: ImportReport, dry_run: bool) -> None:
        key = catalog_image_key(self._manifest.version, image.catalog_id, image.kind)
        stored = await _storage_call(self._storage.read(key))
        if stored is not None and image_problem(stored, image) is None:
            report.already_stored += 1
            return
        if not dry_run:
            try:
                content = await self._downloader.fetch(image.source_path, image.size)
                if problem := image_problem(content, image):
                    raise ImageRejectedError(problem)
            except ImageRejectedError as exc:
                report.failures.append(f"{image.source_path}: {exc}")
                return
            await _storage_call(self._storage.save(key, content))
        report.imported += 1
        report.imported_bytes += image.size


async def _storage_call[T](call: Awaitable[T]) -> T:
    try:
        return await call
    except Exception as exc:
        # Only the error type: storage client messages can include endpoints and account ids.
        raise StorageUnavailableError(type(exc).__name__) from exc
