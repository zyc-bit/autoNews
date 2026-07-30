"""Network guardrails for user-supplied HTTP(S) source URLs."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import zlib
from collections.abc import Iterable
from contextvars import ContextVar
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpcore
import httpx

MAX_SOURCE_URL_LENGTH = 4096
MAX_SAFE_REDIRECTS = 5
MAX_SOURCE_RESPONSE_BYTES = 5_000_000
MAX_SOURCE_TOTAL_SECONDS = 60.0
MAX_PINNED_ADDRESSES = 8
_REDIRECT_STATUSES = {301, 302, 303, 307, 308}
_LOCAL_HOSTNAMES = {"localhost", "localhost.localdomain", "ip6-localhost"}
_PINNED_TARGETS: ContextVar[dict[tuple[str, int], tuple[str, ...]] | None] = ContextVar(
    "autonews_pinned_targets", default=None
)
# RFC 2544 benchmarking space is the default fake-IP pool used by common TUN
# implementations.  It is never a legitimate Internet origin, which lets an
# operator explicitly identify a locally intercepted pool without permitting
# RFC1918, loopback, link-local, or an accidentally broad 0.0.0.0/0 override.
_TUN_FAKE_IP_SUPERNET = ipaddress.ip_network("198.18.0.0/15")
_ALLOWED_SPECIAL_NETWORKS: tuple[
    ipaddress.IPv4Network | ipaddress.IPv6Network, ...
] = ()


class UnsafeUrlError(ValueError):
    """Raised when a user URL could reach a non-public network address."""


def configure_allowed_special_networks(
    cidrs: Iterable[str],
) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    """Allow explicitly configured RFC 2544 TUN fake-IP ranges process-wide.

    This only relaxes the ``is_global`` address check; scheme, credential,
    local-hostname, redirect and DNS-pinning rules still apply. Literal fake-IP
    URLs remain forbidden. Invalid or unsafe CIDRs raise ``ValueError`` so a
    typo cannot silently disable the SSRF boundary at startup.
    """

    global _ALLOWED_SPECIAL_NETWORKS
    parsed: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for raw_cidr in cidrs:
        cidr = raw_cidr.strip()
        if not cidr:
            continue
        network = ipaddress.ip_network(cidr, strict=False)
        if not isinstance(network, ipaddress.IPv4Network) or not network.subnet_of(
            _TUN_FAKE_IP_SUPERNET
        ):
            raise ValueError(
                "TUN fake-IP CIDRs must be IPv4 subnets of 198.18.0.0/15"
            )
        parsed.append(network)
    networks = tuple(parsed)
    _ALLOWED_SPECIAL_NETWORKS = networks
    return networks


def is_allowed_special_address(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> bool:
    """Return whether an address belongs to the configured TUN fake-IP pool."""

    return any(ip in network for network in _ALLOWED_SPECIAL_NETWORKS)


class _PinnedNetworkBackend:
    """Delegate I/O while replacing a validated hostname with its checked IPs.

    httpcore still retains the original origin for the HTTP Host header and TLS
    SNI/certificate verification; only the TCP destination is replaced. This
    closes the DNS-rebinding gap between validation and connection.
    """

    def __init__(self, backend: Any) -> None:
        self._backend = backend

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> Any:
        # httpx/httpcore may pass an IDNA hostname or preserve a harmless
        # trailing dot even though validation used the canonical spelling.
        # Normalize again here so neither representation can bypass the pin.
        lookup_host = (
            host.encode("idna").decode("ascii").casefold().rstrip(".")
        )
        pinned = _PINNED_TARGETS.get()
        if pinned is None:
            return await self._backend.connect_tcp(
                host,
                port,
                timeout=timeout,
                local_address=local_address,
                socket_options=socket_options,
            )
        targets = pinned.get((lookup_host, port))
        if not targets:
            # A guarded request must never fall back to a fresh hostname
            # lookup. A mismatch here is safer as a hard connection failure.
            raise httpcore.ConnectError("validated DNS pin did not match request host")
        last_error: Exception | None = None
        for address in targets:
            try:
                return await self._backend.connect_tcp(
                    address,
                    port,
                    timeout=timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                last_error = exc
        assert last_error is not None
        raise last_error

    async def connect_unix_socket(self, *args: Any, **kwargs: Any) -> Any:
        return await self._backend.connect_unix_socket(*args, **kwargs)

    async def sleep(self, seconds: float) -> None:
        await self._backend.sleep(seconds)


def _resolved_addresses(hostname: str, port: int) -> set[str]:
    rows = socket.getaddrinfo(
        hostname,
        port,
        family=socket.AF_UNSPEC,
        type=socket.SOCK_STREAM,
    )
    return {str(row[4][0]).split("%", 1)[0] for row in rows}


async def _validated_public_target(
    url: str,
) -> tuple[str, str, int, tuple[str, ...]]:
    value = url.strip()
    if not value or len(value) > MAX_SOURCE_URL_LENGTH:
        raise UnsafeUrlError("source URL is empty or too long")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise UnsafeUrlError("source URL is malformed") from exc
    if parsed.scheme.casefold() not in {"http", "https"} or not parsed.hostname:
        raise UnsafeUrlError("source URL must be absolute HTTP(S)")
    if parsed.username is not None or parsed.password is not None:
        raise UnsafeUrlError("source URL credentials are not allowed")

    try:
        hostname = (
            parsed.hostname.encode("idna").decode("ascii").casefold().rstrip(".")
        )
    except UnicodeError as exc:
        raise UnsafeUrlError("source hostname is not valid IDNA") from exc
    if (
        hostname in _LOCAL_HOSTNAMES
        or hostname.endswith(".localhost")
        or hostname.endswith(".local")
    ):
        raise UnsafeUrlError("local network hosts are not allowed")

    addresses: set[str]
    is_literal_host = False
    try:
        literal = ipaddress.ip_address(hostname)
    except ValueError:
        try:
            addresses = await asyncio.to_thread(
                _resolved_addresses,
                hostname,
                port or (443 if parsed.scheme.casefold() == "https" else 80),
            )
        except OSError as exc:
            raise UnsafeUrlError("source hostname could not be resolved") from exc
    else:
        is_literal_host = True
        addresses = {str(literal)}
    if not addresses:
        raise UnsafeUrlError("source hostname returned no addresses")
    for address in addresses:
        try:
            ip = ipaddress.ip_address(address)
        except ValueError as exc:
            raise UnsafeUrlError("source hostname returned an invalid address") from exc
        if not ip.is_global and (
            is_literal_host or not is_allowed_special_address(ip)
        ):
            raise UnsafeUrlError("private or special-use network addresses are not allowed")
    return value, hostname, port or (
        443 if parsed.scheme.casefold() == "https" else 80
    ), tuple(sorted(addresses)[:MAX_PINNED_ADDRESSES])


async def ensure_public_http_url(url: str) -> str:
    """Validate scheme, credentials, hostname and every resolved address."""

    value, _, _, _ = await _validated_public_target(url)
    return value


def _install_pinned_backend(client: httpx.AsyncClient, url: str) -> bool:
    """Install a per-task DNS-pinning backend; return False for mock transports."""

    transport_for_url = getattr(client, "_transport_for_url", None)
    transport = (
        transport_for_url(httpx.URL(url))
        if callable(transport_for_url)
        else getattr(client, "_transport", None)
    )
    if isinstance(transport, httpx.MockTransport):
        return False
    pool = getattr(transport, "_pool", None)
    backend = getattr(pool, "_network_backend", None)
    if pool is None or backend is None:
        raise UnsafeUrlError("HTTP transport cannot enforce DNS pinning")
    if "proxy" in type(pool).__name__.casefold():
        raise UnsafeUrlError("untrusted source URLs cannot be fetched through a proxy")
    if not isinstance(backend, _PinnedNetworkBackend):
        pool._network_backend = _PinnedNetworkBackend(backend)
    return True


async def get_public_http_url(
    client: httpx.AsyncClient,
    url: str,
    *,
    max_redirects: int = MAX_SAFE_REDIRECTS,
    max_response_bytes: int = MAX_SOURCE_RESPONSE_BYTES,
    truncate_response: bool = False,
    total_timeout: float = MAX_SOURCE_TOTAL_SECONDS,
) -> httpx.Response:
    """GET an untrusted URL while validating every redirect target."""

    if max_response_bytes < 1:
        raise ValueError("response byte limit must be positive")
    if total_timeout <= 0:
        raise ValueError("total timeout must be positive")
    try:
        async with asyncio.timeout(total_timeout):
            return await _get_public_http_url_impl(
                client,
                url,
                max_redirects=max_redirects,
                max_response_bytes=max_response_bytes,
                truncate_response=truncate_response,
            )
    except TimeoutError as exc:
        raise UnsafeUrlError("source request exceeded its total deadline") from exc


async def _get_public_http_url_impl(
    client: httpx.AsyncClient,
    url: str,
    *,
    max_redirects: int,
    max_response_bytes: int,
    truncate_response: bool,
) -> httpx.Response:
    current = url.strip()
    for redirect_count in range(max(0, max_redirects) + 1):
        current, hostname, port, addresses = await _validated_public_target(current)
        pinning_active = _install_pinned_backend(client, current)
        token = _PINNED_TARGETS.set(
            {(hostname, port): addresses} if pinning_active else None
        )
        try:
            request = client.build_request(
                "GET",
                current,
                headers={"Accept-Encoding": "gzip, deflate, identity"},
            )
            response = await client.send(request, stream=True, follow_redirects=False)
        finally:
            _PINNED_TARGETS.reset(token)
        if response.status_code not in _REDIRECT_STATUSES:
            content_length = response.headers.get("content-length")
            if content_length:
                try:
                    declared_size = int(content_length)
                except ValueError:
                    declared_size = 0
                if declared_size > max_response_bytes and not truncate_response:
                    await response.aclose()
                    raise UnsafeUrlError("source response is too large")
            body = bytearray()
            wire_bytes = 0
            preconsumed = response.is_stream_consumed
            encoding = (
                ""
                if preconsumed
                else response.headers.get("content-encoding", "").strip().casefold()
            )
            if encoding in {"", "identity"}:
                decoder = None
                deflate_first_chunk = False
            elif encoding in {"gzip", "x-gzip"}:
                decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
                deflate_first_chunk = False
            elif encoding == "deflate":
                decoder = zlib.decompressobj()
                deflate_first_chunk = True
            else:
                await response.aclose()
                raise UnsafeUrlError("source response uses an unsupported content encoding")

            def append_decoded(decoded: bytes) -> bool:
                remaining = max_response_bytes - len(body)
                if len(decoded) <= remaining:
                    body.extend(decoded)
                    return False
                if truncate_response:
                    body.extend(decoded[:remaining])
                    return True
                raise UnsafeUrlError("source response is too large")

            async def raw_chunks():
                if preconsumed:
                    yield response.content
                    return
                async for raw_chunk in response.aiter_raw():
                    yield raw_chunk

            try:
                async for chunk in raw_chunks():
                    wire_remaining = max_response_bytes - wire_bytes
                    stop_after_chunk = False
                    if len(chunk) > wire_remaining:
                        if not truncate_response:
                            raise UnsafeUrlError("source response is too large")
                        chunk = chunk[:wire_remaining]
                        stop_after_chunk = True
                    wire_bytes += len(chunk)
                    if not chunk and stop_after_chunk:
                        break
                    if wire_bytes > max_response_bytes:
                        raise UnsafeUrlError("source response is too large")
                    if decoder is None:
                        if append_decoded(chunk):
                            break
                        if stop_after_chunk:
                            break
                        continue
                    remaining = max_response_bytes - len(body)
                    try:
                        decoded = decoder.decompress(chunk, max(1, remaining + 1))
                    except zlib.error as exc:
                        if deflate_first_chunk and not body:
                            decoder = zlib.decompressobj(-zlib.MAX_WBITS)
                            deflate_first_chunk = False
                            try:
                                decoded = decoder.decompress(
                                    chunk, max(1, remaining + 1)
                                )
                            except zlib.error as raw_exc:
                                raise UnsafeUrlError(
                                    "source response has invalid deflate content"
                                ) from raw_exc
                        else:
                            raise UnsafeUrlError(
                                "source response has invalid compressed content"
                            ) from exc
                    deflate_first_chunk = False
                    if append_decoded(decoded):
                        break
                    if decoder.unconsumed_tail:
                        if truncate_response:
                            break
                        raise UnsafeUrlError("source response is too large")
                    if stop_after_chunk:
                        break
                else:
                    if decoder is not None:
                        remaining = max_response_bytes - len(body)
                        try:
                            flushed = decoder.flush(max(1, remaining + 1))
                        except zlib.error as exc:
                            raise UnsafeUrlError(
                                "source response has invalid compressed content"
                            ) from exc
                        append_decoded(flushed)
            finally:
                await response.aclose()
            # The bounded decoder produced the in-memory entity body. Do not
            # carry wire-level encoding headers into the rebuilt response.
            decoded_headers = response.headers.copy()
            for header in ("content-encoding", "content-length", "transfer-encoding"):
                decoded_headers.pop(header, None)
            decoded_headers["content-length"] = str(len(body))
            return httpx.Response(
                status_code=response.status_code,
                headers=decoded_headers,
                content=bytes(body),
                request=request,
                extensions=response.extensions,
            )
        location = response.headers.get("location")
        if not location:
            await response.aclose()
            raise UnsafeUrlError("source redirect is missing a Location header")
        if redirect_count >= max_redirects:
            await response.aclose()
            raise UnsafeUrlError("source URL has too many redirects")
        next_url = urljoin(current, location)
        await response.aclose()
        current = next_url
    raise UnsafeUrlError("source URL has too many redirects")


__all__ = [
    "MAX_SAFE_REDIRECTS",
    "MAX_SOURCE_RESPONSE_BYTES",
    "UnsafeUrlError",
    "configure_allowed_special_networks",
    "ensure_public_http_url",
    "get_public_http_url",
    "is_allowed_special_address",
]
