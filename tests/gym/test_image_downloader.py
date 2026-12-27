"""SSRF protection of the image downloader. No real network: transport and DNS are fakes."""

import asyncio
import socket
from collections.abc import AsyncIterator, Callable

import httpx
import pytest

from aceso.gym.infrastructure.image_downloader import HttpxImageDownloader, is_public_address
from aceso.shared.domain.errors import IntegrationError, InvalidOperationError

PUBLIC_IP = "93.184.215.14"
OTHER_PUBLIC_IP = "1.1.1.1"
PUBLIC_IPV6 = "2606:4700:4700::1111"
IMAGE = b"\x89PNG\r\n\x1a\n-pixels"
NOT_PUBLIC = "must point to a public host"

Handler = Callable[[httpx.Request], httpx.Response]


class FakeNet:
    """Records the requests that reach the network and answers DNS queries from a table."""

    def __init__(self, handler: Handler, dns: dict[str, list[str]]) -> None:
        self.requests: list[httpx.Request] = []
        self.lookups: list[str] = []
        self._handler = handler
        self._dns = dns

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self._handler(request)

    async def _resolve(self, host: str) -> list[str]:
        self.lookups.append(host)
        if host not in self._dns:
            raise socket.gaierror("unknown host")
        return self._dns[host]

    async def download(self, url: str, max_bytes: int = 100) -> bytes:
        downloader = HttpxImageDownloader(httpx.MockTransport(self._handle), self._resolve)
        return await downloader.download(url, max_bytes)


def _image(_: httpx.Request) -> httpx.Response:
    # An unread stream, like a real response (bytes content would come already consumed).
    return httpx.Response(200, stream=httpx.ByteStream(IMAGE))


def _redirect(location: str) -> httpx.Response:
    return httpx.Response(302, headers={"Location": location})


@pytest.mark.parametrize("address", [PUBLIC_IP, PUBLIC_IPV6, "::ffff:1.1.1.1", "64:ff9b::101:101"])
def test_public_addresses(address: str) -> None:
    assert is_public_address(address)


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "0.0.0.0",
        "10.0.0.5",
        "172.16.0.1",
        "192.168.1.1",
        "100.64.0.1",
        "169.254.169.254",
        "224.0.0.1",
        "240.0.0.1",
        "255.255.255.255",
        "::",
        "::1",
        "fe80::1",
        "fe80::1%eth0",
        "fd00:ec2::254",
        "fec0::1",
        "ff02::1",
        "ff0e::1",
        "::ffff:127.0.0.1",
        "::ffff:169.254.169.254",
        "::127.0.0.1",
        "64:ff9b::7f00:1",
        "64:ff9b::a9fe:a9fe",
        "64:ff9b:1::1",
        "2002:7f00:1::",
        "2002:a00:5::1",
        "2001:db8::1",
        "not-an-ip",
    ],
)
async def test_non_public_addresses_are_never_contacted(address: str) -> None:
    assert not is_public_address(address)
    net = FakeNet(_image, {"evil.example": [address]})
    with pytest.raises(InvalidOperationError, match=NOT_PUBLIC) as error:
        await net.download("https://evil.example/a.png")
    assert address not in error.value.message
    assert net.requests == []


async def test_connects_to_the_validated_ip_keeping_host_and_sni() -> None:
    net = FakeNet(_image, {"cdn.example": [PUBLIC_IP]})
    assert await net.download("https://cdn.example/a.png?w=1") == IMAGE
    [request] = net.requests
    assert str(request.url) == f"https://{PUBLIC_IP}/a.png?w=1"
    assert request.headers["Host"] == "cdn.example"
    assert request.extensions["sni_hostname"] == "cdn.example"
    # Resolved exactly once: there is no second lookup for a rebinding server to answer.
    assert net.lookups == ["cdn.example"]


async def test_connects_to_ipv6_and_falls_back_to_the_next_address() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == PUBLIC_IPV6:
            raise httpx.ConnectError("unreachable")
        return _image(request)

    net = FakeNet(handler, {"cdn.example": [PUBLIC_IPV6, PUBLIC_IP]})
    assert await net.download("https://cdn.example/a.png") == IMAGE
    assert [r.url.host for r in net.requests] == [PUBLIC_IPV6, PUBLIC_IP]


async def test_mixed_public_and_private_answers_are_rejected() -> None:
    for addresses in ([PUBLIC_IP, "10.0.0.5"], ["10.0.0.5", PUBLIC_IP]):
        net = FakeNet(_image, {"evil.example": addresses})
        with pytest.raises(InvalidOperationError, match=NOT_PUBLIC):
            await net.download("https://evil.example/a.png")
        assert net.requests == []


async def test_unknown_host_looks_like_a_private_one() -> None:
    with pytest.raises(InvalidOperationError, match=NOT_PUBLIC):
        await FakeNet(_image, {}).download("https://nowhere.example/a.png")


@pytest.mark.parametrize(
    "url",
    [
        "http://cdn.example/a.png",
        "ftp://cdn.example/a.png",
        "file:///etc/passwd",
        "https://cdn.example:8443/a.png",
        "https://user:pass@cdn.example/a.png",
        "https://user@cdn.example/a.png",
        "https://",
        "cdn.example/a.png",
        "https://cdn.example:port/",
        "",
    ],
)
async def test_rejects_unsupported_urls_before_resolving(url: str) -> None:
    net = FakeNet(_image, {"cdn.example": [PUBLIC_IP]})
    with pytest.raises(InvalidOperationError):
        await net.download(url)
    assert (net.lookups, net.requests) == ([], [])


async def test_redirects_are_followed_and_pinned_again() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers["Host"] == "short.example":
            return _redirect("https://cdn.example/a.png")
        return _image(request)

    net = FakeNet(handler, {"short.example": [PUBLIC_IP], "cdn.example": [OTHER_PUBLIC_IP]})
    assert await net.download("https://short.example/x") == IMAGE
    assert [(r.url.host, r.extensions["sni_hostname"]) for r in net.requests] == [
        (PUBLIC_IP, "short.example"),
        (OTHER_PUBLIC_IP, "cdn.example"),
    ]


@pytest.mark.parametrize(
    "location",
    [
        "https://internal.example/",
        "https://169.254.169.254/latest/meta-data",
        "http://cdn.example/a.png",
        "//internal.example/",
        "https://cdn.example:22/",
    ],
)
async def test_redirect_to_a_forbidden_target_is_rejected(location: str) -> None:
    dns = {
        "cdn.example": [PUBLIC_IP],
        "internal.example": ["10.0.0.5"],
        "169.254.169.254": ["169.254.169.254"],
    }
    net = FakeNet(lambda _: _redirect(location), dns)
    with pytest.raises(InvalidOperationError):
        await net.download("https://cdn.example/a.png")
    assert len(net.requests) == 1


async def test_redirect_limit() -> None:
    def redirecting(times: int) -> Handler:
        def handler(request: httpx.Request) -> httpx.Response:
            hop = int(request.url.path[1:])
            return _redirect(f"/{hop + 1}") if hop < times else _image(request)

        return handler

    dns = {"cdn.example": [PUBLIC_IP]}
    assert await FakeNet(redirecting(3), dns).download("https://cdn.example/0") == IMAGE
    net = FakeNet(redirecting(4), dns)
    with pytest.raises(InvalidOperationError, match="too many times"):
        await net.download("https://cdn.example/0")
    assert len(net.requests) == 4


async def test_oversized_download_is_aborted() -> None:
    sent = 0

    async def endless() -> AsyncIterator[bytes]:
        nonlocal sent
        while True:
            sent += 10
            yield b"x" * 10

    dns = {"cdn.example": [PUBLIC_IP]}
    net = FakeNet(lambda _: httpx.Response(200, content=endless()), dns)
    with pytest.raises(InvalidOperationError, match="too large"):
        await net.download("https://cdn.example/a.png", max_bytes=50)
    assert sent == 60

    sent = 0
    declared = httpx.Response(200, headers={"Content-Length": "51"}, content=endless())
    with pytest.raises(InvalidOperationError, match="too large"):
        await FakeNet(lambda _: declared, dns).download("https://cdn.example/", max_bytes=50)
    assert sent == 0


async def test_failures_do_not_leak_details() -> None:
    def refuse(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"refused by {PUBLIC_IP}")

    for handler in (lambda _: httpx.Response(500, text="secret"), refuse):
        with pytest.raises(IntegrationError) as error:
            await FakeNet(handler, {"cdn.example": [PUBLIC_IP]}).download("https://cdn.example/")
        assert error.value.message == "Could not download the image"


async def test_overall_timeout() -> None:
    async def slow(_: str) -> list[str]:
        await asyncio.sleep(10)
        return [PUBLIC_IP]

    downloader = HttpxImageDownloader(
        httpx.MockTransport(_image), resolver=slow, total_timeout_s=0.01
    )
    with pytest.raises(IntegrationError):
        await downloader.download("https://cdn.example/a.png", 100)
