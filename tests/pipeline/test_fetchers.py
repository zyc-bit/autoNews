from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest

from autonews.pipeline import fetchers
from autonews.pipeline.fetchers import (
    ConfiguredSourceDiagnostics,
    _record_from_feed_entry,
    fetch_anthropic_news_source,
    fetch_html_news_source,
    fetch_rss_source,
    parse_anthropic_news_records,
    parse_html_news_records,
)
from autonews.pipeline.sources import RssSource


def test_parse_anthropic_news_records():
    html = """
    <a href="/news/example-post" class="card">
      <h2 class="PublicationList-module-scss-module__title">Example &amp; Update</h2>
      <p>Short summary for researchers.</p>
      <time class="PublicationList-module-scss-module__date">Jul 2, 2026</time>
    </a>
    <a href="/news/example-post" class="duplicate">
      <h2 class="PublicationList-module-scss-module__title">Duplicate</h2>
      <time>Jul 2, 2026</time>
    </a>
    """

    records = parse_anthropic_news_records(
        html,
        since=datetime(2026, 7, 1, tzinfo=UTC),
    )

    assert len(records) == 1
    assert records[0].title == "Example & Update"
    assert records[0].summary == "Short summary for researchers."
    assert records[0].url == "https://www.anthropic.com/news/example-post"
    assert records[0].source == "Anthropic News"
    assert records[0].source_type == "anthropic_news"
    assert records[0].published_at == datetime(2026, 7, 2, tzinfo=UTC)
    assert records[0].metadata["published_calendar_date"] == "2026-07-02"


def test_parse_html_news_records_requires_same_site_and_date():
    html = """
    <main>
      <article>
        <a href="/news/esm-update">新一代地球系统模式完成海气耦合升级</a>
        <span>2026-07-08</span>
      </article>
      <article>
        <a href="https://other.example/news/copied">站外转载不应进入候选</a>
        <span>2026-07-08</span>
      </article>
      <article>
        <a href="/news/no-date">没有日期的旧入口不应进入候选</a>
      </article>
      <article>
        <a href="/news/old">旧新闻会被 since 过滤</a>
        <span>2026-06-01</span>
      </article>
      <a href="/about">关于我们</a>
    </main>
    """

    records = parse_html_news_records(
        html,
        source_name="Example News",
        source_url="https://example.com/news",
        since=datetime(2026, 7, 1, tzinfo=UTC),
    )

    assert len(records) == 1
    assert records[0].title == "新一代地球系统模式完成海气耦合升级"
    assert records[0].url == "https://example.com/news/esm-update"
    assert records[0].source_type == "html_news"
    assert records[0].published_at == datetime(2026, 7, 8, tzinfo=UTC)
    assert records[0].metadata["published_calendar_date"] == "2026-07-08"


def test_parse_html_news_records_rejects_navigation_and_future_dates():
    html = """
    <main>
      <article>
        <a href="/privacy-policy">Read our detailed privacy policy information</a>
        <time>2026-07-20</time>
      </article>
      <article>
        <a href="/news/not-really-news">This innocent looking link has a future timestamp</a>
        <time>2099-01-01</time>
      </article>
    </main>
    """

    records = parse_html_news_records(
        html,
        source_name="Example",
        source_url="https://example.com/news",
        since=datetime(2026, 7, 1, tzinfo=UTC),
    )

    assert records == []


def test_parse_html_news_records_accepts_full_year_english_month_dates():
    html = """
    <ul>
      <li>
        <a href="/research/example-one">
          <time datetime="2026-07-28">Jul 28, 2026</time><span>Model Safety</span>
          <span>Research findings improve model reliability</span>
        </a>
      </li>
      <li>
        <a href="/research/example-two">
          <time>24th July 2026</time><span>Interpretability</span>
          <span>Another study explains internal model behavior</span>
        </a>
      </li>
    </ul>
    """

    records = parse_html_news_records(
        html,
        source_name="Research",
        source_url="https://example.com/research",
        since=datetime(2026, 7, 1, tzinfo=UTC),
    )

    assert [record.url for record in records] == [
        "https://example.com/research/example-one",
        "https://example.com/research/example-two",
    ]
    assert [record.published_at for record in records] == [
        datetime(2026, 7, 28, tzinfo=UTC),
        datetime(2026, 7, 24, tzinfo=UTC),
    ]


def test_english_month_date_uses_a_single_link_semantic_time_context():
    html = f"""
    <ul>
      <li>
        <a href="/news/long-summary">Long range weather research improves forecasts</a>
        <p>{"Detailed forecast context. " * 80}</p>
        <time datetime="00Z">July 22, 2026</time>
      </li>
    </ul>
    """

    records = parse_html_news_records(
        html,
        source_name="Weather Research",
        source_url="https://example.com/news",
        since=datetime(2026, 7, 1, tzinfo=UTC),
    )

    assert len(records) == 1
    assert records[0].published_at == datetime(2026, 7, 22, tzinfo=UTC)


def test_english_month_date_allows_repeated_links_to_one_card_target():
    html = """
    <li>
      <h3><a href="/news/forecast">Long range weather research improves forecasts</a></h3>
      <p>A detailed summary separates the title from its publication date.</p>
      <time datetime="00Z">July 22, 2026</time>
      <a href="/news/forecast">Read Article</a>
    </li>
    """

    records = parse_html_news_records(
        html,
        source_name="Weather Research",
        source_url="https://example.com/news",
        since=datetime(2026, 7, 1, tzinfo=UTC),
    )

    assert len(records) == 1
    assert records[0].published_at == datetime(2026, 7, 22, tzinfo=UTC)


def test_english_month_date_is_not_borrowed_across_neighboring_links():
    html = """
    <article>
      <a href="/news/first">First research article has enough words</a>
      <time>July 28, 2026</time>
      <a href="/news/second">Second research article has enough words</a>
      <time>July 24, 2026</time>
    </article>
    """

    records = parse_html_news_records(
        html,
        source_name="Unsafe shared container",
        source_url="https://example.com/news",
        since=datetime(2026, 7, 1, tzinfo=UTC),
    )

    assert records == []


def test_conflicting_time_attribute_and_visible_english_date_is_rejected():
    html = """
    <li>
      <a href="/news/example">A sufficiently descriptive research article title</a>
      <time datetime="2026-07-27">July 28, 2026</time>
    </li>
    """

    records = parse_html_news_records(
        html,
        source_name="Ambiguous date",
        source_url="https://example.com/news",
        since=datetime(2026, 7, 1, tzinfo=UTC),
    )

    assert records == []


@pytest.mark.parametrize(
    "date_text",
    [
        "July 28",
        "February 30, 2026",
        "December 31, 2099",
        "Jul 282026",
        "28 Jul2026",
        "xJuly 28, 2026",
        "July 28, 2026draft",
    ],
)
def test_english_month_date_requires_valid_full_non_future_date(date_text):
    html = f"""
    <li>
      <a href="/news/example">A sufficiently descriptive research article title</a>
      <time>{date_text}</time>
    </li>
    """

    records = parse_html_news_records(
        html,
        source_name="Invalid date",
        source_url="https://example.com/news",
        since=datetime(2026, 1, 1, tzinfo=UTC),
    )

    assert records == []


def test_parse_html_news_records_bounds_many_unclosed_anchors():
    malformed = ("<a href='/news/unclosed'>unfinished headline " * 30_000) + (
        "2026-07-20"
    )

    records = parse_html_news_records(
        malformed,
        source_name="Malformed",
        source_url="https://example.com/news",
        since=datetime(2026, 7, 1, tzinfo=UTC),
    )

    assert len(records) <= fetchers.MAX_HTML_PARSE_ANCHORS


@pytest.mark.asyncio
async def test_rss_http_200_challenge_is_not_a_successful_empty_source():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text="<html><title>Just a moment...</title><body>Verify you are human</body></html>",
            request=request,
        )

    source = RssSource(name="Challenged feed", url="https://feeds.example/rss")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError, match="not a valid empty feed"):
            await fetch_rss_source(
                client,
                source,
                since=datetime(2026, 7, 1, tzinfo=UTC),
            )


@pytest.mark.asyncio
async def test_rss_non_feed_payload_without_parser_version_is_a_parse_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"message": "not a feed"}, request=request)

    source = RssSource(name="JSON endpoint", url="https://feeds.example/data")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError, match="not a valid empty feed"):
            await fetch_rss_source(
                client,
                source,
                since=datetime(2026, 7, 1, tzinfo=UTC),
            )


@pytest.mark.asyncio
async def test_syntactically_valid_empty_rss_is_a_true_empty_source():
    rss = b"""<?xml version="1.0"?>
    <rss version="2.0"><channel><title>Quiet feed</title>
    <link>https://quiet.example/</link><description>No posts yet</description>
    </channel></rss>"""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=rss, request=request)

    source = RssSource(name="Quiet feed", url="https://quiet.example/rss")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        records = await fetch_rss_source(
            client,
            source,
            since=datetime(2026, 7, 1, tzinfo=UTC),
        )

    assert records == []


@pytest.mark.asyncio
async def test_rss_diagnostics_observe_history_before_since_filter():
    rss = b"""<?xml version="1.0"?>
    <rss version="2.0"><channel><title>Bounded history</title>
      <item><title>Today item</title><link>https://publisher.example/today</link>
        <pubDate>Thu, 30 Jul 2026 10:00:00 GMT</pubDate></item>
      <item><title>Old history anchor</title><link>https://publisher.example/old</link>
        <pubDate>Wed, 01 Jul 2026 10:00:00 GMT</pubDate></item>
    </channel></rss>"""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=rss, request=request)

    diagnostics = ConfiguredSourceDiagnostics()
    source = RssSource(name="Bounded history", url="https://feeds.example/rss")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        records = await fetch_rss_source(
            client,
            source,
            since=datetime(2026, 7, 29, tzinfo=UTC),
            diagnostics=diagnostics,
        )

    assert [record.url for record in records] == ["https://publisher.example/today"]
    assert diagnostics.oldest_observed_at == datetime(
        2026, 7, 1, 10, tzinfo=UTC
    )


@pytest.mark.asyncio
async def test_rss_date_only_evidence_survives_negative_timezone_since_filter():
    rss = b"""<?xml version="1.0"?>
    <rss version="2.0"><channel><title>Date only</title>
      <item><title>Calendar dated item</title>
        <link>https://publisher.example/calendar</link>
        <pubDate>2026-07-30</pubDate></item>
    </channel></rss>"""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=rss, request=request)

    diagnostics = ConfiguredSourceDiagnostics()
    source = RssSource(name="Date only", url="https://feeds.example/date-only")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        records = await fetch_rss_source(
            client,
            source,
            # July 30 midnight UTC is before July 30 begins in Los Angeles.
            since=datetime(2026, 7, 30, 7, tzinfo=UTC),
            diagnostics=diagnostics,
        )

    assert records == []
    assert diagnostics.observed_date_only_dates == {"2026-07-30"}


@pytest.mark.asyncio
async def test_html_date_only_evidence_is_collected_before_filtering():
    html = """
    <article>
      <a href="/news/calendar-update">带自然日但不带时刻的新闻更新条目</a>
      <time>2026-07-30</time>
    </article>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=html, request=request)

    diagnostics = ConfiguredSourceDiagnostics()
    source = RssSource(
        name="Date-only HTML",
        url="https://static.example/news",
        source_type="html_news",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        records = await fetch_html_news_source(
            client,
            source,
            since=datetime(2026, 7, 30, 7, tzinfo=UTC),
            diagnostics=diagnostics,
        )

    assert records == []
    assert diagnostics.observed_date_only_dates == {"2026-07-30"}


@pytest.mark.asyncio
async def test_html_challenge_is_not_empty_but_old_dated_history_is():
    responses = iter(
        (
            "<html><body><h1>Access verification required</h1></body></html>",
            """
            <article>
              <a href="/news/old-update">这是一个具有完整日期的历史新闻条目</a>
              <time>2026-06-01</time>
            </article>
            """,
        )
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=next(responses), request=request)

    source = RssSource(
        name="Static news",
        url="https://static.example/news",
        source_type="html_news",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError, match="no parseable dated history"):
            await fetch_html_news_source(
                client,
                source,
                since=datetime(2026, 7, 1, tzinfo=UTC),
            )
        assert await fetch_html_news_source(
            client,
            source,
            since=datetime(2026, 7, 1, tzinfo=UTC),
        ) == []


@pytest.mark.asyncio
async def test_anthropic_challenge_is_not_empty_but_old_dated_history_is():
    responses = iter(
        (
            "<html><body>Security challenge</body></html>",
            """
            <a href="/news/historical-update">
              <h2>Historical research announcement</h2>
              <time>Jun 1, 2026</time>
            </a>
            """,
        )
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=next(responses), request=request)

    source = RssSource(
        name="Anthropic News",
        url="https://www.anthropic.com/news",
        source_type="anthropic_news",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError, match="no parseable dated history"):
            await fetch_anthropic_news_source(
                client,
                source,
                since=datetime(2026, 7, 1, tzinfo=UTC),
            )
        assert await fetch_anthropic_news_source(
            client,
            source,
            since=datetime(2026, 7, 1, tzinfo=UTC),
        ) == []


def test_rss_entry_retained_fields_are_bounded():
    entry = {
        "id": "raw-" + "i" * 10_000,
        "link": "https://example.com/" + "u" * 10_000,
        "title": "t" * 10_000,
        "authors": [{"name": "a" * 1_000} for _ in range(100)],
        "arxiv_doi": "10.1000/" + "d" * 10_000,
    }

    record = _record_from_feed_entry(
        entry,
        "Untrusted feed",
        "rss",
        source_url="https://feed.example/rss",
    )

    assert len(record.title) == fetchers.TITLE_CHAR_CAP
    assert len(record.url) == fetchers.ARTICLE_URL_CHAR_CAP
    assert len(record.authors) == fetchers.AUTHOR_COUNT_CAP
    assert all(len(author) == fetchers.AUTHOR_CHAR_CAP for author in record.authors)
    assert len(record.doi or "") == fetchers.IDENTIFIER_CHAR_CAP
    assert len(record.metadata["raw_id"]) == fetchers.IDENTIFIER_CHAR_CAP


@pytest.mark.parametrize(
    ("entry_fields", "expected_url", "expected_alt"),
    [
        (
            {
                "media_thumbnail": [
                    {"url": "/images/thumbnail.jpg", "title": "Media thumbnail"}
                ],
                "media_content": [
                    {"url": "/images/content.jpg", "type": "image/jpeg"}
                ],
                "enclosures": [
                    {"href": "/images/enclosure.jpg", "type": "image/jpeg"}
                ],
                "summary": '<img src="/images/body.jpg" alt="Body image">',
            },
            "https://publisher.example/images/thumbnail.jpg",
            "Media thumbnail",
        ),
        (
            {
                "media_content": [
                    {"url": "../images/content.jpg", "medium": "image"}
                ],
                "enclosures": [
                    {"href": "/images/enclosure.jpg", "type": "image/jpeg"}
                ],
                "summary": '<img src="/images/body.jpg" alt="Body image">',
            },
            "https://publisher.example/images/content.jpg",
            None,
        ),
        (
            {
                "enclosures": [
                    {"href": "//cdn.example/enclosure.jpg"}
                ],
                "summary": '<img src="/images/body.jpg" alt="Body image">',
            },
            "https://cdn.example/enclosure.jpg",
            None,
        ),
        (
            {"summary": '<p>Lead</p><img src="body.jpg" alt="Body image">'},
            "https://publisher.example/posts/body.jpg",
            "Body image",
        ),
    ],
)
def test_rss_entry_image_priority_and_relative_url_resolution(
    entry_fields, expected_url, expected_alt
):
    entry = {
        "id": "post-1",
        "link": "https://publisher.example/posts/article.html",
        "title": "Article title",
        **entry_fields,
    }

    record = _record_from_feed_entry(entry, "Publisher", "rss")

    assert record.image_url == expected_url
    assert record.image_alt == expected_alt
    assert record.image_source == "rss"


def test_rss_entry_image_ignores_non_image_and_non_http_candidates():
    entry = {
        "link": "https://publisher.example/posts/article.html",
        "title": "Article title",
        "media_content": [
            {"url": "https://cdn.example/video.mp4", "medium": "video"}
        ],
        "enclosures": [
            {"href": "https://cdn.example/audio.mp3", "type": "audio/mpeg"}
        ],
        "summary": (
            '<img src="data:image/gif;base64,AAAA" alt="Placeholder">'
            '<img src="http://cdn.example/insecure.jpg" alt="Insecure">'
            '<img src="https://user:secret@cdn.example/private.jpg" alt="Credentialed">'
            '<img src="https://127.0.0.1/private.jpg" alt="Loopback">'
            '<img src="https://assets.local/private.jpg" alt="Local name">'
            '<img src="/images/real.jpg" alt="Real image">'
        ),
    }

    record = _record_from_feed_entry(entry, "Publisher", "rss")

    assert record.image_url == "https://publisher.example/images/real.jpg"
    assert record.image_alt == "Real image"


def test_rss_entry_relative_image_uses_feed_url_when_article_link_is_missing():
    record = _record_from_feed_entry(
        {
            "id": "opaque-guid",
            "title": "Article title",
            "summary": '<img src="images/body.jpg">',
        },
        "Publisher",
        "rss",
        source_url="https://publisher.example/feeds/main.xml",
    )

    assert record.image_url == "https://publisher.example/feeds/images/body.jpg"


@pytest.mark.asyncio
async def test_retry_respects_retry_after(monkeypatch):
    attempts = 0
    delays: list[float] = []

    async def factory():
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            request = httpx.Request("GET", "https://api.example.test/papers")
            response = httpx.Response(429, request=request, headers={"Retry-After": "3"})
            raise httpx.HTTPStatusError("rate limited", request=request, response=response)
        return ["ok"]

    async def fake_sleep(delay):
        delays.append(delay)

    monkeypatch.setattr(fetchers.asyncio, "sleep", fake_sleep)

    assert await fetchers._run_with_retry(factory, retries=1) == ["ok"]
    assert delays == [3.0]
