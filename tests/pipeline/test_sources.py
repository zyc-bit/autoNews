from __future__ import annotations

import httpx
import pytest

from autonews.pipeline import sources
from autonews.core.networking import DEFAULT_HTTP_HEADERS
from autonews.pipeline.sources import RssSource, SourcesConfig, validate_sources_live


@pytest.mark.asyncio
async def test_live_validation_uses_same_browser_identity_as_fetchers(monkeypatch):
    seen: dict = {}

    class FakeClient:
        def __init__(self, **kwargs):
            seen.update(kwargs)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def get(self, url):
            return httpx.Response(
                200,
                content=b"<rss />",
                request=httpx.Request("GET", url),
            )

    monkeypatch.setattr(sources.httpx, "AsyncClient", FakeClient)
    report = await validate_sources_live(
        SourcesConfig(rss=[RssSource(name="Example", url="https://example.com/feed")])
    )

    assert report.ok
    assert seen["headers"] == DEFAULT_HTTP_HEADERS
    assert seen["trust_env"] is False


@pytest.mark.asyncio
async def test_live_validation_never_reports_a_blank_transport_error(monkeypatch):
    class FakeClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def get(self, _url):
            raise httpx.ConnectError("")

    monkeypatch.setattr(sources.httpx, "AsyncClient", FakeClient)
    report = await validate_sources_live(
        SourcesConfig(rss=[RssSource(name="Broken", url="https://broken.example/feed")])
    )

    assert not report.ok
    assert report.issues[0].message == "ConnectError"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("response", "message"),
    [
        (
            httpx.Response(
                202,
                headers={"x-amzn-waf-action": "challenge"},
                content=b"verify browser",
            ),
            "HTTP 202 challenge",
        ),
        (httpx.Response(200, content=b""), "HTTP 200 empty response"),
    ],
)
async def test_live_validation_rejects_challenges_and_empty_bodies(
    monkeypatch, response, message
):
    class FakeClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def get(self, url):
            response.request = httpx.Request("GET", url)
            return response

    monkeypatch.setattr(sources.httpx, "AsyncClient", FakeClient)
    report = await validate_sources_live(
        SourcesConfig(rss=[RssSource(name="Blocked", url="https://blocked.example/feed")])
    )

    assert not report.ok
    assert report.issues[0].message == message
