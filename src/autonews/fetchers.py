"""External source fetchers."""

from __future__ import annotations

import asyncio
import html
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlencode, urljoin, urlparse

import feedparser
import httpx

from autonews.models import SourceRecord, stable_hash, utc_now
from autonews.sources import RssSource
from autonews.topics import TopicConfig, build_topic_query

logger = logging.getLogger(__name__)

ARXIV_API_URL = "https://export.arxiv.org/api/query"
OPENALEX_API_URL = "https://api.openalex.org/works"
SEMANTIC_SCHOLAR_API_URL = "https://api.semanticscholar.org/graph/v1/paper/search"
ANTHROPIC_NEWS_URL = "https://www.anthropic.com/news"
HF_DAILY_PAPERS_URL = "https://huggingface.co/api/daily_papers"

# 桌面浏览器 UA：部分站点对默认 httpx UA 返回 403/挑战页。
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)
DEFAULT_HEADERS = {"User-Agent": DEFAULT_USER_AGENT}

# RSS/网页正文抽取时的存储上限，避免把整篇长文塞进 summary。
SUMMARY_CHAR_CAP = 4000
HTML_NEWS_SUMMARY_CAP = 1000

# 抓取并发上限（信号量），避免一次性打爆所有源。
FETCH_CONCURRENCY = 10

NOISE_LINK_TEXTS = {
    "首页",
    "更多",
    "查看更多",
    "查看详情",
    "详情",
    "新闻",
    "新闻动态",
    "新闻资讯",
    "产品",
    "解决方案",
    "关于我们",
    "联系我们",
    "加入我们",
    "隐私政策",
    "法律声明",
    "用户协议",
    "登录",
    "注册",
}


@dataclass
class SourceStat:
    """单个信源一次抓取的健康状况，用于运行元数据与排障。"""

    name: str
    source_type: str
    status: str = "ok"  # ok / empty / error
    count: int = 0
    error: str | None = None


@dataclass
class FetchResult:
    records: list[SourceRecord] = field(default_factory=list)
    stats: list[SourceStat] = field(default_factory=list)

    @property
    def ok_sources(self) -> int:
        return sum(1 for stat in self.stats if stat.status == "ok")

    @property
    def failed_sources(self) -> list[SourceStat]:
        return [stat for stat in self.stats if stat.status == "error"]


def http_proxy_from_env() -> str | None:
    """可选代理：读取 AUTO_NEWS_HTTP_PROXY（因为客户端用 trust_env=False）。"""

    return (
        os.environ.get("AUTO_NEWS_HTTP_PROXY")
        or os.environ.get("AUTONEWS_HTTP_PROXY")
        or None
    )


def make_client(*, timeout: float = 45.0, proxy: str | None = None) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=timeout,
        follow_redirects=True,
        trust_env=False,
        headers=DEFAULT_HEADERS,
        proxy=proxy,
    )


def _entry_datetime(entry: Any) -> datetime:
    for attr in ("published", "updated", "created"):
        value = entry.get(attr)
        if not value:
            continue
        try:
            parsed = parsedate_to_datetime(value)
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
        except (TypeError, ValueError):
            continue
    parsed_tuple = entry.get("published_parsed") or entry.get("updated_parsed")
    if parsed_tuple:
        return datetime(*parsed_tuple[:6], tzinfo=UTC)
    return utc_now()


def _clean_text(value: str | None) -> str:
    if not value:
        return ""
    stripped = re.sub(r"<[^>]+>", " ", value)
    stripped = html.unescape(stripped)
    return re.sub(r"\s+", " ", stripped).strip()


def _longest_content(entry: Any) -> str:
    """取 feed entry 里最长的正文块（content:encoded / content 数组）。"""

    best = ""
    contents = entry.get("content") or []
    if isinstance(contents, list):
        for block in contents:
            value = block.get("value") if isinstance(block, dict) else None
            if value and len(value) > len(best):
                best = value
    return best


def _entry_summary(entry: Any) -> str:
    """优先取全文正文，回退到 summary/description；清洗并截断。"""

    raw = _longest_content(entry)
    fallback = entry.get("summary") or entry.get("description") or ""
    if len(fallback) > len(raw):
        raw = fallback
    cleaned = _clean_text(raw)
    return cleaned[:SUMMARY_CHAR_CAP]


def _parse_anthropic_date(value: str, fallback: datetime) -> datetime:
    cleaned = _clean_text(value)
    for fmt in ("%b %d, %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(cleaned, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    return fallback


def _first_clean_match(pattern: str, text: str) -> str:
    match = re.search(pattern, text, flags=re.I | re.S)
    return _clean_text(match.group(1)) if match else ""


def _same_site(left: str, right: str) -> bool:
    def normalize(host: str) -> str:
        return host.lower().removeprefix("www.")

    return normalize(urlparse(left).netloc) == normalize(urlparse(right).netloc)


def _without_fragment(url: str) -> str:
    parsed = urlparse(url)
    return parsed._replace(fragment="").geturl()


def _summary_from_anthropic_block(block: str, title: str, date_text: str) -> str:
    for match in re.finditer(r"<p[^>]*>(.*?)</p>", block, flags=re.I | re.S):
        summary = _clean_text(match.group(1))
        if summary and summary not in {title, date_text}:
            return summary
    return ""


def _abstract_from_openalex(value: Any) -> str:
    if not isinstance(value, dict):
        return ""
    positions: dict[int, str] = {}
    for token, indexes in value.items():
        for index in indexes or []:
            positions[int(index)] = token
    return " ".join(positions[index] for index in sorted(positions))


def _extract_arxiv_id(url: str) -> str | None:
    match = re.search(r"arxiv\.org/(?:abs|pdf)/([^?#]+)", url)
    if match:
        return match.group(1).replace(".pdf", "")
    match = re.search(r"oai:arXiv\.org:(.+)$", url)
    return match.group(1) if match else None


def _metadata_with_weight(
    metadata: dict[str, Any] | None = None, source_weight: float | None = None
) -> dict[str, Any]:
    merged = dict(metadata or {})
    if source_weight is not None:
        merged["source_weight"] = source_weight
    return merged


def _record_from_feed_entry(
    entry: Any, source: str, source_type: str, source_weight: float | None = None
) -> SourceRecord:
    url = entry.get("link") or entry.get("id") or ""
    title = _clean_text(entry.get("title")) or url
    summary = _entry_summary(entry)
    authors = []
    for author in entry.get("authors", []) or []:
        if isinstance(author, dict) and author.get("name"):
            authors.append(author["name"])
    doi = entry.get("arxiv_doi") or entry.get("dc_identifier")
    arxiv_id = _extract_arxiv_id(url) or _extract_arxiv_id(entry.get("id") or "")
    item_id = arxiv_id or doi or url or title
    return SourceRecord(
        id=stable_hash(item_id),
        title=title,
        summary=summary,
        url=url,
        source=source,
        source_type=source_type,
        published_at=_entry_datetime(entry),
        authors=authors,
        doi=doi,
        arxiv_id=arxiv_id,
        metadata=_metadata_with_weight({"raw_id": entry.get("id")}, source_weight),
    )


async def fetch_rss_source(
    client: httpx.AsyncClient,
    source: RssSource,
    *,
    since: datetime,
    limit: int = 50,
) -> list[SourceRecord]:
    response = await client.get(source.url)
    response.raise_for_status()
    feed = feedparser.parse(response.content)
    records: list[SourceRecord] = []
    for entry in feed.entries:
        record = _record_from_feed_entry(entry, source.name, source.source_type, source.weight)
        if record.published_at >= since:
            records.append(record)
    # 先按时间过滤再截断，避免头部旧条目挤掉窗口内的新条目。
    records.sort(key=lambda item: item.published_at, reverse=True)
    return records[:limit]


async def fetch_hf_daily_papers(
    client: httpx.AsyncClient,
    source: RssSource,
    *,
    since: datetime,
    limit: int = 60,
) -> list[SourceRecord]:
    """Hugging Face Daily Papers：社区精选论文 JSON API。"""

    response = await client.get(source.url)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, list):
        return []
    records: list[SourceRecord] = []
    for entry in payload:
        paper = entry.get("paper") if isinstance(entry, dict) else None
        if not isinstance(paper, dict):
            continue
        arxiv_id = paper.get("id")
        url = f"https://arxiv.org/abs/{arxiv_id}" if arxiv_id else paper.get("url")
        if not url:
            continue
        published_raw = (
            paper.get("publishedAt") or entry.get("publishedAt") or entry.get("date")
        )
        try:
            published_at = (
                datetime.fromisoformat(str(published_raw).replace("Z", "+00:00"))
                if published_raw
                else since
            )
            if published_at.tzinfo is None:
                published_at = published_at.replace(tzinfo=UTC)
        except ValueError:
            published_at = since
        if published_at < since:
            continue
        authors = [
            a.get("name")
            for a in paper.get("authors", []) or []
            if isinstance(a, dict) and a.get("name")
        ]
        upvotes = paper.get("upvotes") or 0
        records.append(
            SourceRecord(
                id=stable_hash(f"arxiv:{arxiv_id}" if arxiv_id else url),
                title=_clean_text(paper.get("title")) or url,
                summary=_clean_text(paper.get("summary"))[:SUMMARY_CHAR_CAP],
                url=url,
                source=source.name,
                source_type="hf_papers",
                published_at=published_at,
                authors=authors,
                arxiv_id=arxiv_id,
                metadata=_metadata_with_weight(
                    {"upvotes": upvotes, "num_comments": paper.get("numComments")},
                    source.weight,
                ),
            )
        )
    records.sort(key=lambda item: item.published_at, reverse=True)
    return records[:limit]


def parse_anthropic_news_records(
    html_text: str,
    *,
    source_name: str = "Anthropic News",
    source_weight: float | None = None,
    since: datetime | None = None,
    limit: int = 50,
) -> list[SourceRecord]:
    """Parse Anthropic's official news page into source records."""

    cutoff = since or datetime.min.replace(tzinfo=UTC)
    records: list[SourceRecord] = []
    seen_urls: set[str] = set()
    pattern = r'(<a\s+[^>]*href=["\'](?P<href>/news/[^"\']+)["\'][^>]*>.*?</a>)'
    for match in re.finditer(pattern, html_text, flags=re.I | re.S):
        if len(records) >= limit:
            break
        href = match.group("href").rstrip("\\")
        url = urljoin(ANTHROPIC_NEWS_URL, href)
        if url in seen_urls:
            continue
        seen_urls.add(url)
        block = match.group(1)
        title = (
            _first_clean_match(r'<h[1-6][^>]*class=["\'][^"\']*title[^"\']*["\'][^>]*>(.*?)</h[1-6]>', block)
            or _first_clean_match(r'<[^>]+class=["\'][^"\']*__title[^"\']*["\'][^>]*>(.*?)</[^>]+>', block)
            or _first_clean_match(r"<h[1-6][^>]*>(.*?)</h[1-6]>", block)
        )
        if not title:
            continue
        date_text = _first_clean_match(r"<time[^>]*>(.*?)</time>", block)
        published_at = _parse_anthropic_date(date_text, utc_now())
        if published_at < cutoff:
            continue
        summary = _summary_from_anthropic_block(block, title, date_text)
        records.append(
            SourceRecord(
                id=stable_hash(url),
                title=title,
                summary=summary,
                url=url,
                source=source_name,
                source_type="anthropic_news",
                published_at=published_at,
                metadata=_metadata_with_weight({"raw_date": date_text}, source_weight),
            )
        )
    return records


async def fetch_anthropic_news_source(
    client: httpx.AsyncClient,
    source: RssSource,
    *,
    since: datetime,
    limit: int = 50,
) -> list[SourceRecord]:
    response = await client.get(source.url)
    response.raise_for_status()
    return parse_anthropic_news_records(
        response.text,
        source_name=source.name,
        source_weight=source.weight,
        since=since,
        limit=limit,
    )


def _coerce_date(year: int, month: int, day: int) -> datetime | None:
    try:
        return datetime(year, month, day, tzinfo=UTC)
    except ValueError:
        return None


def _date_from_html_context(text: str) -> datetime | None:
    cleaned = _clean_text(text)
    patterns = (
        # 2026-07-09 / 2026.07.09 / 2026年07月09日
        r"(?P<y>20\d{2})\s*[-./年]\s*(?P<m>\d{1,2})\s*[-./月]\s*(?P<d>\d{1,2})\s*日?",
        # 07.09.2026 / 07-09-2026
        r"(?P<m>\d{1,2})\s*[-./]\s*(?P<d>\d{1,2})\s*[-./]\s*(?P<y>20\d{2})",
        # 09. 2026-07 (common after line-wrapped day/month cards)
        r"(?P<d>\d{1,2})\s*[.]\s*(?P<y>20\d{2})\s*[-./]\s*(?P<m>\d{1,2})",
    )
    for pattern in patterns:
        match = re.search(pattern, cleaned)
        if not match:
            continue
        parts = {key: int(value) for key, value in match.groupdict().items()}
        parsed = _coerce_date(parts["y"], parts["m"], parts["d"])
        if parsed:
            return parsed
    return None


def _anchor_label(block: str) -> str:
    for pattern in (
        r"<h[1-6][^>]*>(.*?)</h[1-6]>",
        r'<[^>]+class=["\'][^"\']*(?:title|headline)[^"\']*["\'][^>]*>(.*?)</[^>]+>',
    ):
        value = _first_clean_match(pattern, block)
        if value:
            return value
    for attr in ("title", "aria-label"):
        value = _first_clean_match(rf'{attr}=["\']([^"\']+)["\']', block)
        if value:
            return value
    text = _clean_text(block)
    if text:
        return text
    return ""


def _looks_like_news_title(title: str) -> bool:
    if not title or title in NOISE_LINK_TEXTS:
        return False
    if len(title) < 8 or len(title) > 160:
        return False
    if any(noise in title for noise in ("版权所有", "ICP备", "公网安备", "二维码", "扫一扫")):
        return False
    has_cjk = any("\u3400" <= char <= "\u9fff" for char in title)
    if has_cjk:
        return True
    return len(title.split()) >= 4


def _html_item_context(html_text: str, start: int, end: int) -> str:
    for tag in ("article", "li", "tr"):
        prefix = html_text[max(0, start - 1200) : start]
        suffix = html_text[end : min(len(html_text), end + 1200)]
        openings = list(re.finditer(rf"<{tag}\b[^>]*>", prefix, flags=re.I))
        closing = re.search(rf"</{tag}>", suffix, flags=re.I)
        if openings and closing:
            block_start = start - len(prefix) + openings[-1].start()
            block_end = end + closing.end()
            return html_text[block_start:block_end]
    return html_text[max(0, start - 220) : min(len(html_text), end + 220)]


def parse_html_news_records(
    html_text: str,
    *,
    source_name: str,
    source_url: str,
    source_type: str = "html_news",
    source_weight: float | None = None,
    since: datetime | None = None,
    limit: int = 50,
) -> list[SourceRecord]:
    """Parse a conservative list of dated news links from a static HTML page."""

    cutoff = since or datetime.min.replace(tzinfo=UTC)
    records: list[SourceRecord] = []
    seen_urls: set[str] = set()
    anchor_pattern = r'(<a\s+[^>]*href=["\'](?P<href>[^"\']+)["\'][^>]*>.*?</a>)'
    for match in re.finditer(anchor_pattern, html_text, flags=re.I | re.S):
        block = match.group(1)
        href = html.unescape(match.group("href")).strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        url = _without_fragment(urljoin(source_url, href))
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not _same_site(url, source_url):
            continue
        title = _anchor_label(block)
        if not _looks_like_news_title(title):
            continue
        context = _html_item_context(html_text, match.start(), match.end())
        published_at = _date_from_html_context(context)
        if not published_at or published_at < cutoff:
            continue
        if url in seen_urls:
            continue
        seen_urls.add(url)
        records.append(
            SourceRecord(
                id=stable_hash(url),
                title=title,
                summary=_clean_text(context)[:HTML_NEWS_SUMMARY_CAP],
                url=url,
                source=source_name,
                source_type=source_type,
                published_at=published_at,
                metadata=_metadata_with_weight({"source_page": source_url}, source_weight),
            )
        )
    records.sort(key=lambda item: item.published_at, reverse=True)
    return records[:limit]


async def fetch_html_news_source(
    client: httpx.AsyncClient,
    source: RssSource,
    *,
    since: datetime,
    limit: int = 50,
) -> list[SourceRecord]:
    response = await client.get(source.url)
    response.raise_for_status()
    return parse_html_news_records(
        response.text,
        source_name=source.name,
        source_url=source.url,
        source_type=source.source_type,
        source_weight=source.weight,
        since=since,
        limit=limit,
    )


async def search_arxiv(
    client: httpx.AsyncClient,
    topic: TopicConfig | str,
    *,
    since: datetime,
    limit: int = 25,
) -> list[SourceRecord]:
    query = build_topic_query(topic) if isinstance(topic, TopicConfig) else topic
    params = {
        "search_query": f"all:({query})",
        "start": "0",
        "max_results": str(limit),
        "sortBy": "submittedDate",
        "sortOrder": "descending",
    }
    response = await client.get(f"{ARXIV_API_URL}?{urlencode(params)}")
    response.raise_for_status()
    feed = feedparser.parse(response.content)
    records = [
        _record_from_feed_entry(entry, "arXiv API", "arxiv") for entry in feed.entries
    ]
    return [record for record in records if record.published_at >= since]


async def search_openalex(
    client: httpx.AsyncClient,
    topic: TopicConfig | str,
    *,
    since: datetime,
    limit: int = 25,
    contact_email: str | None = None,
) -> list[SourceRecord]:
    query = build_topic_query(topic) if isinstance(topic, TopicConfig) else topic
    params = {
        "search": query,
        "filter": f"from_publication_date:{since.date().isoformat()}",
        "sort": "publication_date:desc",
        "per-page": str(limit),
        # 提供联系邮箱可进入 OpenAlex "polite pool"，大幅降低 429 概率。
        "mailto": contact_email
        or os.environ.get("AUTO_NEWS_CONTACT_EMAIL")
        or os.environ.get("AUTONEWS_CONTACT_EMAIL")
        or "autonews-bot@users.noreply.github.com",
    }
    response = await client.get(OPENALEX_API_URL, params=params)
    response.raise_for_status()
    results = response.json().get("results", [])
    records: list[SourceRecord] = []
    for work in results:
        primary_location = work.get("primary_location") or {}
        url = work.get("doi") or work.get("id") or primary_location.get("landing_page_url")
        if not url:
            continue
        published = work.get("publication_date") or since.date().isoformat()
        try:
            published_at = datetime.fromisoformat(published).replace(tzinfo=UTC)
        except ValueError:
            published_at = since
        authors = [
            authorship.get("author", {}).get("display_name")
            for authorship in work.get("authorships", [])
            if authorship.get("author", {}).get("display_name")
        ]
        records.append(
            SourceRecord(
                id=stable_hash(work.get("id") or url),
                title=_clean_text(work.get("title")) or url,
                summary=_clean_text(_abstract_from_openalex(work.get("abstract_inverted_index"))),
                url=url,
                source="OpenAlex",
                source_type="openalex",
                published_at=published_at,
                authors=authors,
                doi=work.get("doi"),
                metadata={
                    "openalex_id": work.get("id"),
                    "cited_by_count": work.get("cited_by_count"),
                },
            )
        )
    return records


async def search_semantic_scholar(
    client: httpx.AsyncClient,
    topic: TopicConfig | str,
    *,
    since: datetime,
    limit: int = 25,
    api_key: str | None = None,
) -> list[SourceRecord]:
    query = build_topic_query(topic) if isinstance(topic, TopicConfig) else topic
    params = {
        "query": query,
        "limit": str(limit),
        "fields": "title,abstract,url,authors,year,publicationDate,externalIds,citationCount",
    }
    # 无 key 时 Semantic Scholar 限流极严（共享池），有 key 则放宽。
    api_key = api_key or os.environ.get("SEMANTIC_SCHOLAR_API_KEY")
    headers = {"x-api-key": api_key} if api_key else None
    response = await client.get(SEMANTIC_SCHOLAR_API_URL, params=params, headers=headers)
    response.raise_for_status()
    papers = response.json().get("data", [])
    records: list[SourceRecord] = []
    for paper in papers:
        url = paper.get("url") or ""
        if not url:
            continue
        publication_date = paper.get("publicationDate")
        if publication_date:
            try:
                published_at = datetime.fromisoformat(publication_date).replace(tzinfo=UTC)
            except ValueError:
                published_at = since
        else:
            year = paper.get("year") or since.year
            published_at = datetime(int(year), 1, 1, tzinfo=UTC)
        if published_at < since:
            continue
        external = paper.get("externalIds") or {}
        records.append(
            SourceRecord(
                id=stable_hash(paper.get("paperId") or url),
                title=_clean_text(paper.get("title")) or url,
                summary=_clean_text(paper.get("abstract")),
                url=url,
                source="Semantic Scholar",
                source_type="semantic_scholar",
                published_at=published_at,
                authors=[
                    author.get("name")
                    for author in paper.get("authors", [])
                    if author.get("name")
                ],
                doi=external.get("DOI"),
                arxiv_id=external.get("ArXiv"),
                metadata={
                    "paper_id": paper.get("paperId"),
                    "citation_count": paper.get("citationCount"),
                },
            )
        )
    return records


async def fetch_url_metadata(client: httpx.AsyncClient, url: str) -> dict[str, str]:
    response = await client.get(url)
    response.raise_for_status()
    text = response.text[:100_000]
    title_match = re.search(r"<title[^>]*>(.*?)</title>", text, flags=re.I | re.S)
    description_match = re.search(
        r'<meta[^>]+name=["\']description["\'][^>]+content=["\'](.*?)["\']',
        text,
        flags=re.I | re.S,
    )
    return {
        "url": url,
        "title": _clean_text(title_match.group(1) if title_match else ""),
        "description": _clean_text(description_match.group(1) if description_match else ""),
    }


async def _run_with_retry(coro_factory, *, retries: int = 1):
    """执行抓取协程，失败后重试 `retries` 次；返回结果或抛出最后一次异常。"""

    attempt = 0
    while True:
        try:
            return await coro_factory()
        except (httpx.HTTPError, ValueError) as exc:
            if attempt >= retries:
                raise exc
            attempt += 1
            delay = 0.8 * (2 ** (attempt - 1))
            if isinstance(exc, httpx.HTTPStatusError):
                retry_after = exc.response.headers.get("retry-after")
                if retry_after:
                    try:
                        delay = max(delay, float(retry_after))
                    except ValueError:
                        pass
            await asyncio.sleep(min(delay, 30.0))


def _rss_fetcher_for(source: RssSource):
    if source.source_type == "anthropic_news":
        return fetch_anthropic_news_source
    if source.source_type == "hf_papers":
        return fetch_hf_daily_papers
    if source.source_type == "html_news":
        return fetch_html_news_source
    return fetch_rss_source


async def fetch_all_sources(
    topics: list[TopicConfig],
    rss_sources: list[RssSource],
    *,
    since_delta: timedelta,
    per_topic_limit: int = 25,
    per_rss_limit: int = 60,
    proxy: str | None = None,
    contact_email: str | None = None,
    semantic_scholar_api_key: str | None = None,
    timeout: float = 45.0,
) -> FetchResult:
    """并行抓取所有学术 API 与配置源，返回记录与逐源健康统计。"""

    since = utc_now() - since_delta
    proxy = proxy if proxy is not None else http_proxy_from_env()
    sem = asyncio.Semaphore(FETCH_CONCURRENCY)
    # OpenAlex / Semantic Scholar 限流严格：串行化 + 礼貌间隔，避免 429。
    strict_lock = asyncio.Lock()
    result = FetchResult()

    if timeout <= 0:
        raise ValueError("source fetch timeout must be positive")

    async with make_client(timeout=timeout, proxy=proxy) as client:

        async def run_labeled(name: str, source_type: str, factory, *, retries: int = 1):
            async with sem:
                stat = SourceStat(name=name, source_type=source_type)
                try:
                    records = await _run_with_retry(factory, retries=retries)
                except (httpx.HTTPError, ValueError) as exc:
                    stat.status = "error"
                    stat.error = f"{type(exc).__name__}: {exc}"[:200]
                    logger.warning("fetch failed for %s: %s", name, exc)
                    return stat, []
                stat.count = len(records)
                stat.status = "ok" if records else "empty"
                return stat, records

        async def strict_call(fetcher, topic, **kwargs):
            async with strict_lock:
                await asyncio.sleep(1.1)  # 礼貌间隔，进入慢速安全区
                return await fetcher(
                    client,
                    topic,
                    since=since,
                    limit=per_topic_limit,
                    **kwargs,
                )

        tasks = []
        # 学术 API：仅对 academic_search=True 的主题发查询。
        for topic in topics:
            if not topic.academic_search:
                continue
            tasks.append(
                run_labeled(
                    f"arXiv API · {topic.id}",
                    "arxiv",
                    lambda t=topic: search_arxiv(client, t, since=since, limit=per_topic_limit),
                )
            )
            strict_fetchers = (
                (search_openalex, "OpenAlex", {"contact_email": contact_email}),
                (
                    search_semantic_scholar,
                    "Semantic Scholar",
                    {"api_key": semantic_scholar_api_key},
                ),
            )
            for fetcher, label, fetcher_kwargs in strict_fetchers:
                tasks.append(
                    run_labeled(
                        f"{label} · {topic.id}",
                        fetcher.__name__.replace("search_", ""),
                        lambda f=fetcher, t=topic, kw=fetcher_kwargs: strict_call(f, t, **kw),
                        retries=2,
                    )
                )
        # 配置源（RSS / HF papers / Anthropic 页面 / 公众号桥接）。
        for source in rss_sources:
            fetcher = _rss_fetcher_for(source)
            tasks.append(
                run_labeled(
                    source.name,
                    source.source_type,
                    lambda f=fetcher, s=source: f(client, s, since=since, limit=per_rss_limit),
                )
            )

        for stat, records in await asyncio.gather(*tasks):
            result.stats.append(stat)
            result.records.extend(records)

    return result
