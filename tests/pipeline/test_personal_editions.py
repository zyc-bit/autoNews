from __future__ import annotations

from datetime import UTC, datetime

from autonews.core.models import CandidateItem, ScoreBreakdown
from autonews.pipeline.personal_editions import (
    EditionCandidate,
    _merge_candidates,
    select_personal_edition,
)


def _item(
    item_id: str,
    *,
    total: float = 0.5,
    topic: str = "agi",
    explore: bool = False,
) -> CandidateItem:
    return CandidateItem(
        id=item_id,
        title=f"Item {item_id}",
        url=f"https://example.com/{item_id}",
        source="example",
        published_at=datetime(2026, 7, 27, tzinfo=UTC),
        topic_ids=[topic],
        score=ScoreBreakdown(total=total),
        explore=explore,
    )


def test_quota_balanced_complete_thirty():
    global_items = [_item(f"g{i:02d}", total=0.9 - i / 100) for i in range(30)]
    public = [*global_items, *[_item(f"p{i:02d}", total=0.7) for i in range(20)]]
    explicit = [
        EditionCandidate(
            _item(f"s{i:02d}", total=0.55),
            origin="source",
            explicit_score=0.8,
            reasons=["订阅源"],
            subscription_key=f"source:{i % 2}",
        )
        for i in range(12)
    ]

    selected = select_personal_edition(
        global_items=global_items,
        public_candidates=public,
        explicit_candidates=explicit,
        topic_weights={},
        feedback_count=0,
        explicit_evidence_count=12,
        seed="u1:2026-07-27",
    )

    assert len(selected) == 30
    # Core remains an inclusion guarantee, while explicit personal evidence
    # is allowed to drive the headline prefix.
    assert [row.item.id for row in selected if row.origin == "core"] == [
        f"g{i:02d}" for i in range(8)
    ]
    assert all(row.origin == "source" for row in selected[:4])
    assert sum(row.origin == "source" for row in selected) >= 9
    assert len({row.item.id for row in selected}) == 30


def test_explicit_topic_is_effective_with_zero_feedback():
    global_items = [
        _item("global-high", total=0.8, topic="agi"),
        _item("wanted", total=0.72, topic="quantum"),
    ]
    selected = select_personal_edition(
        global_items=global_items,
        public_candidates=global_items,
        explicit_candidates=[],
        topic_weights={"quantum": 1.0, "agi": -1.0},
        feedback_count=0,
        explicit_evidence_count=1,
        limit=1,
        core_slots=0,
        explicit_slots=0,
        explore_slots=0,
    )
    assert [row.item.id for row in selected] == ["wanted"]


def test_topic_profile_personalizes_headline_while_preserving_core_membership():
    global_items = [
        *[
            _item(f"agi-{index}", total=0.95 - index / 100, topic="agi")
            for index in range(4)
        ],
        *[
            _item(
                f"quantum-{index}",
                total=0.71 - index / 100,
                topic="quantum",
            )
            for index in range(4)
        ],
    ]
    common = {
        "global_items": global_items,
        "public_candidates": global_items,
        "explicit_candidates": [],
        "feedback_count": 20,
        "explicit_evidence_count": 0,
        "limit": 8,
        "core_slots": 8,
        "explicit_slots": 0,
        "explore_slots": 0,
    }

    agi_reader = select_personal_edition(
        **common,
        topic_weights={"agi": 1.0, "quantum": -1.0},
    )
    quantum_reader = select_personal_edition(
        **common,
        topic_weights={"agi": -1.0, "quantum": 1.0},
    )

    assert [row.item.topic_ids for row in agi_reader[:4]] == [["agi"]] * 4
    assert [row.item.topic_ids for row in quantum_reader[:4]] == [["quantum"]] * 4
    assert {row.item.id for row in agi_reader} == {item.id for item in global_items}
    assert {row.item.id for row in quantum_reader} == {item.id for item in global_items}
    assert all(row.origin == "core" for row in [*agi_reader, *quantum_reader])


def test_explicit_duplicate_keeps_single_item_and_source_label():
    shared = _item("same", total=0.8)
    selected = select_personal_edition(
        global_items=[shared],
        public_candidates=[shared],
        explicit_candidates=[
            EditionCandidate(shared, origin="source", explicit_score=1.0, reasons=["My feed"])
        ],
        topic_weights={},
        feedback_count=0,
        explicit_evidence_count=1,
        limit=10,
        core_slots=8,
        explicit_slots=9,
        explore_slots=3,
    )
    assert len(selected) == 1
    assert selected[0].origin == "source"
    assert selected[0].reasons == ["My feed"]


def test_semantic_duplicate_across_public_and_provider_uses_one_slot():
    public = _item("public-id", total=0.7)
    public.title = "Efficient Test-Time Agents"
    public.url = "https://arxiv.org/abs/2607.12345"
    explicit = _item("provider-id", total=0.9)
    explicit.title = "Efficient Test Time Agents"
    explicit.url = "https://doi.org/10.1000/agents"
    explicit.doi = "10.1000/agents"

    selected = select_personal_edition(
        global_items=[public],
        public_candidates=[public],
        explicit_candidates=[
            EditionCandidate(
                explicit,
                origin="interest",
                explicit_score=1.0,
                reasons=["saved search"],
            )
        ],
        topic_weights={},
        feedback_count=0,
        explicit_evidence_count=1,
        limit=10,
    )

    assert len(selected) == 1
    assert selected[0].item.id == "public-id"
    assert selected[0].origin == "interest"


def test_identity_bridge_merges_all_personal_candidate_components():
    doi_global = _item("global-doi", total=0.6)
    doi_global.title = "Editorial DOI representation"
    doi_global.doi = "10.1000/transitive"

    arxiv_public = _item("public-arxiv", total=0.7)
    arxiv_public.title = "Independent arXiv representation"
    arxiv_public.arxiv_id = "2607.12345"

    identity_bridge = _item("explicit-bridge", total=0.95)
    identity_bridge.title = "Provider canonical representation"
    identity_bridge.doi = "https://doi.org/10.1000/transitive"
    identity_bridge.arxiv_id = "arXiv:2607.12345v2"

    explicit = EditionCandidate(
        identity_bridge,
        origin="interest",
        explicit_score=0.9,
        reasons=["  saved search  "],
        subscription_key="query:bridge",
    )
    merged = _merge_candidates([doi_global], [arxiv_public], [explicit])

    assert len(merged) == 1
    candidate = next(iter(merged.values()))
    # A global copy remains the displayed canonical representation, while all
    # metadata that drives personal ranking and labelling survives the merge.
    assert candidate.item.id == "global-doi"
    assert candidate.global_rank == 0
    assert candidate.origins == {"profile", "interest"}
    assert candidate.explicit_score == 0.9
    assert candidate.reasons == {"saved search"}
    assert candidate.subscription_keys == {"query:bridge"}

    selected = select_personal_edition(
        global_items=[doi_global],
        public_candidates=[arxiv_public],
        explicit_candidates=[explicit],
        topic_weights={},
        feedback_count=0,
        explicit_evidence_count=1,
        limit=10,
    )
    assert len(selected) == 1
    assert selected[0].item.id == "global-doi"
    assert selected[0].origin == "interest"
    assert selected[0].reasons == ["saved search"]


def test_identity_bridge_without_global_keeps_highest_quality_copy():
    doi_public = _item("public-doi", total=0.6)
    doi_public.title = "DOI index representation"
    doi_public.doi = "10.1000/high-quality"

    arxiv_public = _item("public-arxiv", total=0.7)
    arxiv_public.title = "arXiv index representation"
    arxiv_public.arxiv_id = "2607.54321"

    high_quality_bridge = _item("provider-bridge", total=0.98)
    high_quality_bridge.title = "Canonical provider representation"
    high_quality_bridge.doi = "10.1000/high-quality"
    high_quality_bridge.arxiv_id = "2607.54321v3"

    merged = _merge_candidates(
        [],
        [doi_public, arxiv_public],
        [EditionCandidate(high_quality_bridge, origin="source")],
    )

    assert len(merged) == 1
    assert next(iter(merged.values())).item.id == "provider-bridge"


def test_exploration_is_deterministic_for_user_and_day():
    pool = [_item(f"x{i}", total=0.4, explore=True) for i in range(10)]
    kwargs = dict(
        global_items=[],
        public_candidates=pool,
        explicit_candidates=[],
        topic_weights={},
        feedback_count=0,
        explicit_evidence_count=0,
        limit=3,
        core_slots=0,
        explicit_slots=0,
        explore_slots=3,
        seed="u1:2026-07-27",
    )
    first = select_personal_edition(**kwargs)
    second = select_personal_edition(**kwargs)
    assert [row.item.id for row in first] == [row.item.id for row in second]
    assert len(first) == 3


def test_reserved_exploration_never_displaces_a_profile_headline():
    profile_match = _item("profile-match", total=0.4, topic="agi")
    high_score_explore = _item(
        "explore-high",
        total=1.0,
        topic="agi",
        explore=True,
    )

    selected = select_personal_edition(
        global_items=[],
        public_candidates=[profile_match, high_score_explore],
        explicit_candidates=[],
        topic_weights={"agi": 1.0},
        feedback_count=10,
        explicit_evidence_count=0,
        limit=2,
        core_slots=0,
        explicit_slots=0,
        explore_slots=1,
        headline_slots=1,
        seed="u1:2026-07-27",
    )

    assert [row.item.id for row in selected] == ["profile-match", "explore-high"]
    assert [row.origin for row in selected] == ["profile", "explore"]


def test_explicit_slots_round_robin_subscription_sources():
    explicit = [
        *[
            EditionCandidate(
                _item(f"busy-{index}", total=0.9 - index / 100),
                origin="source",
                explicit_score=1.0,
                subscription_key="source:busy",
            )
            for index in range(8)
        ],
        EditionCandidate(
            _item("quiet-one", total=0.3),
            origin="source",
            explicit_score=0.5,
            subscription_key="source:quiet",
        ),
    ]
    selected = select_personal_edition(
        global_items=[],
        public_candidates=[],
        explicit_candidates=explicit,
        topic_weights={},
        feedback_count=0,
        explicit_evidence_count=2,
        limit=4,
        core_slots=0,
        explicit_slots=4,
        explore_slots=0,
    )
    assert "quiet-one" in {row.item.id for row in selected}


def test_true_cold_start_matches_public_edition_exactly():
    global_items = [_item(f"g{i:02d}", total=0.9 - i / 100) for i in range(35)]
    wider_pool = [*global_items, *[_item(f"extra{i}", total=1.0) for i in range(10)]]
    selected = select_personal_edition(
        global_items=global_items,
        public_candidates=wider_pool,
        explicit_candidates=[],
        topic_weights={},
        feedback_count=0,
        explicit_evidence_count=0,
        limit=30,
    )
    assert [row.item.id for row in selected] == [f"g{i:02d}" for i in range(30)]


def test_subscription_with_no_current_hits_keeps_public_baseline():
    global_items = [
        _item("editor-first", total=0.2),
        _item("editor-second", total=0.9),
    ]
    selected = select_personal_edition(
        global_items=global_items,
        public_candidates=list(reversed(global_items)),
        explicit_candidates=[],
        topic_weights={},
        feedback_count=0,
        explicit_evidence_count=4,
        limit=2,
        core_slots=0,
        explicit_slots=1,
        explore_slots=0,
    )

    assert [row.item.id for row in selected] == ["editor-first", "editor-second"]
