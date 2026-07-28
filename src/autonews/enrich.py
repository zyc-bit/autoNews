"""全文获取与正文抽取（零依赖）。

给候选条目补一份「原文正文」，供 analyst/writer 智能体做 grounding，
避免只靠一两句 RSS summary 就写深度解读。所有步骤都是尽力而为：
失败只意味着这条少一点上下文，不影响主流程。
"""

from __future__ import annotations

import asyncio
import html
import ipaddress
import logging
import re
import socket
from html.parser import HTMLParser
from urllib.parse import urlsplit

import httpx

from autonews.fetchers import make_client
from autonews.models import CandidateItem
from autonews.url_safety import UnsafeUrlError, get_public_http_url

logger = logging.getLogger(__name__)

ARXIV_HTML_URL = "https://arxiv.org/html/{id}"
ARXIV_ABS_URL = "https://arxiv.org/abs/{id}"

# 单篇正文抽取上限（字符），够智能体理解要点又不过量。
FULLTEXT_CHAR_CAP = 8000
FULLTEXT_BYTE_CAP = 1_000_000
MAX_REDIRECTS = 5
ENRICH_CONCURRENCY = 6
HTML_CONTENT_TYPES = {"text/html", "application/xhtml+xml"}
ENRICH_DNS_TIMEOUT = 5.0
MAX_ENRICH_ADDRESSES = 8

_WS_RUNS = re.compile(r"[ \t\f\v]+")
_BLANKS = re.compile(r"\n\s*\n\s*\n+")
MAX_EXTRACT_HTML_CHARS = 2_000_000
MAX_EXTRACT_TAGS = 50_000
# Malformed pages can nest thousands of ``article``/``main`` elements.  Keeping
# every active region would append the same text to every parent and can turn a
# bounded response into quadratic memory.  A shallow set of regions is enough
# for the conservative article-preference heuristic below.
MAX_ACTIVE_REGIONS = 8


class _MainTextParser(HTMLParser):
    """Bounded linear text extractor; malformed HTML cannot trigger regex blowups."""

    _DROP_TAGS = {
        "aside",
        "footer",
        "form",
        "head",
        "header",
        "nav",
        "noscript",
        "script",
        "style",
        "svg",
    }
    _BOUNDARIES = {
        "article",
        "blockquote",
        "br",
        "div",
        "figcaption",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "li",
        "main",
        "ol",
        "p",
        "section",
        "tr",
        "ul",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.all_parts: list[str] = []
        self.body_parts: list[str] = []
        # Only the longest completed region of each kind is retained.  The
        # previous implementation kept every region and joined all of them at
        # the end; nested markup could therefore materialize the same document
        # text thousands of times.
        self.article_regions: list[str] = []
        self.main_regions: list[str] = []
        self._active_regions: list[tuple[str, list[str]]] = []
        # Region tags beyond MAX_ACTIVE_REGIONS are tracked separately so
        # their closing tags cannot accidentally close the last retained
        # region and truncate the useful text.
        self._skipped_regions: list[str] = []
        self._drop_stack: list[str] = []
        self._body_depth = 0
        self._tags = 0
        self.stopped = False

    def _append(self, value: str) -> None:
        if self.stopped or self._drop_stack or not value:
            return
        self.all_parts.append(value)
        if self._body_depth:
            self.body_parts.append(value)
        for _, parts in self._active_regions:
            parts.append(value)

    def _remember_region(self, kind: str, parts: list[str]) -> None:
        value = "".join(parts)
        bucket = self.article_regions if kind == "article" else self.main_regions
        if not bucket or len(value) > len(bucket[0]):
            bucket[:] = [value]

    def _finish_regions_from(self, index: int) -> None:
        """Finalize active regions at/after ``index`` before removing them."""

        for kind, parts in self._active_regions[index:]:
            self._remember_region(kind, parts)
        del self._active_regions[index:]

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        del attrs
        if self.stopped:
            return
        self._tags += 1
        if self._tags > MAX_EXTRACT_TAGS:
            self.stopped = True
            return
        lowered = tag.casefold()
        if lowered in self._DROP_TAGS:
            self._drop_stack.append(lowered)
            return
        if self._drop_stack:
            return
        if lowered == "body":
            self._body_depth += 1
        if lowered in {"article", "main"}:
            if len(self._active_regions) < MAX_ACTIVE_REGIONS:
                parts: list[str] = []
                self._active_regions.append((lowered, parts))
            else:
                self._skipped_regions.append(lowered)
        if lowered in self._BOUNDARIES:
            self._append("\n")

    def handle_startendtag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.casefold()
        if self._drop_stack:
            for index in range(len(self._drop_stack) - 1, -1, -1):
                if self._drop_stack[index] == lowered:
                    del self._drop_stack[index:]
                    break
            return
        if lowered in self._BOUNDARIES:
            self._append("\n")
        if lowered in {"article", "main"}:
            for index in range(len(self._skipped_regions) - 1, -1, -1):
                if self._skipped_regions[index] == lowered:
                    del self._skipped_regions[index:]
                    return
            for index in range(len(self._active_regions) - 1, -1, -1):
                if self._active_regions[index][0] == lowered:
                    self._finish_regions_from(index)
                    break
        if lowered == "body" and self._body_depth:
            self._body_depth -= 1

    def handle_data(self, data: str) -> None:
        self._append(data)

    def region(self) -> str:
        # Malformed HTML may leave regions open when the parser reaches EOF or
        # its tag budget.  Finalize them once, still retaining only the longest
        # region of each kind.
        if self._active_regions:
            self._finish_regions_from(0)
        self._skipped_regions.clear()
        for regions in (self.article_regions, self.main_regions):
            substantial = [value for value in regions if len(value.strip()) > 400]
            if substantial:
                return max(substantial, key=len)
        if self.body_parts:
            return "".join(self.body_parts)
        return "".join(self.all_parts)


def extract_main_text(html_text: str, *, char_cap: int = FULLTEXT_CHAR_CAP) -> str:
    """把一段 HTML 粗提取为纯文本正文。"""

    if not html_text:
        return ""
    parser = _MainTextParser()
    try:
        parser.feed(html_text[:MAX_EXTRACT_HTML_CHARS])
        parser.close()
    except (ValueError, RecursionError):
        return ""
    text = html.unescape(parser.region())
    text = _WS_RUNS.sub(" ", text)
    lines = [line.strip() for line in text.split("\n")]
    # 丢掉过短的噪声行（导航/按钮/版权），保留成段的正文。
    kept = [line for line in lines if len(line) >= 24 or (line and any("一" <= c <= "鿿" for c in line) and len(line) >= 8)]
    joined = "\n".join(kept) if kept else "\n".join(line for line in lines if line)
    joined = _BLANKS.sub("\n\n", joined).strip()
    return joined[:char_cap]


async def _resolve_host_addresses(hostname: str, port: int) -> set[str]:
    try:
        return {str(ipaddress.ip_address(hostname))}
    except ValueError:
        pass

    loop = asyncio.get_running_loop()
    try:
        records = await loop.getaddrinfo(
            hostname,
            port,
            family=socket.AF_UNSPEC,
            type=socket.SOCK_STREAM,
        )
    except socket.gaierror as exc:
        raise ValueError(f"cannot resolve enrichment host {hostname!r}: {exc}") from exc
    addresses: set[str] = set()
    for record in records:
        addresses.add(record[4][0].split("%", 1)[0])
        if len(addresses) > MAX_ENRICH_ADDRESSES:
            raise ValueError("enrichment host returned too many addresses")
    return addresses


async def _validate_public_http_url(url: str) -> None:
    """Reject non-web and non-public enrichment targets before each request."""

    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("enrichment URL must be an absolute HTTP(S) URL")
    if parsed.username or parsed.password:
        raise ValueError("enrichment URL must not contain embedded credentials")
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as exc:
        raise ValueError(f"enrichment URL has an invalid port: {exc}") from exc

    try:
        async with asyncio.timeout(ENRICH_DNS_TIMEOUT):
            addresses = await _resolve_host_addresses(parsed.hostname, port)
    except TimeoutError as exc:
        raise ValueError("enrichment host resolution exceeded its deadline") from exc
    if len(addresses) > MAX_ENRICH_ADDRESSES:
        raise ValueError("enrichment host returned too many addresses")
    if not addresses:
        raise ValueError(f"enrichment host {parsed.hostname!r} resolved to no addresses")
    for address in addresses:
        try:
            ip = ipaddress.ip_address(address)
        except ValueError as exc:
            raise ValueError(
                f"enrichment host {parsed.hostname!r} resolved to invalid address {address!r}"
            ) from exc
        if not ip.is_global:
            raise ValueError(
                f"enrichment host {parsed.hostname!r} resolves to non-public address {ip}"
            )


async def _fetch_text(
    client: httpx.AsyncClient,
    url: str,
    *,
    byte_cap: int = FULLTEXT_BYTE_CAP,
) -> str:
    """Fetch bounded HTML while validating the initial URL and every redirect."""

    if byte_cap < 1:
        raise ValueError("enrichment byte cap must be positive")

    # Keep the legacy validator for a clear enrichment-specific error, then use
    # the shared transport guard which revalidates every redirect and pins the
    # checked IP to the actual TCP connection (closing DNS-rebinding TOCTOU).
    await _validate_public_http_url(url)
    try:
        response = await get_public_http_url(
            client,
            url,
            max_redirects=MAX_REDIRECTS,
            max_response_bytes=byte_cap,
            truncate_response=True,
        )
    except UnsafeUrlError as exc:
        raise ValueError(
            f"enrichment URL resolves to non-public address or is unsafe: {exc}"
        ) from exc

    response.raise_for_status()
    content_type = response.headers.get("content-type", "")
    media_type = content_type.split(";", 1)[0].strip().lower()
    if media_type not in HTML_CONTENT_TYPES:
        raise ValueError(
            f"enrichment response is not HTML (Content-Type: {content_type or 'missing'})"
        )

    encoding = response.charset_encoding or "utf-8"
    try:
        return response.content.decode(encoding, errors="replace")
    except LookupError:
        return response.content.decode("utf-8", errors="replace")


async def fetch_fulltext(
    client: httpx.AsyncClient,
    item: CandidateItem,
    *,
    byte_cap: int = FULLTEXT_BYTE_CAP,
) -> str:
    """取一条候选的原文正文；arXiv 优先取 HTML 全文，网页做启发式抽取。"""

    arxiv_id = item.arxiv_id
    if arxiv_id:
        clean_id = arxiv_id.strip()
        for url in (ARXIV_HTML_URL.format(id=clean_id), ARXIV_ABS_URL.format(id=clean_id)):
            try:
                text = extract_main_text(await _fetch_text(client, url, byte_cap=byte_cap))
                if len(text) >= 300:
                    return text
            except (httpx.HTTPError, ValueError):
                continue
    target = item.url
    if not target:
        return ""
    try:
        return extract_main_text(await _fetch_text(client, target, byte_cap=byte_cap))
    except (httpx.HTTPError, ValueError) as exc:
        logger.info(
            "enrich failed for item %s from %s: %s",
            item.id,
            item.source,
            type(exc).__name__,
        )
        return ""


async def enrich_items(
    items: list[CandidateItem],
    *,
    concurrency: int = ENRICH_CONCURRENCY,
    proxy: str | None = None,
    char_cap: int = FULLTEXT_CHAR_CAP,
    byte_cap: int = FULLTEXT_BYTE_CAP,
    timeout: float = 60.0,
) -> dict[str, str]:
    """并行为多条候选抓取正文，返回 {item_id: fulltext}（失败项不出现在结果里）。"""

    if not items:
        return {}
    if concurrency < 1:
        raise ValueError("enrichment concurrency must be positive")
    if timeout <= 0:
        raise ValueError("enrichment timeout must be positive")
    if proxy:
        logger.info(
            "bypassing configured proxy for guarded fulltext fetches so DNS pinning remains effective"
        )
    # Fulltext targets can originate in user feeds or search results. Always
    # use direct egress so get_public_http_url can bind the checked IP to TCP.
    proxy = None
    sem = asyncio.Semaphore(concurrency)
    results: dict[str, str] = {}

    async with make_client(timeout=timeout, proxy=proxy) as client:

        async def one(item: CandidateItem) -> None:
            async with sem:
                text = await fetch_fulltext(client, item, byte_cap=byte_cap)
            if text:
                results[item.id] = text[:char_cap]

        outcomes = await asyncio.gather(*(one(item) for item in items), return_exceptions=True)
        for item, outcome in zip(items, outcomes, strict=True):
            if isinstance(outcome, BaseException):
                logger.warning(
                    "unexpected enrichment failure for item %s from %s: %s",
                    item.id,
                    item.source,
                    outcome,
                )
    return results
