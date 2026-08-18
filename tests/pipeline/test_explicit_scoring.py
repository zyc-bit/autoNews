from __future__ import annotations

from datetime import UTC, datetime

from autonews.pipeline import scoring
from autonews.core.models import CandidateItem, ScoreBreakdown, SourceRecord
from autonews.pipeline.scoring import (
    dedupe_candidates,
    dedupe_source_records,
    score_explicit_record,
    score_explicit_records,
)
from autonews.pipeline.topics import TopicConfig


def _record(item_id: str, title: str) -> SourceRecord:
    return SourceRecord(
        id=item_id,
        title=title,
        summary="A user explicitly subscribed to this source.",
        url=f"https://example.com/{item_id}",
        source="Personal source",
        source_type="rss",
        published_at=datetime(2026, 7, 27, tzinfo=UTC),
    )


def _candidate(item_id: str, title: str, *, url_suffix: str | None = None) -> CandidateItem:
    return CandidateItem(
        id=item_id,
        title=title,
        summary="candidate",
        url=f"https://example.com/{url_suffix or item_id}",
        source="Personal source",
        source_type="rss",
        published_at=datetime(2026, 7, 27, tzinfo=UTC),
        score=ScoreBreakdown(
            relevance=0.5,
            novelty=0.5,
            credibility=0.5,
            impact=0.5,
            total=0.5,
        ),
    )


def test_explicit_record_outside_shared_taxonomy_is_retained():
    item = score_explicit_record(
        _record("robotics", "A niche robotics community update"),
        [TopicConfig(id="agi", name="AGI", keywords=["reasoning model"])],
        set(),
    )
    assert item.topic_ids == []
    assert item.score.total > 0
    assert "explicit subscription" in item.reasons


def test_explicit_records_still_deduplicate():
    first = _record("one", "Same update")
    second = _record("two", "Same update")
    second.url = first.url
    items = score_explicit_records([first, second], [], set())
    assert len(items) == 1


def test_candidate_dedupe_merges_transitive_identity_components():
    doi_only = _candidate("doi", "DOI provider entry").model_copy(
        update={"doi": "10.1000/bridge", "topic_ids": ["ai"]}
    )
    arxiv_only = _candidate("arxiv", "arXiv provider entry").model_copy(
        update={"arxiv_id": "2607.54321", "topic_ids": ["science"]}
    )
    bridge = _candidate("bridge", "Canonical provider entry").model_copy(
        update={
            "doi": "10.1000/bridge",
            "arxiv_id": "2607.54321",
            "reasons": ["bridge"],
        }
    )

    merged = dedupe_candidates([doi_only, arxiv_only, bridge])

    assert len(merged) == 1
    assert merged[0].topic_ids == ["ai", "science"]
    assert merged[0].reasons == ["bridge"]


def test_candidate_dedupe_bounds_fuzzy_title_comparisons(monkeypatch):
    calls = 0

    class CountingMatcher:
        def __init__(self, *_args, **_kwargs):
            pass

        def ratio(self) -> float:
            nonlocal calls
            calls += 1
            return 0.0

    monkeypatch.setattr(scoring, "SequenceMatcher", CountingMatcher)
    candidates = [
        _candidate(
            str(index),
            f"adversarial shared prefix {index:04d} " + "x" * 80,
        )
        for index in range(200)
    ]

    merged = dedupe_candidates(candidates)

    assert len(merged) == len(candidates)
    # fuzzy_title_pairs keeps only a small rolling block per prefix/suffix;
    # this remains linear rather than the old all-pairs comparison.
    assert calls <= len(candidates) * 32


def test_academic_provider_variants_merge_doi_arxiv_and_venue():
    first = _record("arxiv", "Efficient Test-Time Agents").model_copy(
        update={
            "url": "https://arxiv.org/abs/2607.12345",
            "arxiv_id": "2607.12345",
        }
    )
    second = _record("doi", "Efficient Test Time Agents").model_copy(
        update={
            "url": "https://doi.org/10.1000/agents",
            "doi": "10.1000/agents",
            "metadata": {"venue": "NeurIPS", "year": 2026},
        }
    )

    merged = dedupe_source_records([first, second])

    assert len(merged) == 1
    assert merged[0].doi == "10.1000/agents"
    assert merged[0].arxiv_id == "2607.12345"
    assert merged[0].metadata["venue"] == "NeurIPS"


def test_academic_identity_bridge_merges_connected_components():
    doi_only = _record("doi-only", "Provider A entry").model_copy(
        update={
            "doi": "10.1000/bridge",
            "metadata": {"venue": "ICML"},
        }
    )
    arxiv_only = _record("arxiv-only", "Provider B preprint").model_copy(
        update={
            "arxiv_id": "2607.54321",
            "metadata": {"year": 2026},
        }
    )
    bridge = _record("bridge", "Provider C canonical paper").model_copy(
        update={
            "doi": "https://doi.org/10.1000/BRIDGE",
            "arxiv_id": "arXiv:2607.54321v2",
            "summary": "The most complete abstract supplied by provider C.",
            "authors": ["Ada Lovelace"],
        }
    )

    merged = dedupe_source_records([doi_only, arxiv_only, bridge])

    assert len(merged) == 1
    assert merged[0].doi == "10.1000/bridge"
    assert merged[0].arxiv_id == "2607.54321"
    assert merged[0].summary == bridge.summary
    assert merged[0].authors == ["Ada Lovelace"]
    assert merged[0].metadata == {"venue": "ICML", "year": 2026}
