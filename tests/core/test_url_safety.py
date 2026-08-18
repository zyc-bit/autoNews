from __future__ import annotations

import asyncio
import gzip
import socket

import httpcore
import httpx
import pytest

from autonews.core import url_safety
from autonews.core.url_safety import (
    MAX_SOURCE_RESPONSE_BYTES,
    UnsafeUrlError,
    configure_allowed_special_networks,
    ensure_public_http_url,
    get_public_http_url,
)


@pytest.fixture(autouse=True)
def reset_allowed_special_networks():
    configure_allowed_special_networks(())
    yield
    configure_allowed_special_networks(())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "http://localhost/admin",
        "http://127.0.0.1/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/admin",
        "https://user:secret@example.com/feed",
    ],
)
async def test_rejects_local_special_or_credentialed_urls(url):
    with pytest.raises(UnsafeUrlError):
        await ensure_public_http_url(url)


@pytest.mark.asyncio
async def test_rejects_hostname_that_resolves_to_a_private_address(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.8", 443))
        ],
    )

    with pytest.raises(UnsafeUrlError):
        await ensure_public_http_url("https://attacker.example/feed")


@pytest.mark.asyncio
async def test_explicit_tun_fake_ip_pool_allows_hostname_dns_answer(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("198.18.0.29", 443))
        ],
    )

    with pytest.raises(UnsafeUrlError):
        await ensure_public_http_url("https://public.example/feed")

    configure_allowed_special_networks(("198.18.0.0/15",))
    assert (
        await ensure_public_http_url("https://public.example/feed")
        == "https://public.example/feed"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("host", ["198.18.0.29", "198.18.0.29."])
async def test_literal_tun_fake_ip_remains_forbidden_when_pool_is_allowed(host):
    configure_allowed_special_networks(("198.18.0.0/15",))

    with pytest.raises(UnsafeUrlError):
        await ensure_public_http_url(f"https://{host}/feed")


@pytest.mark.parametrize(
    "cidr",
    ["0.0.0.0/0", "10.0.0.0/8", "127.0.0.0/8", "169.254.0.0/16", "fc00::/7"],
)
def test_tun_fake_ip_pool_rejects_dangerous_cidrs(cidr):
    with pytest.raises(ValueError, match="198.18.0.0/15"):
        configure_allowed_special_networks((cidr,))


@pytest.mark.asyncio
async def test_redirect_target_is_revalidated(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            302,
            headers={"location": "http://169.254.169.254/latest/meta-data/"},
            request=request,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(UnsafeUrlError):
            await get_public_http_url(client, "https://public.example/feed")


@pytest.mark.asyncio
async def test_untrusted_response_body_is_bounded(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b"x" * (MAX_SOURCE_RESPONSE_BYTES + 1),
            request=request,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(UnsafeUrlError, match="too large"):
            await get_public_http_url(client, "https://public.example/feed")


@pytest.mark.asyncio
async def test_compressed_response_is_not_decoded_twice(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    body = b"<rss><channel><title>Compressed feed</title></channel></rss>"

    class RawStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield gzip.compress(body)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-encoding": "gzip", "content-type": "application/rss+xml"},
            stream=RawStream(),
            request=request,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        response = await get_public_http_url(client, "https://public.example/feed")

    assert response.content == body
    assert "content-encoding" not in response.headers
    assert int(response.headers["content-length"]) == len(body)


@pytest.mark.asyncio
async def test_compressed_expansion_is_bounded_before_large_allocation(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )
    compressed = gzip.compress(b"x" * 2_000_000)

    class RawStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield compressed

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-encoding": "gzip"},
            stream=RawStream(),
            request=request,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(UnsafeUrlError, match="too large"):
            await get_public_http_url(
                client,
                "https://public.example/feed",
                max_response_bytes=10_000,
            )


@pytest.mark.asyncio
async def test_slow_stream_has_an_end_to_end_deadline(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))
        ],
    )

    class SlowStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"first"
            await asyncio.sleep(0.1)
            yield b"second"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=SlowStream(), request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(UnsafeUrlError, match="deadline"):
            await get_public_http_url(
                client,
                "https://public.example/feed",
                total_timeout=0.01,
            )


@pytest.mark.asyncio
async def test_pinned_backend_connects_to_validated_ip_not_hostname():
    calls = []

    class Backend:
        async def connect_tcp(self, host, port, **_kwargs):
            calls.append((host, port))
            return object()

    backend = url_safety._PinnedNetworkBackend(Backend())
    token = url_safety._PINNED_TARGETS.set(
        {("attacker.example", 443): ("93.184.216.34",)}
    )
    try:
        await backend.connect_tcp("attacker.example", 443)
    finally:
        url_safety._PINNED_TARGETS.reset(token)

    assert calls == [("93.184.216.34", 443)]


@pytest.mark.asyncio
async def test_pinned_backend_normalizes_trailing_dot_hostname():
    calls = []

    class Backend:
        async def connect_tcp(self, host, port, **_kwargs):
            calls.append((host, port))
            return object()

    backend = url_safety._PinnedNetworkBackend(Backend())
    token = url_safety._PINNED_TARGETS.set(
        {("attacker.example", 443): ("93.184.216.34",)}
    )
    try:
        await backend.connect_tcp("Attacker.Example.", 443)
    finally:
        url_safety._PINNED_TARGETS.reset(token)

    assert calls == [("93.184.216.34", 443)]


@pytest.mark.asyncio
@pytest.mark.parametrize("unicode_dot", ["。", "．", "｡"])
async def test_unicode_hostname_dot_cannot_bypass_pin(monkeypatch, unicode_dot):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, *_args, **_kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 80))
        ],
    )

    _, hostname, port, addresses = await url_safety._validated_public_target(
        f"http://attacker.example{unicode_dot}/feed"
    )

    assert hostname == "attacker.example"
    assert port == 80
    assert addresses == ("93.184.216.34",)


@pytest.mark.asyncio
async def test_guarded_backend_fails_closed_when_pin_key_does_not_match():
    class Backend:
        async def connect_tcp(self, host, port, **_kwargs):
            raise AssertionError("must not perform a fresh DNS connection")

    backend = url_safety._PinnedNetworkBackend(Backend())
    token = url_safety._PINNED_TARGETS.set(
        {("validated.example", 443): ("93.184.216.34",)}
    )
    try:
        with pytest.raises(httpcore.ConnectError, match="pin did not match"):
            await backend.connect_tcp("different.example", 443)
    finally:
        url_safety._PINNED_TARGETS.reset(token)
