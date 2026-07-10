from __future__ import annotations

from datetime import UTC, datetime

from autonews.models import CandidateItem, ScoreBreakdown, SourceRecord, utc_now
from autonews.render import render_report
from autonews.scoring import (
    item_keys_from_candidate,
    item_keys_from_record,
    is_arxiv_source,
    normalize_title,
    score_and_dedupe,
    select_source_diverse_items,
)
from autonews.topics import TopicConfig, build_topic_query, load_topics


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
    )
    unseen_items = score_and_dedupe([first, duplicate], topics.topics, set(), limit=10)
    assert len(unseen_items) == 1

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


def test_identity_keys_canonicalize_doi_arxiv_and_tracking_urls():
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

    assert item_keys_from_record(left) == item_keys_from_record(right)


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
