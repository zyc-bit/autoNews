"""External source fetchers."""

from __future__ import annotations

import html
import re
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlencode, urljoin

import feedparser
import httpx

from autonews.models import SourceRecord, stable_hash, utc_now
from autonews.sources import RssSource
from autonews.topics import TopicConfig, build_topic_query

ARXIV_API_URL = "https://export.arxiv.org/api/query"
OPENALEX_API_URL = "https://api.openalex.org/works"
SEMANTIC_SCHOLAR_API_URL = "https://api.semanticscholar.org/graph/v1/paper/search"
ANTHROPIC_NEWS_URL = "https://www.anthropic.com/news"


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


def _record_from_feed_entry(entry: Any, source: str, source_type: str) -> SourceRecord:
    url = entry.get("link") or entry.get("id") or ""
    title = _clean_text(entry.get("title")) or url
    summary = _clean_text(entry.get("summary") or entry.get("description"))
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
        metadata={"raw_id": entry.get("id")},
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
    for entry in feed.entries[:limit]:
        record = _record_from_feed_entry(entry, source.name, source.source_type)
        if record.published_at >= since:
            records.append(record)
    return records


def parse_anthropic_news_records(
    html_text: str,
    *,
    source_name: str = "Anthropic News",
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
                metadata={"raw_date": date_text},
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
) -> list[SourceRecord]:
    query = build_topic_query(topic) if isinstance(topic, TopicConfig) else topic
    params = {
        "search": query,
        "filter": f"from_publication_date:{since.date().isoformat()}",
        "sort": "publication_date:desc",
        "per-page": str(limit),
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
) -> list[SourceRecord]:
    query = build_topic_query(topic) if isinstance(topic, TopicConfig) else topic
    params = {
        "query": query,
        "limit": str(limit),
        "fields": "title,abstract,url,authors,year,publicationDate,externalIds,citationCount",
    }
    response = await client.get(SEMANTIC_SCHOLAR_API_URL, params=params)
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


async def fetch_all_sources(
    topics: list[TopicConfig],
    rss_sources: list[RssSource],
    *,
    since_delta: timedelta,
    per_topic_limit: int = 25,
    per_rss_limit: int = 50,
) -> list[SourceRecord]:
    since = utc_now() - since_delta
    records: list[SourceRecord] = []
    async with httpx.AsyncClient(
        timeout=20.0,
        follow_redirects=True,
        trust_env=False,
    ) as client:
        for topic in topics:
            for fetcher in (search_arxiv, search_openalex, search_semantic_scholar):
                try:
                    records.extend(
                        await fetcher(client, topic, since=since, limit=per_topic_limit)
                    )
                except httpx.HTTPError:
                    continue
        for source in rss_sources:
            try:
                if source.source_type == "anthropic_news":
                    records.extend(
                        await fetch_anthropic_news_source(
                            client, source, since=since, limit=per_rss_limit
                        )
                    )
                    continue
                records.extend(
                    await fetch_rss_source(
                        client, source, since=since, limit=per_rss_limit
                    )
                )
            except httpx.HTTPError:
                continue
    return records
