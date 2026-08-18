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
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import httpx

from autonews.pipeline.fetchers import make_client
from autonews.core.models import CandidateItem
from autonews.core.url_safety import (
    UnsafeUrlError,
    get_public_http_url,
    is_allowed_special_address,
)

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
MAX_IMAGE_CANDIDATES = 64
IMAGE_URL_CHAR_CAP = 4096

_IMAGE_NOISE_PARTS = (
    "avatar",
    "badge",
    "favicon",
    "icon",
    "logo",
    "pixel",
    "smiley",
    "spinner",
    "sprite",
    "tracking",
)


@dataclass(frozen=True, slots=True)
class _ImageCandidate:
    url: str
    alt: str
    source: str


@dataclass(frozen=True, slots=True)
class _FetchedHtml:
    text: str
    final_url: str


def _srcset_choice(value: str) -> str:
    """Choose the largest-looking srcset entry without downloading any image."""

    choices = [part.strip().split()[0] for part in value.split(",") if part.strip()]
    return choices[-1] if choices else ""


def _clean_image_alt(value: str | None) -> str:
    return re.sub(r"\s+", " ", html.unescape(value or "")).strip()[:500]


def _looks_like_content_image(src: str, attrs: dict[str, str]) -> bool:
    folded = src.casefold()
    if not src or folded.startswith(("data:", "blob:", "javascript:")):
        return False
    path = urlsplit(src).path.casefold()
    if path.endswith(".svg") or any(part in path for part in _IMAGE_NOISE_PARTS):
        return False

    def dimension(name: str) -> int | None:
        raw = attrs.get(name, "").strip().removesuffix("px")
        try:
            return int(raw)
        except ValueError:
            return None

    width = dimension("width")
    height = dimension("height")
    if width is not None and height is not None and (width < 160 or height < 100):
        return False
    return True


class _ImageMetadataParser(HTMLParser):
    """Bounded metadata/figure parser for one representative remote image."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.candidates: list[tuple[int, _ImageCandidate]] = []
        self.og_alt = ""
        self.twitter_alt = ""
        self.base_href = ""
        self._article_depth = 0
        self._main_depth = 0
        self._figure_depth = 0
        self._body_depth = 0
        self._tags = 0
        self.stopped = False

    def _add(
        self,
        priority: int,
        url: str,
        alt: str,
        source: str,
        attrs: dict[str, str],
    ) -> None:
        if len(self.candidates) >= MAX_IMAGE_CANDIDATES:
            return
        value = html.unescape(url).strip()
        if _looks_like_content_image(value, attrs):
            self.candidates.append(
                (priority, _ImageCandidate(value, _clean_image_alt(alt), source))
            )

    def _attach_alt(self, source: str, value: str) -> None:
        cleaned = _clean_image_alt(value)
        if not cleaned:
            return
        for index in range(len(self.candidates) - 1, -1, -1):
            priority, candidate = self.candidates[index]
            if candidate.source == source and not candidate.alt:
                self.candidates[index] = (
                    priority,
                    _ImageCandidate(candidate.url, cleaned, candidate.source),
                )
                return

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        if self.stopped:
            return
        self._tags += 1
        if self._tags > MAX_EXTRACT_TAGS:
            self.stopped = True
            return
        lowered = tag.casefold()
        attr_map = {key.casefold(): value or "" for key, value in attrs}
        if lowered == "body":
            self._body_depth += 1
        elif lowered == "article":
            self._article_depth += 1
        elif lowered == "main":
            self._main_depth += 1
        elif lowered == "figure":
            self._figure_depth += 1

        if lowered == "base" and not self.base_href:
            self.base_href = attr_map.get("href", "").strip()
            return

        if lowered == "meta":
            key = (attr_map.get("property") or attr_map.get("name") or "").casefold()
            content = attr_map.get("content", "")
            priorities = {
                "og:image:secure_url": (0, "og"),
                "og:image": (1, "og"),
                "twitter:image:src": (2, "twitter"),
                "twitter:image": (3, "twitter"),
            }
            if key in priorities:
                priority, source = priorities[key]
                self._add(priority, content, "", source, attr_map)
            elif key == "og:image:alt":
                self.og_alt = _clean_image_alt(content)
                self._attach_alt("og", content)
            elif key == "twitter:image:alt":
                self.twitter_alt = _clean_image_alt(content)
                self._attach_alt("twitter", content)
            return

        if lowered == "link" and "image_src" in attr_map.get("rel", "").casefold().split():
            self._add(4, attr_map.get("href", ""), "", "image_src", attr_map)
            return

        if lowered not in {"img", "source"}:
            return
        src = (
            attr_map.get("src")
            or attr_map.get("data-src")
            or attr_map.get("data-original")
            or _srcset_choice(attr_map.get("srcset", ""))
        )
        if self._figure_depth:
            priority, source = 5, "figure"
        elif self._article_depth or self._main_depth:
            priority, source = 6, "article_image"
        elif self._body_depth:
            priority, source = 7, "body_image"
        else:
            return
        self._add(priority, src, attr_map.get("alt", ""), source, attr_map)

    def handle_startendtag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.casefold()
        if lowered == "body" and self._body_depth:
            self._body_depth -= 1
        elif lowered == "article" and self._article_depth:
            self._article_depth -= 1
        elif lowered == "main" and self._main_depth:
            self._main_depth -= 1
        elif lowered == "figure" and self._figure_depth:
            self._figure_depth -= 1


def extract_representative_image(
    html_text: str,
    *,
    base_url: str,
    prefer_figure: bool = False,
) -> _ImageCandidate | None:
    """Extract and resolve one declared social image or meaningful article figure."""

    parser = _ImageMetadataParser()
    try:
        parser.feed(html_text[:MAX_EXTRACT_HTML_CHARS])
        parser.close()
    except (AssertionError, ValueError, RecursionError):
        return None
    candidates = parser.candidates
    if prefer_figure:
        figures = [entry for entry in candidates if entry[1].source == "figure"]
        if figures:
            candidates = figures
    if not candidates:
        return None
    _, candidate = min(candidates, key=lambda entry: entry[0])
    effective_base = (
        urljoin(base_url, parser.base_href) if parser.base_href else base_url
    )
    resolved = urljoin(effective_base, candidate.url)
    if len(resolved) > IMAGE_URL_CHAR_CAP:
        return None
    try:
        parsed = urlsplit(resolved)
        port = parsed.port
    except ValueError:
        return None
    del port
    if parsed.scheme.casefold() != "https" or not parsed.hostname:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    alt = candidate.alt
    if not alt and candidate.source == "og":
        alt = parser.og_alt
    elif not alt and candidate.source == "twitter":
        alt = parser.twitter_alt
    return _ImageCandidate(parsed._replace(fragment="").geturl(), alt, candidate.source)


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
        literal_host = ipaddress.ip_address(parsed.hostname.rstrip("."))
    except ValueError:
        literal_host = None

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
        if not ip.is_global and (
            literal_host is not None or not is_allowed_special_address(ip)
        ):
            raise ValueError(
                f"enrichment host {parsed.hostname!r} resolves to non-public address {ip}"
            )


async def _fetch_html(
    client: httpx.AsyncClient,
    url: str,
    *,
    byte_cap: int = FULLTEXT_BYTE_CAP,
) -> _FetchedHtml:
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
        text = response.content.decode(encoding, errors="replace")
    except LookupError:
        text = response.content.decode("utf-8", errors="replace")
    return _FetchedHtml(text=text, final_url=str(response.url))


async def _fetch_text(
    client: httpx.AsyncClient,
    url: str,
    *,
    byte_cap: int = FULLTEXT_BYTE_CAP,
) -> str:
    """Backward-compatible text-only wrapper used by security tests and callers."""

    return (await _fetch_html(client, url, byte_cap=byte_cap)).text


async def _apply_page_image(
    item: CandidateItem,
    page: _FetchedHtml,
    *,
    prefer_figure: bool = False,
) -> None:
    """Attach a public HTTPS representative image without making it a hard dependency."""

    if item.image_url or item.private_scope:
        return
    candidate = extract_representative_image(
        page.text,
        base_url=page.final_url,
        prefer_figure=prefer_figure,
    )
    if candidate is None:
        return
    try:
        # The browser will ultimately request direct-image URLs. Validate the
        # current target anyway so an article cannot trivially point an intranet
        # reader at localhost/RFC1918 hosts. Private feed items are rejected above.
        await _validate_public_http_url(candidate.url)
    except ValueError:
        return
    item.image_url = candidate.url
    item.image_alt = candidate.alt or None
    item.image_source = (
        "arxiv_figure"
        if prefer_figure and candidate.source == "figure"
        else candidate.source
    )


async def fetch_fulltext(
    client: httpx.AsyncClient,
    item: CandidateItem,
    *,
    byte_cap: int = FULLTEXT_BYTE_CAP,
) -> str:
    """取正文并尽力补代表图；arXiv 优先取 HTML 全文与论文 Figure。"""

    # Non-trusted personal feeds must never make arbitrary image targets reach
    # another user's browser, even if an older payload happened to carry them.
    if item.private_scope:
        item.image_url = None
        item.image_alt = None
        item.image_source = None

    arxiv_id = item.arxiv_id
    if arxiv_id:
        clean_id = arxiv_id.strip()
        for url in (ARXIV_HTML_URL.format(id=clean_id), ARXIV_ABS_URL.format(id=clean_id)):
            try:
                page = await _fetch_html(client, url, byte_cap=byte_cap)
                if url.startswith(ARXIV_HTML_URL.split("{id}", 1)[0]):
                    await _apply_page_image(item, page, prefer_figure=True)
                text = extract_main_text(page.text)
                if len(text) >= 300:
                    return text
            except (httpx.HTTPError, ValueError):
                continue
    target = item.url
    if not target:
        return ""
    try:
        page = await _fetch_html(client, target, byte_cap=byte_cap)
        await _apply_page_image(item, page)
        return extract_main_text(page.text)
    except (httpx.HTTPError, ValueError) as exc:
        logger.info(
            "enrich failed for item %s from %s: %s",
            item.id,
            item.source,
            type(exc).__name__,
        )
        return ""


async def fetch_image(
    client: httpx.AsyncClient,
    item: CandidateItem,
    *,
    byte_cap: int = FULLTEXT_BYTE_CAP,
) -> bool:
    """Best-effort image-only enrichment for deterministic/no-AI runs."""

    if item.private_scope:
        item.image_url = None
        item.image_alt = None
        item.image_source = None
        return False
    if item.image_url:
        return True

    if item.arxiv_id:
        try:
            page = await _fetch_html(
                client,
                ARXIV_HTML_URL.format(id=item.arxiv_id.strip()),
                byte_cap=byte_cap,
            )
            await _apply_page_image(item, page, prefer_figure=True)
        except (httpx.HTTPError, ValueError):
            pass
        if item.image_url:
            return True

    if not item.url:
        return False
    try:
        page = await _fetch_html(client, item.url, byte_cap=byte_cap)
        await _apply_page_image(item, page)
    except (httpx.HTTPError, ValueError):
        return False
    return bool(item.image_url)


async def enrich_images(
    items: list[CandidateItem],
    *,
    concurrency: int = ENRICH_CONCURRENCY,
    proxy: str | None = None,
    byte_cap: int = FULLTEXT_BYTE_CAP,
    timeout: float = 15.0,
) -> set[str]:
    """Fill missing representative images without requiring the AI pipeline."""

    if not items:
        return set()
    if concurrency < 1:
        raise ValueError("image enrichment concurrency must be positive")
    if timeout <= 0:
        raise ValueError("image enrichment timeout must be positive")
    if proxy:
        logger.info(
            "bypassing configured proxy for guarded image metadata fetches so DNS pinning remains effective"
        )
    sem = asyncio.Semaphore(concurrency)
    enriched: set[str] = set()
    async with make_client(timeout=timeout, proxy=None) as client:

        async def one(item: CandidateItem) -> None:
            async with sem:
                if await fetch_image(client, item, byte_cap=byte_cap):
                    enriched.add(item.id)

        outcomes = await asyncio.gather(
            *(one(item) for item in items), return_exceptions=True
        )
        for item, outcome in zip(items, outcomes, strict=True):
            if isinstance(outcome, BaseException):
                logger.info(
                    "image enrichment skipped for item %s from %s: %s",
                    item.id,
                    item.source,
                    type(outcome).__name__,
                )
    return enriched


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
