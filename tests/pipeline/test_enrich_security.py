from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import httpx
import pytest

from autonews.pipeline import enrich
from autonews.pipeline.enrich import (
    _fetch_text,
    _validate_public_http_url,
    enrich_items,
    extract_representative_image,
    fetch_fulltext,
)
from autonews.pipeline.fetchers import fetch_rss_source
from autonews.core.models import CandidateItem
from autonews.pipeline.sources import RssSource
from autonews.core.url_safety import configure_allowed_special_networks


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "http://127.0.0.1/private",
        "http://169.254.169.254/latest/meta-data",
        "http://[::1]/private",
    ],
)
async def test_enrichment_rejects_non_web_and_non_public_targets(url):
    with pytest.raises(ValueError):
        await _validate_public_http_url(url)


@pytest.mark.asyncio
async def test_enrichment_rejects_hostname_resolving_to_private_ip(monkeypatch):
    async def resolve_private(hostname: str, port: int) -> set[str]:
        assert hostname == "internal.example"
        assert port == 443
        return {"10.0.0.8"}

    monkeypatch.setattr(enrich, "_resolve_host_addresses", resolve_private)

    with pytest.raises(ValueError, match="non-public address"):
        await _validate_public_http_url("https://internal.example/article")


@pytest.mark.asyncio
async def test_enrichment_accepts_configured_tun_fake_ip_but_not_literal(monkeypatch):
    async def resolve_fake_ip(_hostname: str, _port: int) -> set[str]:
        return {"198.18.0.29"}

    monkeypatch.setattr(enrich, "_resolve_host_addresses", resolve_fake_ip)
    configure_allowed_special_networks(("198.18.0.0/15",))
    try:
        await _validate_public_http_url("https://public.example/article")
        for url in (
            "https://198.18.0.29/article",
            "https://198.18.0.29./article",
        ):
            with pytest.raises(ValueError, match="non-public address"):
                await _validate_public_http_url(url)
    finally:
        configure_allowed_special_networks(())


@pytest.mark.asyncio
async def test_enrichment_dns_validation_has_deadline(monkeypatch):
    async def slow_resolve(hostname: str, port: int) -> set[str]:
        await asyncio.sleep(0.05)
        return {"93.184.216.34"}

    monkeypatch.setattr(enrich, "_resolve_host_addresses", slow_resolve)
    monkeypatch.setattr(enrich, "ENRICH_DNS_TIMEOUT", 0.001)

    with pytest.raises(ValueError, match="resolution exceeded"):
        await _validate_public_http_url("https://slow.example/article")


@pytest.mark.asyncio
async def test_enrichment_rejects_dns_address_fanout(monkeypatch):
    async def too_many_addresses(hostname: str, port: int) -> set[str]:
        return {f"93.184.216.{index}" for index in range(1, 10)}

    monkeypatch.setattr(enrich, "_resolve_host_addresses", too_many_addresses)

    with pytest.raises(ValueError, match="too many addresses"):
        await _validate_public_http_url("https://fanout.example/article")


@pytest.mark.asyncio
async def test_enrichment_validates_each_redirect_before_requesting_it():
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return httpx.Response(
            302,
            headers={"location": "http://127.0.0.1/admin"},
            request=request,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError, match="non-public address"):
            await _fetch_text(client, "https://93.184.216.34/article")

    assert requested == ["https://93.184.216.34/article"]


@pytest.mark.asyncio
async def test_enrichment_requires_html_content_type():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "application/json"},
            content=b'{"secret": true}',
            request=request,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError, match="not HTML"):
            await _fetch_text(client, "https://93.184.216.34/article")


@pytest.mark.asyncio
async def test_enrichment_streams_only_up_to_byte_cap():
    body = b"<html><body>abcdefghijklmnopqrstuvwxyz</body></html>"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            content=body,
            request=request,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await _fetch_text(client, "https://93.184.216.34/article", byte_cap=18)

    assert result.encode("utf-8") == body[:18]


def test_representative_image_prefers_og_and_resolves_relative_url():
    candidate = extract_representative_image(
        """
        <html><head>
          <meta charset="utf-8">
          <meta property="og:image" content="../media/cover.jpg">
          <meta property="og:image:alt" content="  Overview diagram  ">
        </head><body><article><img src="inline.jpg" width="800" height="450"></article></body></html>
        """,
        base_url="https://news.example/articles/one/",
    )

    assert candidate is not None
    assert candidate.url == "https://news.example/articles/media/cover.jpg"
    assert candidate.alt == "Overview diagram"
    assert candidate.source == "og"


def test_representative_image_honors_base_and_pairs_each_og_alt():
    candidate = extract_representative_image(
        """
        <html><head>
          <base href="https://cdn.example/assets/">
          <meta property="og:image" content="first.jpg">
          <meta property="og:image:alt" content="First image">
          <meta property="og:image" content="second.jpg">
          <meta property="og:image:alt" content="Second image">
        </head></html>
        """,
        base_url="https://news.example/posts/one",
    )

    assert candidate is not None
    assert candidate.url == "https://cdn.example/assets/first.jpg"
    assert candidate.alt == "First image"


def test_representative_image_can_prefer_arxiv_figure_over_social_card():
    candidate = extract_representative_image(
        """
        <html><head><meta property="og:image" content="https://arxiv.org/static/card.png"></head>
        <body><figure><img src="2401.00001v2/x1.png" alt="Model architecture"></figure></body></html>
        """,
        base_url="https://arxiv.org/html/2401.00001",
        prefer_figure=True,
    )

    assert candidate is not None
    assert candidate.url == "https://arxiv.org/html/2401.00001v2/x1.png"
    assert candidate.alt == "Model architecture"
    assert candidate.source == "figure"


@pytest.mark.asyncio
async def test_arxiv_image_fallback_keeps_og_provenance():
    item = CandidateItem(
        id="arxiv-og-only",
        title="Paper",
        url="https://arxiv.org/abs/2401.00001",
        source="arXiv",
        source_type="arxiv",
        published_at=datetime.now(UTC),
    )
    page = enrich._FetchedHtml(
        text="<html><head><meta property='og:image' content='https://93.184.216.34/card.png'></head></html>",
        final_url=item.url,
    )

    await enrich._apply_page_image(item, page, prefer_figure=True)

    assert item.image_url == "https://93.184.216.34/card.png"
    assert item.image_source == "og"


@pytest.mark.asyncio
async def test_fetch_fulltext_reuses_html_to_attach_public_og_image():
    body_text = "Grounded article text with enough detail for analysis. " * 12
    body = f"""
    <html><head>
      <meta property="og:image" content="/media/cover.jpg">
      <meta property="og:image:alt" content="Article cover">
    </head><body><article><p>{body_text}</p></article></body></html>
    """.encode()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            content=body,
            request=request,
        )

    item = CandidateItem(
        id="item-with-image",
        title="Example",
        url="https://93.184.216.34/article",
        source="Example",
        published_at=datetime.now(UTC),
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        text = await fetch_fulltext(client, item)

    assert "Grounded article text" in text
    assert item.image_url == "https://93.184.216.34/media/cover.jpg"
    assert item.image_alt == "Article cover"
    assert item.image_source == "og"


@pytest.mark.asyncio
async def test_fetch_fulltext_drops_images_for_private_feed_items():
    body = b"<html><head><meta property='og:image' content='https://93.184.216.34/cover.jpg'></head><body><p>Private article body with enough text to retain during extraction.</p></body></html>"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/html"},
            content=body,
            request=request,
        )

    item = CandidateItem(
        id="private-item",
        title="Private",
        url="https://93.184.216.34/article",
        source="Private source",
        published_at=datetime.now(UTC),
        image_url="https://93.184.216.34/feed-image.jpg",
        image_source="rss",
        private_scope="tenant-a",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await fetch_fulltext(client, item)

    assert item.image_url is None
    assert item.image_alt is None
    assert item.image_source is None


@pytest.mark.asyncio
async def test_enrich_items_bypasses_proxy_for_dns_pinning(monkeypatch):
    seen: dict[str, str | float | None] = {}

    class FakeClientContext:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, exc_type, exc, traceback):
            return False

    def fake_make_client(*, timeout: float, proxy: str | None):
        seen["proxy"] = proxy
        seen["timeout"] = timeout
        return FakeClientContext()

    async def fake_fetch_fulltext(client, item, *, byte_cap):
        return ""

    monkeypatch.setattr(enrich, "make_client", fake_make_client)
    monkeypatch.setattr(enrich, "fetch_fulltext", fake_fetch_fulltext)
    item = CandidateItem(
        id="item-1",
        title="Example",
        url="https://example.com/article",
        source="Example",
        published_at=datetime.now(UTC),
    )

    await enrich_items([item], proxy="http://proxy:8080")

    assert seen["proxy"] is None
    assert seen["timeout"] == 60.0


@pytest.mark.asyncio
async def test_configured_local_feed_remains_fetchable():
    rss = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>Local</title><item>
      <title>Local bridge item</title>
      <link>https://example.com/article</link>
      <pubDate>Fri, 10 Jul 2026 08:00:00 GMT</pubDate>
      <description>Local RSS bridge content.</description>
    </item></channel></rss>"""

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "127.0.0.1"
        return httpx.Response(200, content=rss, request=request)

    source = RssSource(name="Local bridge", url="http://127.0.0.1:1200/feed")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        records = await fetch_rss_source(
            client,
            source,
            since=datetime(2026, 7, 9, tzinfo=UTC),
        )

    assert [record.title for record in records] == ["Local bridge item"]
