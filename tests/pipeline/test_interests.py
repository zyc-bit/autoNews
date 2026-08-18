from __future__ import annotations

from datetime import UTC, datetime

from autonews.pipeline.interests import (
    MAX_ALIASES_PER_ENTITY,
    MAX_QUERY_LENGTH,
    MAX_TERMS,
    InterestSpec,
    apply_subscription_boost,
    build_search_query,
    interest_query_hash,
    match_interest,
    normalize_interest_payload,
)
from autonews.core.models import CandidateItem, SourceRecord


def _record(title: str, summary: str = "", **kwargs) -> SourceRecord:
    return SourceRecord(
        id="r1",
        title=title,
        summary=summary,
        url="https://example.com/1",
        source="Example",
        published_at=datetime(2026, 7, 27, tzinfo=UTC),
        **kwargs,
    )


def test_natural_language_interest_is_normalized_and_matches_bilingually():
    spec = normalize_interest_payload(
        {
            "query": "  AI   Agent 产品动态但不要融资新闻  ",
            "search_query_en": "AI agent product updates",
            "positive_keywords": [" AI Agent ", "产品动态", "AI Agent"],
            "entities": [{"name": "OpenAI", "aliases": ["开放人工智能", " Open AI "]}],
            "content_types": ["产品动态"],
            "academic": "false",
            "language": "中文",
            "unexpected": {"ignored": True},
        }
    )

    assert spec.query == "AI Agent 产品动态"
    assert spec.external_query == "AI agent product updates"
    assert spec.include_terms == ["AI Agent", "产品动态"]
    assert spec.exclude_terms == ["融资新闻"]
    assert spec.entities == ["OpenAI"]
    assert spec.aliases == {"OpenAI": ["开放人工智能", "Open AI"]}
    assert spec.content_types == ["product"]
    assert spec.academic is False
    assert spec.language == "zh"
    assert "unexpected" not in spec.model_dump()

    item = {
        "title": "OpenAI 发布新一代 AI Agent 产品动态",
        "summary": "面向企业工作流。",
        "source_type": "rss",
        "content_type": "product",
        "language": "zh",
    }
    result = match_interest(spec, item)
    assert result.excluded is False
    assert result.score > 0.5
    assert result.matched_entities == ["OpenAI"]
    assert set(result.matched_terms) == {"AI Agent", "产品动态"}


def test_negative_term_is_a_hard_filter_even_for_explicit_subscription():
    spec = normalize_interest_payload(
        {
            "query": "AI Agent 产品动态",
            "include_terms": ["AI Agent"],
            "exclude_terms": ["融资", "funding round"],
        }
    )
    item = _record("AI Agent 公司完成新一轮融资", "本轮 funding round 达一亿美元")

    result = match_interest(spec, item, explicit_subscription=True)

    assert result.excluded is True
    assert result.score == 0.0
    assert set(result.excluded_by) == {"融资", "funding round"}


def test_neurips_2026_venue_payload_builds_query_and_matches_record_metadata():
    spec = normalize_interest_payload(
        {
            "query": "NeurIPS accepted papers",
            "venue": {"name": " NeurIPS ", "year": "2026"},
            "academic": "yes",
            "content_types": ["论文"],
            "language": "en-US",
        }
    )

    assert spec.venue == ["NeurIPS 2026"]
    assert spec.academic is True
    assert spec.content_types == ["paper"]
    query = build_search_query(spec)
    assert '"NeurIPS 2026"' in query
    assert '"NeurIPS accepted papers"' in query

    record = _record(
        "Efficient Test-time Agents",
        "An accepted paper on agent inference.",
        source_type="openalex",
        doi="10.1000/example",
        metadata={"venue": "39th NeurIPS 2026", "language": "en"},
    )
    result = match_interest(spec, record)
    assert result.score > 0
    assert result.matched_venues == ["NeurIPS 2026"]
    assert "paper" in result.matched_content_types

    # Plain dictionaries from external adapters may keep venue and year as
    # separate top-level fields rather than SourceRecord.metadata.
    row_result = match_interest(
        spec,
        {
            "title": "A new accepted paper",
            "venue": "NeurIPS",
            "year": 2026,
            "type": "paper",
            "academic": True,
            "language": "en",
        },
    )
    assert row_result.matched_venues == ["NeurIPS 2026"]


def test_top_level_year_is_in_query_and_rejects_wrong_year():
    spec = normalize_interest_payload(
        {
            "query": "NeurIPS accepted papers",
            "venue": ["NeurIPS"],
            "year": 2026,
            "academic": True,
        }
    )

    assert '"NeurIPS accepted papers 2026"' in build_search_query(spec)
    assert '"NeurIPS 2026"' in build_search_query(spec)
    assert match_interest(
        spec,
        {
            "title": "Agent learning paper",
            "venue": "NeurIPS",
            "year": 2025,
            "academic": True,
        },
    ).score == 0.0
    matched = match_interest(
        spec,
        {
            "title": "Agent learning paper",
            "venue": "NeurIPS",
            "year": 2026,
            "academic": True,
        },
    )
    assert matched.score > 0
    assert "年份匹配" in matched.reasons


def test_fallback_negative_clause_splits_chinese_conjunctions():
    spec = normalize_interest_payload("关注 AI Agent 产品，不要融资和招聘")

    assert spec.exclude_terms == ["融资", "招聘"]
    assert match_interest(spec, {"title": "AI Agent 公司融资"}).excluded is True
    assert match_interest(spec, {"title": "AI Agent 团队招聘"}).excluded is True


def test_query_hash_deduplicates_case_spacing_order_and_duplicate_terms():
    first = normalize_interest_payload(
        {
            "query": " AI   Agent ",
            "include_terms": ["Product News", "OpenAI"],
            "exclude_terms": ["Funding"],
            "entities": [{"name": "DeepSeek", "aliases": ["深度求索"]}],
            "topic_ids": ["AGENTS", "industry"],
        }
    )
    second = normalize_interest_payload(
        {
            "query": "ai agent",
            "include_terms": [" openai ", "product   news", "OPENAI"],
            "exclude_terms": ["funding"],
            "entities": [{"name": "deepseek", "aliases": ["深度求索"]}],
            "topic_ids": ["industry", "agents"],
        }
    )

    assert interest_query_hash(first) == interest_query_hash(second)
    assert first.query_hash == second.query_hash
    assert len(first.query_hash) == 32

    # Provider-oriented translation is an execution hint, not subscription identity.
    translated = first.model_copy(update={"external_query": "AI agent updates"})
    assert translated.query_hash == first.query_hash


def test_topic_only_interest_matches_candidate_item():
    spec = InterestSpec(topic_ids=["agent_systems"])
    item = CandidateItem(
        id="i1",
        title="A deliberately unrelated title",
        url="https://example.com/i1",
        source="example",
        published_at=datetime(2026, 7, 27, tzinfo=UTC),
        topic_ids=["agent_systems", "ai4s"],
    )

    result = match_interest(spec, item)

    assert result.score == 0.35
    assert result.matched_topic_ids == ["agent_systems"]
    assert result.reasons == ["命中主题"]


def test_payload_limits_and_unsafe_values_are_bounded():
    class Hostile:
        def __str__(self):  # pragma: no cover - must never be called
            raise AssertionError("arbitrary __str__ must not run")

    spec = normalize_interest_payload(
        {
            "query": "x" * (MAX_QUERY_LENGTH + 100),
            "include_terms": [f"term-{index}" for index in range(MAX_TERMS + 20)],
            "exclude_terms": [Hostile(), "safe"],
            "entities": [
                {"name": "entity", "aliases": [f"a-{index}" for index in range(99)]}
            ],
        }
    )

    assert len(spec.query) == MAX_QUERY_LENGTH
    assert len(spec.include_terms) == MAX_TERMS
    assert spec.exclude_terms == ["safe"]
    assert len(spec.aliases["entity"]) == MAX_ALIASES_PER_ENTITY


def test_explicit_subscription_boost_is_bounded_and_explainable():
    assert apply_subscription_boost(0.0) == 0.0
    assert apply_subscription_boost(0.5, explicit_subscription=False) == 0.5
    assert apply_subscription_boost(0.5, boost=0.4) == 0.7
    assert apply_subscription_boost(99.0) == 1.0

    result = match_interest(
        InterestSpec(topic_ids=["agents"]),
        {"topic_ids": ["agents"], "title": "Agent update"},
        explicit_subscription=True,
    )
    assert result.score > result.base_score
    assert "明确订阅加权" in result.reasons


def test_explicit_subscription_does_not_turn_an_unrelated_item_into_a_match():
    result = match_interest(
        InterestSpec(query="AI Agent 产品动态", include_terms=["AI Agent"]),
        {"title": "量子材料实验取得新进展", "summary": "与智能体产品无关。"},
        explicit_subscription=True,
    )

    assert result.base_score == 0.0
    assert result.score == 0.0
    assert "明确订阅加权" not in result.reasons
