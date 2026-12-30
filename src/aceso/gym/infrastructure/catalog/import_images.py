"""Import the exercise catalog images into the configured storage. See docs/exercise-catalog.md.

python -I -m aceso.gym.infrastructure.catalog.import_images --dry-run
python -I -m aceso.gym.infrastructure.catalog.import_images
"""

import argparse
import asyncio
import sys
from collections.abc import Sequence

from aceso.gym.infrastructure.catalog.images import (
    CatalogImageImporter,
    ImageManifest,
    ImportReport,
    ReleaseDownloader,
    StorageUnavailableError,
    packaged_manifest,
)
from aceso.shared.api.deps import get_file_storage
from aceso.shared.config import Settings, get_settings
from aceso.shared.domain.storage import FileStorage

DEFAULT_CONCURRENCY = 8
MAX_CONCURRENCY = 32
PROGRESS_EVERY = 100


def _concurrency(value: str) -> int:
    number = int(value)
    if not 1 <= number <= MAX_CONCURRENCY:
        raise argparse.ArgumentTypeError(f"must be between 1 and {MAX_CONCURRENCY}")
    return number


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="import_images",
        description="Copy the exercise catalog images into the configured file storage.",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="only report what is missing; writes nothing"
    )
    parser.add_argument(
        "--concurrency",
        type=_concurrency,
        default=DEFAULT_CONCURRENCY,
        help=f"parallel transfers, 1 to {MAX_CONCURRENCY} (default: {DEFAULT_CONCURRENCY})",
    )
    return parser


def _describe_target(settings: Settings) -> str:
    if settings.storage_backend == "s3":
        return f"S3 bucket '{settings.s3_bucket}'"
    return f"local directory '{settings.upload_dir.resolve()}'"


def _megabytes(size: int) -> str:
    return f"{size / 1_000_000:.1f} MB"


def _print_progress(report: ImportReport) -> None:
    done = report.already_stored + report.imported + len(report.failures)
    if done % PROGRESS_EVERY == 0:
        print(f"  {done}/{report.total}", flush=True)


async def import_images(
    manifest: ImageManifest,
    storage: FileStorage,
    downloader: ReleaseDownloader,
    *,
    concurrency: int = DEFAULT_CONCURRENCY,
    dry_run: bool = False,
) -> int:
    """Run the import, print its outcome and return the process exit code."""
    importer = CatalogImageImporter(
        manifest, storage, downloader, concurrency=concurrency, on_progress=_print_progress
    )
    try:
        report = await importer.run(dry_run=dry_run)
    except StorageUnavailableError as exc:
        print(f"Storage failed ({exc}); check its configuration and retry.", file=sys.stderr)
        return 1
    print(f"Already stored: {report.already_stored}")
    verb = "To import" if dry_run else "Imported"
    print(f"{verb}: {report.imported} ({_megabytes(report.imported_bytes)})")
    for failure in sorted(report.failures):
        print(f"FAILED {failure}", file=sys.stderr)
    if report.failures:
        print(f"{len(report.failures)} images failed; run it again to retry.", file=sys.stderr)
        return 1
    return 0


async def _run(args: argparse.Namespace) -> int:
    settings = get_settings()
    manifest = packaged_manifest()
    print(
        f"Catalog {manifest.version}: {len(manifest.images)} images "
        f"({_megabytes(manifest.total_bytes)}) -> {_describe_target(settings)}"
        + (" [dry run]" if args.dry_run else ""),
        flush=True,
    )
    async with ReleaseDownloader(manifest.source_url) as downloader:
        return await import_images(
            manifest,
            get_file_storage(settings),
            downloader,
            concurrency=args.concurrency,
            dry_run=args.dry_run,
        )


def main(argv: Sequence[str] | None = None) -> int:
    return asyncio.run(_run(_parser().parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
