"""The import command, with the upstream CDN mocked and an in-memory storage."""

import httpx
import pytest

from aceso.gym.infrastructure.catalog import import_images as command
from aceso.gym.infrastructure.catalog.images import ImageManifest, ReleaseDownloader
from aceso.gym.infrastructure.catalog.import_images import import_images
from tests.gym.catalog_factories import make_manifest, webp
from tests.gym.fakes import FakeStorage

FILES = {
    ("a-1", "thumb"): webp(b"a1-thumb"),
    ("a-1", "animation"): webp(b"a1-animation"),
    ("a-2", "still"): webp(b"a2-still"),
}
MANIFEST = make_manifest(FILES)
STORED = {f"catalog/1.0/{entry_id}/{kind}.webp": data for (entry_id, kind), data in FILES.items()}


class Cdn:
    """Serves FILES; `replies` queues other responses for a path before the real one."""

    def __init__(self, replies: dict[str, list[httpx.Response | Exception]] | None = None) -> None:
        self.replies = replies or {}
        self.requested: list[str] = []
        self.slept: list[float] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert str(request.url).startswith("https://cdn.test/release/images/")
        path = request.url.path.removeprefix("/release/images/").removesuffix(".webp")
        self.requested.append(path)
        if self.replies.get(path):
            reply = self.replies[path].pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply
        entry_id, kind = path.split("/")
        return httpx.Response(200, content=FILES[entry_id, kind])

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)


async def run(
    cdn: Cdn, storage: FakeStorage, *, manifest: ImageManifest = MANIFEST, dry_run: bool = False
) -> int:
    async with ReleaseDownloader(
        manifest.source_url, transport=httpx.MockTransport(cdn), sleep=cdn.sleep
    ) as downloader:
        return await import_images(manifest, storage, downloader, concurrency=2, dry_run=dry_run)


async def test_imports_everything_under_the_version_and_is_idempotent(
    capsys: pytest.CaptureFixture[str],
) -> None:
    cdn, storage = Cdn(), FakeStorage()
    assert await run(cdn, storage) == 0
    assert storage.files == STORED
    assert "Imported: 3" in capsys.readouterr().out

    cdn.requested.clear()
    assert await run(cdn, storage) == 0
    assert cdn.requested == []
    assert "Already stored: 3" in capsys.readouterr().out


async def test_resumes_and_replaces_damaged_files() -> None:
    storage = FakeStorage()
    storage.files = {
        "catalog/1.0/a-1/thumb.webp": FILES["a-1", "thumb"],
        "catalog/1.0/a-1/animation.webp": FILES["a-1", "animation"][:-4],  # cut short
    }
    cdn = Cdn()
    assert await run(cdn, storage) == 0
    assert sorted(cdn.requested) == ["a-1/animation", "a-2/still"]
    assert storage.files == STORED


async def test_dry_run_downloads_and_writes_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    cdn, storage = Cdn(), FakeStorage()
    storage.files["catalog/1.0/a-2/still.webp"] = FILES["a-2", "still"]
    assert await run(cdn, storage, dry_run=True) == 0
    assert (cdn.requested, len(storage.files)) == ([], 1)
    out = capsys.readouterr().out
    assert "Already stored: 1" in out and "To import: 2" in out


@pytest.mark.parametrize(
    ("content", "problem"),
    [
        (webp(b"a1-thumB"), "SHA-256"),
        (webp(b"short"), "size is"),
        (webp(b"a1-thumb-and-more"), "larger than"),
    ],
)
async def test_unexpected_content_is_never_stored(
    content: bytes, problem: str, capsys: pytest.CaptureFixture[str]
) -> None:
    cdn = Cdn({"a-1/thumb": [httpx.Response(200, content=content)]})
    storage = FakeStorage()
    assert await run(cdn, storage) == 1
    assert "catalog/1.0/a-1/thumb.webp" not in storage.files
    assert len(storage.files) == 2  # the others are still imported
    err = capsys.readouterr().err
    assert f"FAILED images/a-1/thumb.webp: {problem}" in err


async def test_files_that_match_the_manifest_must_still_be_webp(
    capsys: pytest.CaptureFixture[str],
) -> None:
    manifest = make_manifest({("a-1", "thumb"): b"<svg/>"})
    cdn = Cdn({"a-1/thumb": [httpx.Response(200, content=b"<svg/>")]})
    storage = FakeStorage()
    assert await run(cdn, storage, manifest=manifest) == 1
    assert storage.files == {}
    assert "not a WebP image" in capsys.readouterr().err


async def test_retries_transient_failures_with_backoff() -> None:
    cdn = Cdn({"a-1/thumb": [httpx.Response(503), httpx.ConnectTimeout("slow")]})
    storage = FakeStorage()
    assert await run(cdn, storage) == 0
    assert (storage.files, cdn.slept) == (STORED, [1, 2])


async def test_permanent_failures_exit_non_zero_and_can_be_retried(
    capsys: pytest.CaptureFixture[str],
) -> None:
    cdn = Cdn(
        {
            "a-1/thumb": [httpx.Response(404)],
            "a-2/still": [httpx.Response(500) for _ in range(4)],
        }
    )
    storage = FakeStorage()
    assert await run(cdn, storage) == 1
    err = capsys.readouterr().err
    assert "HTTP 404" in err and "HTTP 500" in err and "2 images failed" in err
    assert cdn.requested.count("a-1/thumb") == 1  # a 404 is not retried

    assert await run(cdn, storage) == 0
    assert storage.files == STORED


async def test_a_broken_storage_stops_at_once_without_leaking_details(
    capsys: pytest.CaptureFixture[str],
) -> None:
    class BrokenStorage(FakeStorage):
        async def read(self, key: str) -> bytes | None:
            raise ConnectionError("https://account-id.example.com refused")

    cdn = Cdn()
    assert await run(cdn, BrokenStorage()) == 1
    assert cdn.requested == []
    err = capsys.readouterr().err
    assert "ConnectionError" in err and "account-id" not in err


@pytest.mark.parametrize("value", ["0", "33", "many"])
def test_concurrency_is_bounded(value: str) -> None:
    with pytest.raises(SystemExit) as exit_info:
        command.main(["--concurrency", value])
    assert exit_info.value.code == 2
