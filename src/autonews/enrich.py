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
from urllib.parse import urljoin, urlsplit

import httpx

from autonews.fetchers import http_proxy_from_env, make_client
from autonews.models import CandidateItem

logger = logging.getLogger(__name__)

ARXIV_HTML_URL = "https://arxiv.org/html/{id}"
ARXIV_ABS_URL = "https://arxiv.org/abs/{id}"

# 单篇正文抽取上限（字符），够智能体理解要点又不过量。
FULLTEXT_CHAR_CAP = 8000
FULLTEXT_BYTE_CAP = 1_000_000
MAX_REDIRECTS = 5
ENRICH_CONCURRENCY = 6
HTML_CONTENT_TYPES = {"text/html", "application/xhtml+xml"}
REDIRECT_STATUS_CODES = {301, 302, 303, 307, 308}

_DROP_BLOCKS = re.compile(
    r"<(script|style|noscript|svg|head|nav|header|footer|form|aside)[^>]*>.*?</\1>",
    flags=re.I | re.S,
)
_COMMENTS = re.compile(r"<!--.*?-->", flags=re.S)
_BLOCK_BOUNDARY = re.compile(
    r"</?(p|div|section|article|main|br|li|ul|ol|h[1-6]|tr|blockquote|figcaption)[^>]*>",
    flags=re.I,
)
_TAG = re.compile(r"<[^>]+>")
_WS_RUNS = re.compile(r"[ \t\f\v]+")
_BLANKS = re.compile(r"\n\s*\n\s*\n+")


def _region(html_text: str) -> str:
    """优先取 <article>/<main> 主体，否则退回 <body>，再否则全文。"""

    for tag in ("article", "main"):
        match = re.search(rf"<{tag}[^>]*>(.*?)</{tag}>", html_text, flags=re.I | re.S)
        if match and len(match.group(1)) > 400:
            return match.group(1)
    body = re.search(r"<body[^>]*>(.*?)</body>", html_text, flags=re.I | re.S)
    return body.group(1) if body else html_text


def extract_main_text(html_text: str, *, char_cap: int = FULLTEXT_CHAR_CAP) -> str:
    """把一段 HTML 粗提取为纯文本正文。"""

    if not html_text:
        return ""
    region = _region(html_text)
    region = _COMMENTS.sub(" ", region)
    region = _DROP_BLOCKS.sub(" ", region)
    region = _BLOCK_BOUNDARY.sub("\n", region)
    text = _TAG.sub(" ", region)
    text = html.unescape(text)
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
    return {record[4][0].split("%", 1)[0] for record in records}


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

    addresses = await _resolve_host_addresses(parsed.hostname, port)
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

    current_url = url
    for redirect_count in range(MAX_REDIRECTS + 1):
        await _validate_public_http_url(current_url)
        async with client.stream("GET", current_url, follow_redirects=False) as response:
            if response.status_code in REDIRECT_STATUS_CODES:
                location = response.headers.get("location")
                if not location:
                    raise ValueError("enrichment redirect response is missing Location")
                if redirect_count >= MAX_REDIRECTS:
                    raise ValueError(f"enrichment request exceeded {MAX_REDIRECTS} redirects")
                current_url = urljoin(str(response.url), location)
                continue

            response.raise_for_status()
            content_type = response.headers.get("content-type", "")
            media_type = content_type.split(";", 1)[0].strip().lower()
            if media_type not in HTML_CONTENT_TYPES:
                raise ValueError(
                    f"enrichment response is not HTML (Content-Type: {content_type or 'missing'})"
                )

            chunks: list[bytes] = []
            remaining = byte_cap
            async for chunk in response.aiter_bytes(chunk_size=min(65_536, byte_cap)):
                if remaining <= 0:
                    break
                accepted = chunk[:remaining]
                chunks.append(accepted)
                remaining -= len(accepted)
            encoding = response.charset_encoding or "utf-8"
            content = b"".join(chunks)
            try:
                return content.decode(encoding, errors="replace")
            except LookupError:
                return content.decode("utf-8", errors="replace")

    raise ValueError(f"enrichment request exceeded {MAX_REDIRECTS} redirects")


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
        logger.info("enrich failed for item %s from %s: %s", item.id, item.source, exc)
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
    proxy = proxy if proxy is not None else http_proxy_from_env()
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
