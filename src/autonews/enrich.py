"""全文获取与正文抽取（零依赖）。

给候选条目补一份「原文正文」，供 analyst/writer 智能体做 grounding，
避免只靠一两句 RSS summary 就写深度解读。所有步骤都是尽力而为：
失败只意味着这条少一点上下文，不影响主流程。
"""

from __future__ import annotations

import asyncio
import html
import logging
import re

import httpx

from autonews.fetchers import make_client
from autonews.models import CandidateItem

logger = logging.getLogger(__name__)

ARXIV_HTML_URL = "https://arxiv.org/html/{id}"
ARXIV_ABS_URL = "https://arxiv.org/abs/{id}"

# 单篇正文抽取上限（字符），够智能体理解要点又不过量。
FULLTEXT_CHAR_CAP = 8000
ENRICH_CONCURRENCY = 6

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


async def _fetch_text(client: httpx.AsyncClient, url: str) -> str:
    response = await client.get(url)
    response.raise_for_status()
    return response.text


async def fetch_fulltext(client: httpx.AsyncClient, item: CandidateItem) -> str:
    """取一条候选的原文正文；arXiv 优先取 HTML 全文，网页做启发式抽取。"""

    arxiv_id = item.arxiv_id
    if arxiv_id:
        clean_id = arxiv_id.strip()
        for url in (ARXIV_HTML_URL.format(id=clean_id), ARXIV_ABS_URL.format(id=clean_id)):
            try:
                text = extract_main_text(await _fetch_text(client, url))
                if len(text) >= 300:
                    return text
            except (httpx.HTTPError, ValueError):
                continue
    target = item.url
    if not target:
        return ""
    try:
        return extract_main_text(await _fetch_text(client, target))
    except (httpx.HTTPError, ValueError) as exc:
        logger.info("enrich failed for %s: %s", target, exc)
        return ""


async def enrich_items(
    items: list[CandidateItem],
    *,
    concurrency: int = ENRICH_CONCURRENCY,
    proxy: str | None = None,
    char_cap: int = FULLTEXT_CHAR_CAP,
) -> dict[str, str]:
    """并行为多条候选抓取正文，返回 {item_id: fulltext}（失败项不出现在结果里）。"""

    if not items:
        return {}
    sem = asyncio.Semaphore(concurrency)
    results: dict[str, str] = {}

    async with make_client(timeout=25.0, proxy=proxy) as client:

        async def one(item: CandidateItem) -> None:
            async with sem:
                text = await fetch_fulltext(client, item)
            if text:
                results[item.id] = text[:char_cap]

        await asyncio.gather(*(one(item) for item in items), return_exceptions=True)
    return results
