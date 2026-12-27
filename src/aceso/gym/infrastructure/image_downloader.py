"""Download images from user-supplied URLs without becoming an SSRF proxy.

Every hop is resolved once, every resolved address must be public, and the connection goes
to one of those validated addresses (not to the hostname), so a second DNS answer cannot
redirect it to an internal service.
"""

import asyncio
import socket
from collections.abc import Awaitable, Callable
from ipaddress import IPv4Address, IPv6Address, IPv6Network, ip_address

import httpx

from aceso.gym.application.exercise_photos import PHOTO_TOO_LARGE
from aceso.shared.domain.errors import DomainError, IntegrationError, InvalidOperationError

MAX_REDIRECTS = 3
OPERATION_TIMEOUT_S = 5.0
TOTAL_TIMEOUT_S = 20.0

_HTTPS_PORT = 443
_NAT64 = IPv6Network("64:ff9b::/96")
_GLOBAL_UNICAST = IPv6Network("2000::/3")

type Resolver = Callable[[str], Awaitable[list[str]]]


async def resolve_host(host: str) -> list[str]:
    """All the addresses of a host; getaddrinfo runs in the loop's thread pool."""
    infos = await asyncio.get_running_loop().getaddrinfo(host, _HTTPS_PORT, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(info[4][0]) for info in infos))


def _embedded_ipv4(address: IPv6Address) -> IPv4Address | None:
    """The IPv4 address that IPv4-mapped, 6to4 and NAT64 addresses actually lead to."""
    if address in _NAT64:
        return IPv4Address(address.packed[-4:])
    return address.ipv4_mapped or address.sixtofour


def is_public_address(value: str) -> bool:
    try:
        address: IPv4Address | IPv6Address = ip_address(value)
    except ValueError:
        return False
    if isinstance(address, IPv6Address):
        embedded = _embedded_ipv4(address)
        if embedded is None:
            return address in _GLOBAL_UNICAST and address.is_global
        address = embedded
    return address.is_global and not address.is_multicast and not address.is_reserved


class HttpxImageDownloader:
    def __init__(
        self,
        transport: httpx.AsyncBaseTransport | None = None,
        resolver: Resolver = resolve_host,
        total_timeout_s: float = TOTAL_TIMEOUT_S,
    ) -> None:
        self._transport = transport
        self._resolver = resolver
        self._total_timeout_s = total_timeout_s

    async def download(self, url: str, max_bytes: int) -> bytes:
        try:
            async with asyncio.timeout(self._total_timeout_s):
                return await self._follow(httpx.URL(url), max_bytes)
        except DomainError:
            raise
        except httpx.InvalidURL as exc:
            raise InvalidOperationError("Image URL is not valid") from exc
        except (httpx.HTTPError, OSError, TimeoutError) as exc:
            raise IntegrationError("Could not download the image") from exc

    async def _follow(self, url: httpx.URL, max_bytes: int) -> bytes:
        for _ in range(MAX_REDIRECTS + 1):
            addresses = await self._validated_addresses(url)
            result = await self._fetch(url, addresses, max_bytes)
            if isinstance(result, bytes):
                return result
            url = result
        raise InvalidOperationError("Image URL redirects too many times")

    async def _validated_addresses(self, url: httpx.URL) -> list[str]:
        if url.scheme != "https" or not url.host or url.port not in (None, _HTTPS_PORT):
            raise InvalidOperationError("Image URL must use https on the default port")
        if url.userinfo:
            raise InvalidOperationError("Image URL must not contain credentials")
        try:
            addresses = await self._resolver(url.raw_host.decode("ascii"))
        except (OSError, UnicodeError):
            addresses = []
        # Same error for unknown and internal hosts: it must not reveal which names exist.
        if not addresses or not all(is_public_address(a) for a in addresses):
            raise InvalidOperationError("Image URL must point to a public host")
        return addresses

    async def _fetch(
        self, url: httpx.URL, addresses: list[str], max_bytes: int
    ) -> bytes | httpx.URL:
        """Try the validated addresses in order until one accepts the connection."""
        for address in addresses[:-1]:
            try:
                return await self._request(url, address, max_bytes)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                continue
        return await self._request(url, addresses[-1], max_bytes)

    async def _request(self, url: httpx.URL, address: str, max_bytes: int) -> bytes | httpx.URL:
        """The image, or the URL it redirects to."""
        # A client per hop: a pooled connection to the same IP would keep the previous SNI.
        async with (
            httpx.AsyncClient(
                transport=self._transport,
                timeout=OPERATION_TIMEOUT_S,
                trust_env=False,
                follow_redirects=False,
            ) as client,
            client.stream(
                "GET",
                url.copy_with(host=address),
                headers={
                    "Host": url.netloc.decode("ascii"),
                    "Accept": "image/jpeg, image/png, image/webp",
                    # Read raw bytes, so a compressed body cannot expand past the limit.
                    "Accept-Encoding": "identity",
                },
                # TLS SNI and certificate verification use the hostname, not the IP.
                extensions={"sni_hostname": url.raw_host.decode("ascii")},
            ) as response,
        ):
            if response.has_redirect_location:
                return url.join(response.headers["Location"])
            if response.status_code != httpx.codes.OK:
                raise IntegrationError("Could not download the image")
            declared = response.headers.get("Content-Length", "")
            if declared.isdecimal() and int(declared) > max_bytes:
                raise InvalidOperationError(PHOTO_TOO_LARGE)
            content = bytearray()
            async for chunk in response.aiter_raw():
                content += chunk
                if len(content) > max_bytes:
                    raise InvalidOperationError(PHOTO_TOO_LARGE)
            return bytes(content)
