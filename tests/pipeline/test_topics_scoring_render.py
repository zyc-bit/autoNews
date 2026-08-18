from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

from autonews.core.models import CandidateItem, ScoreBreakdown, SourceRecord, utc_now
from autonews.pipeline.render import render_report
from autonews.pipeline.scoring import (
    item_keys_from_candidate,
    item_keys_from_record,
    is_arxiv_source,
    normalize_title,
    score_and_dedupe,
    score_explicit_record,
    select_source_diverse_items,
)
from autonews.pipeline.topics import TopicConfig, build_topic_query, load_topics


def test_production_topic_catalog_matches_web():
    repository_root = Path(__file__).resolve().parents[2]
    topics_path = repository_root / "config" / "topics.yaml"
    topics = load_topics(topics_path)
    topic_ids = [topic.id for topic in topics.topics]

    assert topic_ids == [
        "ai4s",
        "agi",
        "scientific_discovery",
        "earth_system_model",
        "ai_hpc_convergence",
        "frontier_labs",
        "quantum_computing",
        "world_model",
    ]

    web_source = (repository_root / "web" / "lib" / "brief" / "topics.ts").read_text(encoding="utf-8")
    web_topic_ids = re.findall(r'\{ id: "([^"]+)"', web_source)
    assert web_topic_ids == topic_ids
    web_topic_labels = dict(
        re.findall(r'\{ id: "([^"]+)", label: "([^"]+)" \}', web_source)
    )
    assert web_topic_labels == {
        topic.id: topic.display_name for topic in topics.topics
    }


def test_production_esm_query_and_scoring():
    repository_root = Path(__file__).resolve().parents[2]
    topics = load_topics(repository_root / "config" / "topics.yaml")
    esm = topics.by_id()["earth_system_model"]
    query = build_topic_query(esm)

    assert '"Earth system model"' in query
    assert '"Earth system models"' in query
    assert "CMIP7" in query
    assert "CMIP6" in query
    assert "CESM" in query
    assert "E3SM" in query
    assert "地球系统" not in query

    english = SourceRecord(
        id="esm-en",
        title="New Earth system model joins CMIP climate projections",
        summary=(
            "The coupled climate model links atmosphere-ocean processes with a carbon cycle model."
        ),
        url="https://example.org/esm-en",
        source="Example",
        source_type="arxiv",
        published_at=utc_now(),
    )
    chinese = SourceRecord(
        id="esm-zh",
        title="新一代地球系统模式发布",
        summary="该模型实现大气海洋耦合，用于气候模拟和气候预估。",
        url="https://example.org/esm-zh",
        source="Example",
        source_type="rss",
        published_at=utc_now(),
    )

    selected = score_and_dedupe(
        [english, chinese],
        topics.topics,
        set(),
        limit=10,
    )

    assert len(selected) == 2
    assert all("earth_system_model" in item.topic_ids for item in selected)
    assert all("ai4s" not in item.topic_ids for item in selected)


def test_production_ai_hpc_query_and_scoring():
    repository_root = Path(__file__).resolve().parents[2]
    topics = load_topics(repository_root / "config" / "topics.yaml")
    ai_hpc = topics.by_id()["ai_hpc_convergence"]

    assert build_topic_query(ai_hpc) == (
        '"AI-HPC convergence" OR "AI and HPC convergence" OR '
        '"convergence of AI and HPC" OR "convergence of HPC and AI" OR '
        '"AI for high-performance computing" OR '
        '"machine learning for high-performance computing" OR '
        '"AI for HPC" OR "AI-HPC workflows"'
    )

    records = [
        SourceRecord(
            id="ai-hpc-en",
            title="AI-HPC workflows couple foundation models with exascale simulations",
            summary=(
                "The AI-HPC convergence system adds intelligent HPC operations and model steering."
            ),
            url="https://example.org/ai-hpc-en",
            source="Example",
            source_type="arxiv",
            published_at=utc_now(),
        ),
        SourceRecord(
            id="ai-hpc-zh",
            title="AI与HPC融合：面向超算工作流的智能调度",
            summary="该 AI-HPC工作流将机器学习与高性能计算运维结合。",
            url="https://example.org/ai-hpc-zh",
            source="Example",
            source_type="rss",
            published_at=utc_now(),
        ),
        SourceRecord(
            id="generic-ai-hardware",
            title="New wafer-scale AI accelerator doubles LLM inference throughput",
            summary="Communication-efficient distributed training for language models.",
            url="https://example.org/generic-ai-hardware",
            source="Example",
            source_type="rss",
            published_at=utc_now(),
        ),
        SourceRecord(
            id="pure-hpc",
            title="Exascale turbulence simulation scales to one million CPU cores",
            summary="A traditional numerical solver reaches a new performance milestone.",
            url="https://example.org/pure-hpc",
            source="Example",
            source_type="arxiv",
            published_at=utc_now(),
        ),
    ]

    selected = score_and_dedupe(records, topics.topics, set(), limit=10)
    selected_by_url = {item.url: item for item in selected}

    assert "ai_hpc_convergence" in selected_by_url["https://example.org/ai-hpc-en"].topic_ids
    assert "ai_hpc_convergence" in selected_by_url["https://example.org/ai-hpc-zh"].topic_ids
    assert "https://example.org/generic-ai-hardware" not in selected_by_url
    assert "https://example.org/pure-hpc" not in selected_by_url


def test_production_world_model_query_and_scoring():
    repository_root = Path(__file__).resolve().parents[2]
    topics = load_topics(repository_root / "config" / "topics.yaml")
    world_model = topics.by_id()["world_model"]
    query = build_topic_query(world_model)

    assert query == (
        '"world model" OR "world models" OR "video world model" OR '
        '"generative world model" OR "learned world model" OR '
        '"latent world model" OR "action-conditioned world model" OR '
        '"world simulator"'
    )
    assert "世界模型" not in query
    assert "JEPA" not in query

    records = [
        SourceRecord(
            id="wm-en",
            title="A video world model learns environment dynamics",
            summary=(
                "The generative world model predicts latent world model rollouts "
                "for simulated interaction."
            ),
            url="https://example.org/wm-en",
            source="Example",
            source_type="arxiv",
            published_at=utc_now(),
        ),
        SourceRecord(
            id="wm-zh",
            title="视频世界模型用于环境动态预测",
            summary="该生成式世界模型在潜空间世界模型中进行模拟交互。",
            url="https://example.org/wm-zh",
            source="Example",
            source_type="rss",
            published_at=utc_now(),
        ),
        SourceRecord(
            id="esm-cmip",
            title="New Earth system model joins CMIP climate projections",
            summary=(
                "The coupled climate model links atmosphere-ocean processes with a carbon cycle model."
            ),
            url="https://example.org/esm-cmip",
            source="Example",
            source_type="arxiv",
            published_at=utc_now(),
        ),
        SourceRecord(
            id="generic-agi",
            title="Autonomous agent improves tool use and reasoning",
            summary="An agentic reasoning model demonstrates scalable oversight.",
            url="https://example.org/generic-agi",
            source="Example",
            source_type="arxiv",
            published_at=utc_now(),
        ),
        SourceRecord(
            id="wm-agent",
            title="Autonomous agent uses a video world model",
            summary="The agentic system uses a learned world model for simulated interaction.",
            url="https://example.org/wm-agent",
            source="Example",
            source_type="arxiv",
            published_at=utc_now(),
        ),
    ]

    selected = score_and_dedupe(records, topics.topics, set(), limit=10)
    selected_by_url = {item.url: item for item in selected}

    assert "world_model" in selected_by_url["https://example.org/wm-en"].topic_ids
    assert "world_model" in selected_by_url["https://example.org/wm-zh"].topic_ids
    assert "world_model" not in selected_by_url["https://example.org/esm-cmip"].topic_ids
    assert "world_model" not in selected_by_url["https://example.org/generic-agi"].topic_ids
    assert "world_model" in selected_by_url["https://example.org/wm-agent"].topic_ids


def test_ai_hpc_and_esm_can_form_a_cross_topic_signal():
    repository_root = Path(__file__).resolve().parents[2]
    topics = load_topics(repository_root / "config" / "topics.yaml")
    record = SourceRecord(
        id="ai-hpc-esm",
        title="AI-HPC workflow accelerates an Earth system model",
        summary="The Earth system simulation uses AI-HPC convergence for CMIP6 experiments.",
        url="https://example.org/ai-hpc-esm",
        source="Example",
        source_type="arxiv",
        published_at=utc_now(),
    )

    item = score_and_dedupe([record], topics.topics, set(), limit=10)[0]

    assert {"ai_hpc_convergence", "earth_system_model"}.issubset(item.topic_ids)


def test_generic_compute_terms_do_not_match_ai_hpc_topic():
    repository_root = Path(__file__).resolve().parents[2]
    topics = load_topics(repository_root / "config" / "topics.yaml")
    record = SourceRecord(
        id="retired-topic",
        title="Wafer-scale neuromorphic accelerators improve cluster throughput",
        summary="The hardware speeds up distributed training and inference optimization.",
        url="https://example.org/hardware",
        source="Example",
        source_type="rss",
        published_at=utc_now(),
    )

    assert score_and_dedupe([record], topics.topics, set(), limit=10) == []


def test_topic_query_generation(project_root):
    topics = load_topics(project_root / "config" / "topics.yaml")
    query = build_topic_query(topics.topics[0])

    assert '"AI for science"' in query
    assert "protein" in query
    assert "course" not in query


def test_dedupe_and_seen_key_lowers_novelty(project_root):
    topics = load_topics(project_root / "config" / "topics.yaml")
    now = utc_now()
    first = SourceRecord(
        id="1",
        title="AI for science improves protein design",
        summary="A scientific discovery system for protein design.",
        url="https://arxiv.org/abs/2606.1",
        source="arXiv",
        source_type="arxiv",
        published_at=now,
        arxiv_id="2606.1",
    )
    duplicate = SourceRecord(
        id="2",
        title="AI for Science improves protein design",
        summary="A scientific discovery system for protein design.",
        url="https://arxiv.org/abs/2606.1",
        source="arXiv",
        source_type="arxiv",
        published_at=now,
        arxiv_id="2606.1",
        image_url="https://images.example/protein-design.jpg",
        image_alt="Protein design model diagram",
        image_source="rss",
    )
    unseen_items = score_and_dedupe([first, duplicate], topics.topics, set(), limit=10)
    assert len(unseen_items) == 1
    assert unseen_items[0].image_url == "https://images.example/protein-design.jpg"
    assert unseen_items[0].image_alt == "Protein design model diagram"
    assert unseen_items[0].image_source == "rss"

    seen_keys = set(item_keys_from_candidate(unseen_items[0]))
    seen_items = score_and_dedupe([first], topics.topics, seen_keys, limit=10)
    assert seen_items[0].score.novelty < unseen_items[0].score.novelty
    assert "Previously seen" in " ".join(seen_items[0].risk_flags)


def test_render_markdown_contains_evidence(project_root):
    topics = load_topics(project_root / "config" / "topics.yaml")
    item = score_and_dedupe(
        [
            SourceRecord(
                id="1",
                title="AI for science improves protein design",
                summary="A scientific discovery system for protein design.",
                url="https://arxiv.org/abs/2606.1",
                source="arXiv",
                source_type="arxiv",
                published_at=datetime(2026, 6, 25, tzinfo=UTC),
                arxiv_id="2606.1",
            )
        ],
        topics.topics,
        set(),
        limit=10,
    )[0]
    markdown = render_report(
        generated_at=datetime(2026, 6, 25, tzinfo=UTC),
        since="24h",
        items=[item],
        topic_names={topic.id: topic.name for topic in topics.topics},
        dry_run=True,
        metadata={"records_collected": 1},
    )

    assert "# 每日前沿速递 - 2026-06-25" in markdown
    assert "https://arxiv.org/abs/2606.1" in markdown
    assert "records_collected: 1" in markdown


def test_render_normalizes_deep_dive_headings_without_touching_code_fences():
    original_body = (
        "## 核心发现\n\n正文。\n\n"
        "### 方法细节\n\n更多正文。\n\n"
        "```python\n# 代码注释不是标题\n```"
    )
    item = CandidateItem(
        id="nested-headings",
        title="Nested headings",
        title_zh="嵌套标题",
        summary="Summary",
        url="https://example.org/nested-headings",
        source="Example",
        published_at=datetime(2026, 7, 10, tzinfo=UTC),
        body_zh=original_body,
    )

    markdown = render_report(
        generated_at=datetime(2026, 7, 10, tzinfo=UTC),
        since="24h",
        items=[item],
        topic_names={},
        dry_run=False,
    )

    assert (
        "## **1. [嵌套标题](https://example.org/nested-headings)**" in markdown
    )
    assert "**深度解读**\n\n### 核心发现" in markdown
    assert "\n#### 方法细节\n" in markdown
    assert "```python\n# 代码注释不是标题\n```" in markdown
    assert "\n## 核心发现\n" not in markdown
    assert item.body_zh == original_body


def test_render_keeps_a_single_h1_when_deep_dive_returns_h1():
    item = CandidateItem(
        id="unexpected-h1",
        title="Unexpected H1",
        url="https://example.org/unexpected-h1",
        source="Example",
        published_at=datetime(2026, 7, 10, tzinfo=UTC),
        body_zh="# 不应成为日报顶层\n\n正文。",
    )

    markdown = render_report(
        generated_at=datetime(2026, 7, 10, tzinfo=UTC),
        since="24h",
        items=[item],
        topic_names={},
        dry_run=False,
    )

    h1_lines = [line for line in markdown.splitlines() if re.match(r"^# [^#]", line)]
    assert h1_lines == ["# 每日前沿速递 - 2026-07-10"]
    assert "\n### 不应成为日报顶层\n" in markdown


def test_unicode_titles_and_ascii_keyword_boundaries():
    assert normalize_title("量子计算：新进展！") == "量子计算 新进展"
    topic = TopicConfig(id="agi", name="AGI", keywords=["AGI"], min_score=0.1)
    record = SourceRecord(
        id="imaging",
        title="New imaging method for biology",
        summary="A microscopy result.",
        url="https://example.org/imaging",
        source="Example",
        published_at=utc_now(),
    )

    assert score_and_dedupe([record], [topic], set(), limit=10) == []


def test_identity_keys_canonicalize_doi_arxiv_but_preserve_exact_urls():
    now = utc_now()
    left = SourceRecord(
        id="left",
        title="相同论文",
        url="https://example.org/paper/?utm_source=rss&b=2&a=1#section",
        source="A",
        published_at=now,
        doi="https://doi.org/10.1000/ABC",
        arxiv_id="2607.12345v2",
    )
    right = SourceRecord(
        id="right",
        title="相同论文",
        url="https://example.org/paper?a=1&b=2",
        source="B",
        published_at=now,
        doi="doi:10.1000/abc",
        arxiv_id="2607.12345",
    )

    left_keys = item_keys_from_record(left)
    right_keys = item_keys_from_record(right)
    assert left_keys[0:2] == right_keys[0:2]
    assert next(key for key in left_keys if key.startswith("url:")) != next(
        key for key in right_keys if key.startswith("url:")
    )


def test_private_article_identity_preserves_slash_query_order_and_credentials():
    now = utc_now()
    variants = [
        "https://tenant.example/article",
        "https://tenant.example/article/",
        "https://tenant.example/article?a=1&b=2",
        "https://tenant.example/article?b=2&a=1",
        "https://alice:secret@tenant.example/article",
    ]
    ids = {
        score_explicit_record(
            SourceRecord(
                id=str(index),
                title="Shared generic headline",
                url=url,
                source="Personal source",
                published_at=now,
            ),
            [],
            set(),
        ).id
        for index, url in enumerate(variants)
    }

    assert len(ids) == len(variants)


def _ranked_item(index: int, source_type: str) -> CandidateItem:
    return CandidateItem(
        id=f"item-{index}",
        title=f"Item {index}",
        url=f"https://example.org/{index}",
        source=source_type,
        source_type=source_type,
        published_at=utc_now(),
        score=ScoreBreakdown(total=1 - index / 100),
    )


def test_arxiv_soft_cap_keeps_top_papers_and_promotes_other_sources():
    ranked = [
        _ranked_item(0, "arxiv"),
        _ranked_item(1, "arxiv"),
        _ranked_item(2, "arxiv"),
        _ranked_item(3, "arxiv"),
        _ranked_item(4, "rss"),
        _ranked_item(5, "html_news"),
        _ranked_item(6, "rss"),
    ]

    selected = select_source_diverse_items(ranked, limit=5, max_arxiv_ratio=0.4)

    assert [item.id for item in selected] == ["item-0", "item-1", "item-4", "item-5", "item-6"]


def test_arxiv_soft_cap_backfills_in_rank_order_when_alternatives_are_short():
    ranked = [
        _ranked_item(0, "arxiv"),
        _ranked_item(1, "arxiv"),
        _ranked_item(2, "arxiv"),
        _ranked_item(3, "arxiv"),
        _ranked_item(4, "rss"),
    ]

    selected = select_source_diverse_items(ranked, limit=5, max_arxiv_ratio=0.4)

    assert [item.id for item in selected] == [item.id for item in ranked]


def test_arxiv_ratio_only_counts_direct_arxiv_sources():
    hf_item = _ranked_item(0, "hf_papers")
    hf_item.url = "https://arxiv.org/abs/2607.12345"

    assert not is_arxiv_source(hf_item)
    assert is_arxiv_source(_ranked_item(1, "arxiv"))


def test_score_and_dedupe_applies_arxiv_cap_before_truncating(project_root):
    topics = load_topics(project_root / "config" / "topics.yaml")
    preprint_titles = [
        "Alpha theory",
        "Beta model",
        "Gamma system",
        "Delta experiment",
        "Epsilon method",
    ]
    records = [
        SourceRecord(
            id=f"arxiv-{index}",
            title=preprint_titles[index],
            summary="AI for science improves protein design.",
            url=f"https://arxiv.org/abs/2607.{index}",
            source="arXiv",
            source_type="arxiv",
            arxiv_id=f"2607.{index}",
        )
        for index in range(5)
    ] + [
        SourceRecord(
            id=f"news-{index}",
            title=["Industry launch", "Policy update", "Laboratory result"][index],
            summary="AI for science improves protein design.",
            url=f"https://news.example/{index}",
            source="News",
            source_type="rss",
        )
        for index in range(3)
    ]

    selected = score_and_dedupe(
        records,
        topics.topics,
        set(),
        limit=5,
        max_arxiv_ratio=0.4,
    )

    assert len(selected) == 5
    assert sum(is_arxiv_source(item) for item in selected) == 2
