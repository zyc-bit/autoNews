from __future__ import annotations

from datetime import UTC, datetime

from autonews.models import SourceRecord, utc_now
from autonews.render import render_report
from autonews.scoring import item_keys_from_candidate, score_and_dedupe
from autonews.topics import build_topic_query, load_topics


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
        used_claude=False,
        dry_run=True,
        metadata={"records_collected": 1},
    )

    assert "# AutoNews Frontier Brief - 2026-06-25" in markdown
    assert "https://arxiv.org/abs/2606.1" in markdown
    assert "records_collected: 1" in markdown
