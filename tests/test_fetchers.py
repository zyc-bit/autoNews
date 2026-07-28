from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest

from autonews import fetchers
from autonews.fetchers import (
    _record_from_feed_entry,
    parse_anthropic_news_records,
    parse_html_news_records,
)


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
