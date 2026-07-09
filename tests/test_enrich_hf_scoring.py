from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from autonews.enrich import extract_main_text
from autonews.fetchers import fetch_hf_daily_papers
from autonews.models import SourceRecord
from autonews.scoring import score_and_dedupe
from autonews.sources import RssSource
from autonews.topics import TopicConfig


def test_extract_main_text_prefers_article_and_drops_noise():
    html = """
    <html><head><title>t</title><style>.x{}</style></head>
    <body>
      <nav>首页 登录 注册</nav>
      <script>var a = 1;</script>
      <article>
        <h1>标题：新的神经算子方法</h1>
        <p>这是正文第一段，介绍了方法的核心思想与动机，内容足够长以便保留。</p>
        <p>第二段给出了实验设置与主要结果，说明相较基线有明显提升。</p>
      </article>
      <footer>版权所有 2026</footer>
    </body></html>
    """
    text = extract_main_text(html)
    assert "正文第一段" in text
    assert "实验设置" in text
    assert "var a" not in text
    assert "版权所有" not in text or "首页 登录 注册" not in text


@pytest.mark.asyncio
async def test_fetch_hf_daily_papers_parses_json():
    payload = [
        {
            "paper": {
                "id": "2607.01234",
                "title": "A Foundation Model for Materials",
                "summary": "We present a foundation model for materials discovery.",
                "authors": [{"name": "A. One"}, {"name": "B. Two"}],
                "publishedAt": "2026-07-07T00:00:00.000Z",
                "upvotes": 42,
            }
        },
        {"paper": {"id": None, "title": "no url", "summary": "x"}},  # 跳过：无 id/url
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        source = RssSource(
            name="HF Daily Papers",
            url="https://huggingface.co/api/daily_papers",
            source_type="hf_papers",
        )
        records = await fetch_hf_daily_papers(
            client, source, since=datetime(2026, 7, 1, tzinfo=UTC), limit=10
        )

    assert len(records) == 1
    record = records[0]
    assert record.arxiv_id == "2607.01234"
    assert record.url == "https://arxiv.org/abs/2607.01234"
    assert record.source_type == "hf_papers"
    assert record.metadata["upvotes"] == 42


def test_soft_prescreen_keeps_borderline_items():
    # 高阈值主题：单关键词命中的低相关记录在严格路径被淘汰，soft 路径保留交给 triage。
    topic = TopicConfig(
        id="agi",
        name="AGI",
        keywords=["AGI", "autonomous agent", "reasoning model"],
        source_weights={"rss": 0.9},
        min_score=0.9,
    )
    record = SourceRecord(
        id="b1",
        title="A blog mentions AGI in passing",
        summary="An opinion post that references AGI once.",
        url="https://example.org/agi-mention",
        source="Example",
        source_type="rss",
        published_at=datetime.now(UTC),
    )
    strict = score_and_dedupe([record], [topic], set(), limit=10, soft=False)
    soft = score_and_dedupe([record], [topic], set(), limit=10, soft=True)
    assert len(strict) == 0
    assert len(soft) == 1


def test_source_weight_metadata_overrides_type_weight():
    topic = TopicConfig(
        id="frontier_labs",
        name="Frontier Labs",
        keywords=["model release", "AI compute"],
        source_weights={"html_news": 0.6},
        min_score=0.1,
    )
    record = SourceRecord(
        id="official-1",
        title="AI compute model release lands on domestic accelerators",
        summary="The model release is supported by a domestic AI compute stack.",
        url="https://example.org/news/official-1",
        source="Official",
        source_type="html_news",
        published_at=datetime.now(UTC),
        metadata={"source_weight": 1.2},
    )

    item = score_and_dedupe([record], [topic], set(), limit=10)[0]

    assert item.score.credibility == 1.0
