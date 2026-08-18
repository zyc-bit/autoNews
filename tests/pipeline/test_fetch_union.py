from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from autonews.pipeline import fetchers
from autonews.pipeline.fetchers import (
    FetchResult,
    canonicalize_source_url,
    deduplicate_rss_sources,
    fetch_academic_query,
    fetch_configured_sources,
    fetch_general_query,
    fetch_rss_source,
    parse_html_news_records,
)
from autonews.pipeline.sources import RssSource


def test_source_urls_are_canonicalized_and_deduplicated_in_first_seen_order():
    sources = [
        RssSource(name="Shared", url=" HTTPS://Example.COM:443/feed/#old "),
        RssSource(name="Shared duplicate", url="https://example.com/feed/#new"),
        RssSource(name="Personal", url="https://example.com/another?token=A"),
    ]

    result = deduplicate_rss_sources(sources)

    assert canonicalize_source_url(sources[0].url) == "https://example.com/feed/"
    assert [source.name for source in result] == ["Shared", "Personal"]
    assert [source.url for source in result] == [
        "HTTPS://Example.COM:443/feed/#old",
        "https://example.com/another?token=A",
    ]
    assert sources[0].url == " HTTPS://Example.COM:443/feed/#old "


def test_source_canonicalization_keeps_non_root_trailing_slash_distinct():
    without_slash = canonicalize_source_url("https://example.com/feed")
    with_slash = canonicalize_source_url("https://example.com/feed/")

    assert without_slash != with_slash


def test_fetch_errors_redact_url_query_credentials():
    request = httpx.Request(
        "GET", "https://bridge.example/feed?token=TOP-SECRET"
    )
    response = httpx.Response(403, request=request)
    error = httpx.HTTPStatusError(
        "forbidden",
        request=request,
        response=response,
    )

    rendered = fetchers.safe_fetch_error(error)

    assert rendered == "HTTPStatusError: HTTP 403"
    assert "SECRET" not in rendered


@pytest.mark.asyncio
async def test_configured_feed_record_carries_canonical_subscription_url():
    rss = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>Bridge</title><item>
      <title>Personal source item</title>
      <link>https://publisher.example/article</link>
      <pubDate>Fri, 10 Jul 2026 08:00:00 GMT</pubDate>
      <description>From a per-user bridge.</description>
    </item></channel></rss>"""

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/feed/"
        return httpx.Response(200, content=rss, request=request)

    source = RssSource(
        name="Public account bridge",
        url="HTTPS://Feeds.Example:443/feed/#fragment",
        source_type="wechat",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        records = await fetch_rss_source(
            client,
            source,
            since=datetime(2026, 7, 9, tzinfo=UTC),
        )

    assert len(records) == 1
    assert records[0].metadata["canonical_source_url"] == (
        "https://feeds.example/feed/"
    )


@pytest.mark.asyncio
async def test_untrusted_feed_drops_remote_images(monkeypatch):
    rss = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss xmlns:media="http://search.yahoo.com/mrss/" version="2.0">
      <channel><title>Bridge</title><item>
        <title>Personal source item</title>
        <link>https://publisher.example/article</link>
        <pubDate>Fri, 10 Jul 2026 08:00:00 GMT</pubDate>
        <media:thumbnail url="https://images.example/private.jpg" />
        <description><![CDATA[<img src="https://images.example/body.jpg">]]></description>
      </item></channel>
    </rss>"""

    async def fake_get(_client, source):
        return httpx.Response(
            200,
            content=rss,
            request=httpx.Request("GET", source.url),
        )

    monkeypatch.setattr(fetchers, "_get_configured_source", fake_get)
    source = RssSource(
        name="Personal bridge",
        url="https://feeds.example/private.xml",
        untrusted=True,
    )
    async with httpx.AsyncClient(trust_env=False) as client:
        records = await fetch_rss_source(
            client,
            source,
            since=datetime(2026, 7, 9, tzinfo=UTC),
        )

    assert len(records) == 1
    assert records[0].image_url is None
    assert records[0].image_alt is None
    assert records[0].image_source is None


def test_configured_html_record_carries_canonical_subscription_url():
    records = parse_html_news_records(
        """
        <article>
          <a href="/news/update">新一代个性化信息检索系统正式发布</a>
          <time>2026-07-20</time>
        </article>
        """,
        source_name="Example",
        source_url="HTTPS://Example.COM:443/news/#top",
        since=datetime(2026, 7, 1, tzinfo=UTC),
    )

    assert len(records) == 1
    assert records[0].metadata["source_page"] == "HTTPS://Example.COM:443/news/#top"
    assert records[0].metadata["canonical_source_url"] == "https://example.com/news/"


@pytest.mark.asyncio
async def test_configured_sources_only_uses_empty_topic_plan_and_unique_urls(monkeypatch):
    captured = None

    async def fake_fetch_all(topics, rss_sources, **kwargs):
        nonlocal captured
        captured = (topics, rss_sources, kwargs)
        return FetchResult()

    monkeypatch.setattr(fetchers, "fetch_all_sources", fake_fetch_all)
    sources = [
        RssSource(name="First", url="https://example.com/feed/"),
        RssSource(name="Duplicate", url="HTTPS://EXAMPLE.COM:443/feed/#copy"),
    ]

    result = await fetch_configured_sources(
        sources,
        since_delta=timedelta(days=1),
        per_rss_limit=17,
    )

    assert isinstance(result, FetchResult)
    assert captured is not None
    topics, configured, kwargs = captured
    assert topics == []
    assert [source.url for source in configured] == ["https://example.com/feed/"]
    assert kwargs["per_rss_limit"] == 17
    assert kwargs["use_environment_proxy"] is True


@pytest.mark.asyncio
async def test_configured_source_stat_carries_canonical_url(monkeypatch):
    async def empty_fetch(_client, _source, *, since, limit, diagnostics=None):
        diagnostics.oldest_observed_at = datetime(2026, 6, 1, tzinfo=UTC)
        diagnostics.observed_date_only_dates.add("2026-06-01")
        return []

    monkeypatch.setattr(fetchers, "_rss_fetcher_for", lambda _source: empty_fetch)

    result = await fetch_configured_sources(
        [
            RssSource(
                name="Canonical stat",
                url="HTTPS://Feeds.Example:443/feed/#fragment",
            )
        ],
        since_delta=timedelta(days=1),
    )

    assert len(result.stats) == 1
    assert result.stats[0].status == "empty"
    assert result.stats[0].canonical_url == "https://feeds.example/feed/"
    assert result.stats[0].possibly_truncated is False
    assert result.stats[0].coverage_started_at is not None
    assert result.stats[0].coverage_ended_at is not None
    assert result.stats[0].coverage_started_at <= result.stats[0].coverage_ended_at
    assert result.stats[0].oldest_observed_at == datetime(
        2026, 6, 1, tzinfo=UTC
    )
    assert result.stats[0].observed_date_only_dates == ("2026-06-01",)


@pytest.mark.asyncio
async def test_configured_source_stat_marks_limit_sized_result_as_possibly_truncated(
    monkeypatch,
):
    async def capped_fetch(_client, _source, *, since, limit, diagnostics=None):
        return [object() for _ in range(limit)]

    monkeypatch.setattr(fetchers, "_rss_fetcher_for", lambda _source: capped_fetch)

    result = await fetch_configured_sources(
        [RssSource(name="Busy source", url="https://busy.example/feed")],
        since_delta=timedelta(days=2),
        per_rss_limit=2,
    )

    assert len(result.records) == 2
    assert result.stats[0].status == "ok"
    assert result.stats[0].possibly_truncated is True


@pytest.mark.asyncio
async def test_configured_source_parse_failure_is_isolated_as_error(monkeypatch):
    async def invalid_fetch(_client, _source, *, since, limit, diagnostics=None):
        raise ValueError("challenge page")

    monkeypatch.setattr(fetchers, "_rss_fetcher_for", lambda _source: invalid_fetch)

    result = await fetch_configured_sources(
        [RssSource(name="Challenged", url="https://challenge.example/feed")],
        since_delta=timedelta(days=2),
    )

    assert result.records == []
    assert result.stats[0].status == "error"
    assert result.stats[0].error == "ValueError"


@pytest.mark.asyncio
async def test_academic_query_runs_each_provider_once_and_keeps_provider_stats(monkeypatch):
    calls: list[tuple[str, str, int]] = []

    async def fake_arxiv(client, query, *, since, limit):
        calls.append(("arxiv", query, limit))
        return []

    async def fake_openalex(client, query, *, since, limit, contact_email):
        calls.append(("openalex", query, limit))
        return []

    async def fake_semantic(client, query, *, since, limit, api_key):
        calls.append(("semantic_scholar", query, limit))
        return []

    async def no_sleep(delay):
        return None

    monkeypatch.setattr(fetchers, "search_arxiv", fake_arxiv)
    monkeypatch.setattr(fetchers, "search_openalex", fake_openalex)
    monkeypatch.setattr(fetchers, "search_semantic_scholar", fake_semantic)
    monkeypatch.setattr(fetchers.asyncio, "sleep", no_sleep)

    result = await fetch_academic_query(
        "  (embodied AI) AND robotics  ",
        since_delta=timedelta(days=3),
        per_source_limit=11,
    )

    assert calls == [
        ("arxiv", "(embodied AI) AND robotics", 11),
        ("openalex", "(embodied AI) AND robotics", 11),
        ("semantic_scholar", "(embodied AI) AND robotics", 11),
    ]
    assert [stat.source_type for stat in result.stats] == [
        "arxiv",
        "openalex",
        "semantic_scholar",
    ]
    assert all(stat.status == "empty" for stat in result.stats)


@pytest.mark.asyncio
async def test_academic_query_rejects_empty_input():
    with pytest.raises(ValueError, match="must not be empty"):
        await fetch_academic_query("  ", since_delta=timedelta(days=1))


@pytest.mark.asyncio
async def test_academic_provider_records_keep_venue_and_year_for_saved_searches():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.openalex.org":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "https://openalex.org/W1",
                            "title": "Test-time Agents",
                            "publication_date": "2026-07-01",
                            "publication_year": 2026,
                            "primary_location": {
                                "landing_page_url": "https://papers.example/w1",
                                "source": {"display_name": "NeurIPS"},
                            },
                            "authorships": [],
                        }
                    ]
                },
                request=request,
            )
        assert request.url.host == "api.semanticscholar.org"
        assert "venue" in request.url.params["fields"]
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "paperId": "S1",
                        "title": "Test-time Agents",
                        "url": "https://papers.example/s1",
                        "abstract": "Accepted paper",
                        "authors": [],
                        "year": 2026,
                        "venue": "NeurIPS",
                        "publicationDate": "2026-07-02",
                        "externalIds": {},
                    }
                ]
            },
            request=request,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        since = datetime(2026, 1, 1, tzinfo=UTC)
        openalex = await fetchers.search_openalex(
            client, "NeurIPS 2026", since=since, limit=5
        )
        semantic = await fetchers.search_semantic_scholar(
            client, "NeurIPS 2026", since=since, limit=5
        )

    assert openalex[0].metadata["venue"] == "NeurIPS"
    assert openalex[0].metadata["year"] == 2026
    assert semantic[0].metadata["venue"] == "NeurIPS"
    assert semantic[0].metadata["year"] == 2026


@pytest.mark.asyncio
async def test_brave_general_search_returns_structured_recent_records():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["X-Subscription-Token"] == "brave-key"
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "AI Agent 产品正式发布",
                        "url": "https://publisher.example/agent-launch",
                        "description": "面向企业的新产品。",
                        "page_age": "2026-07-26T08:00:00Z",
                        "profile": {"long_name": "Publisher"},
                    }
                ]
            },
            request=request,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        records = await fetchers.search_brave_news(
            client,
            "AI Agent 产品",
            since=datetime(2026, 7, 25, tzinfo=UTC),
            limit=5,
            api_key="brave-key",
        )

    assert [row.url for row in records] == [
        "https://publisher.example/agent-launch"
    ]
    assert records[0].source == "Publisher"
    assert records[0].metadata["search_provider"] == "brave"


@pytest.mark.asyncio
async def test_general_search_auto_uses_configured_brave_key(monkeypatch):
    calls = []

    async def fake_brave(client, query, *, since, limit, api_key):
        calls.append((query, limit, api_key))
        return []

    monkeypatch.setattr(fetchers, "search_brave_news", fake_brave)

    result = await fetch_general_query(
        "robotics startup",
        since_delta=timedelta(days=1),
        per_source_limit=7,
        provider="auto",
        brave_api_key="brave-key",
    )

    assert calls == [("robotics startup", 7, "brave-key")]
    assert result.stats[0].status == "empty"


@pytest.mark.asyncio
async def test_openai_web_search_uses_responses_sources_and_annotations(monkeypatch):
    import openai

    captured = {}

    class FakeResponse:
        def model_dump(self):
            return {
                "output": [
                    {
                        "type": "web_search_call",
                        "action": {
                            "type": "search",
                            "sources": [
                                {"type": "url", "url": "https://news.example/a"}
                            ],
                        },
                    },
                    {
                        "type": "message",
                        "content": [
                            {
                                "type": "output_text",
                                "text": "Result",
                                "annotations": [
                                    {
                                        "type": "url_citation",
                                        "url": "https://news.example/a",
                                        "title": "Embodied AI startup launches robot",
                                    }
                                ],
                            }
                        ],
                    },
                ]
            }

    class FakeResponses:
        async def create(self, **kwargs):
            captured.update(kwargs)
            return FakeResponse()

    class FakeClient:
        def __init__(self, **kwargs):
            self.responses = FakeResponses()
            self.http_client = kwargs["http_client"]

        async def close(self):
            await self.http_client.aclose()

    monkeypatch.setattr(openai, "AsyncOpenAI", FakeClient)

    records = await fetchers.search_openai_web(
        "embodied AI startup",
        since=datetime(2026, 7, 26, tzinfo=UTC),
        limit=5,
        api_key="web-key",
        model="gpt-5.6-luna",
        timeout=10,
    )

    assert captured["tools"] == [
        {"type": "web_search", "search_context_size": "low"}
    ]
    assert captured["include"] == ["web_search_call.action.sources"]
    assert [record.url for record in records] == ["https://news.example/a"]
    assert records[0].title == "Embodied AI startup launches robot"
    assert records[0].metadata["published_at_inferred"] is True


@pytest.mark.asyncio
async def test_openai_web_search_filters_url_inferred_old_dates(monkeypatch):
    import openai

    class FakeResponse:
        def model_dump(self):
            return {
                "output": [
                    {
                        "type": "web_search_call",
                        "action": {
                            "sources": [
                                {
                                    "type": "url",
                                    "url": "https://news.example/2024/01/02/old",
                                },
                                {
                                    "type": "url",
                                    "url": "https://news.example/2026/07/27/current",
                                },
                            ]
                        },
                    },
                    {
                        "type": "message",
                        "content": [
                            {
                                "annotations": [
                                    {
                                        "type": "url_citation",
                                        "url": "https://news.example/2024/01/02/old",
                                        "title": "Old result",
                                    },
                                    {
                                        "type": "url_citation",
                                        "url": "https://news.example/2026/07/27/current",
                                        "title": "Current result",
                                    },
                                ]
                            }
                        ],
                    },
                ]
            }

    class FakeResponses:
        async def create(self, **kwargs):
            return FakeResponse()

    class FakeClient:
        def __init__(self, **kwargs):
            self.responses = FakeResponses()
            self.http_client = kwargs["http_client"]

        async def close(self):
            await self.http_client.aclose()

    monkeypatch.setattr(openai, "AsyncOpenAI", FakeClient)

    records = await fetchers.search_openai_web(
        "robotics",
        since=datetime(2026, 7, 26, tzinfo=UTC),
        limit=5,
        api_key="web-key",
        model="gpt-5.6-luna",
        timeout=10,
    )

    assert [record.title for record in records] == ["Current result"]
    assert records[0].metadata["published_at_inferred"] is True
