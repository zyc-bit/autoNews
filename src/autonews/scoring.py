"""Candidate matching, deduplication, and scoring."""

from __future__ import annotations

import re
from collections import defaultdict
from difflib import SequenceMatcher

from autonews.models import CandidateItem, ScoreBreakdown, SourceRecord, stable_hash
from autonews.topics import TopicConfig


def normalize_title(title: str) -> str:
    lowered = title.lower()
    lowered = re.sub(r"[^a-z0-9]+", " ", lowered)
    return re.sub(r"\s+", " ", lowered).strip()


def item_keys_from_record(record: SourceRecord) -> list[str]:
    keys = []
    if record.doi:
        keys.append(f"doi:{record.doi.lower()}")
    if record.arxiv_id:
        keys.append(f"arxiv:{record.arxiv_id.lower()}")
    if record.url:
        keys.append(f"url:{record.url.lower().rstrip('/')}")
    normalized = normalize_title(record.title)
    if normalized:
        keys.append(f"title:{normalized}")
    return keys


def item_keys_from_candidate(candidate: CandidateItem) -> list[str]:
    proxy = SourceRecord(
        id=candidate.id,
        title=candidate.title,
        summary=candidate.summary,
        url=candidate.url,
        source=candidate.source,
        source_type=candidate.source_type,
        published_at=candidate.published_at,
        authors=candidate.authors,
        doi=candidate.doi,
        arxiv_id=candidate.arxiv_id,
    )
    return item_keys_from_record(proxy)


def _keyword_hits(text: str, keywords: list[str]) -> int:
    lowered = text.lower()
    return sum(1 for keyword in keywords if keyword.lower() in lowered)


def _topic_match(record: SourceRecord, topic: TopicConfig) -> tuple[float, list[str]]:
    text = f"{record.title} {record.summary}".lower()
    keywords = topic.match_keywords
    positive_hits = _keyword_hits(text, keywords)
    negative_hits = _keyword_hits(text, topic.negative_keywords)
    if positive_hits == 0:
        return 0.0, []
    relevance = min(1.0, (positive_hits / max(3, len(keywords) / 3)) - negative_hits * 0.15)
    reasons = [f"{topic.id}: {positive_hits} keyword match(es)"]
    if negative_hits:
        reasons.append(f"{topic.id}: {negative_hits} noise keyword(s)")
    return max(0.0, relevance), reasons


def _source_weight(record: SourceRecord, topic: TopicConfig) -> float:
    override = record.metadata.get("source_weight")
    if isinstance(override, (int, float)) and override > 0:
        return float(override)
    return topic.source_weights.get(record.source_type, topic.source_weights.get(record.source, 0.9))


def score_record(
    record: SourceRecord,
    topics: list[TopicConfig],
    seen_keys: set[str],
    *,
    soft: bool = False,
) -> CandidateItem | None:
    matched_topics: list[str] = []
    reasons: list[str] = []
    relevances: list[float] = []
    source_weights: list[float] = []
    min_thresholds: list[float] = []

    for topic in topics:
        relevance, topic_reasons = _topic_match(record, topic)
        if relevance <= 0:
            continue
        matched_topics.append(topic.id)
        reasons.extend(topic_reasons)
        relevances.append(relevance)
        source_weights.append(_source_weight(record, topic))
        min_thresholds.append(topic.min_score)

    if not matched_topics:
        return None

    keys = set(item_keys_from_record(record))
    seen = bool(keys.intersection(seen_keys))
    relevance = max(relevances)
    novelty = 0.25 if seen else 1.0
    credibility = min(1.0, max(source_weights) / 1.2)
    citation_bonus = min(0.15, float(record.metadata.get("citation_count") or record.metadata.get("cited_by_count") or 0) / 1000)
    impact = min(1.0, 0.35 + relevance * 0.45 + citation_bonus)
    total = round(relevance * 0.38 + novelty * 0.22 + credibility * 0.20 + impact * 0.20, 4)

    # soft=True 时保留关键词命中的边缘条目，交给 triage 智能体做语义判断；
    # soft=False（如 --no-ai 路径）按主题 min_score 硬性过滤。
    if not soft and total < min(min_thresholds):
        return None

    risk_flags = []
    if seen:
        risk_flags.append("Previously seen; likely update or duplicate.")
    if record.source_type == "rss":
        risk_flags.append("RSS item may need primary-source verification.")
    if not record.doi and not record.arxiv_id:
        risk_flags.append("No DOI/arXiv id detected.")

    return CandidateItem(
        id=stable_hash("|".join(sorted(keys)) or record.id),
        title=record.title,
        summary=record.summary,
        url=record.url,
        source=record.source,
        source_type=record.source_type,
        published_at=record.published_at,
        authors=record.authors,
        doi=record.doi,
        arxiv_id=record.arxiv_id,
        topic_ids=matched_topics,
        evidence_urls=[record.url],
        score=ScoreBreakdown(
            relevance=round(relevance, 4),
            novelty=round(novelty, 4),
            credibility=round(credibility, 4),
            impact=round(impact, 4),
            total=total,
        ),
        reasons=reasons,
        risk_flags=risk_flags,
    )


def _same_title(left: CandidateItem, right: CandidateItem) -> bool:
    left_title = normalize_title(left.title)
    right_title = normalize_title(right.title)
    if not left_title or not right_title:
        return False
    return SequenceMatcher(None, left_title, right_title).ratio() >= 0.92


def dedupe_candidates(candidates: list[CandidateItem]) -> list[CandidateItem]:
    by_key: dict[str, CandidateItem] = {}
    key_to_group: dict[str, str] = {}

    for candidate in sorted(candidates, key=lambda item: item.score.total, reverse=True):
        keys = item_keys_from_candidate(candidate)
        group_key = next((key_to_group[key] for key in keys if key in key_to_group), None)
        if group_key is None:
            for existing_key, existing in by_key.items():
                if _same_title(existing, candidate):
                    group_key = existing_key
                    break
        if group_key is None:
            group_key = keys[0] if keys else candidate.id
            by_key[group_key] = candidate
        else:
            existing = by_key[group_key]
            existing.topic_ids = sorted(set(existing.topic_ids).union(candidate.topic_ids))
            existing.evidence_urls = sorted(set(existing.evidence_urls).union(candidate.evidence_urls))
            existing.reasons = sorted(set(existing.reasons).union(candidate.reasons))
            existing.risk_flags = sorted(set(existing.risk_flags).union(candidate.risk_flags))
            if candidate.score.total > existing.score.total:
                by_key[group_key] = candidate
        for key in keys:
            key_to_group[key] = group_key

    return sorted(by_key.values(), key=lambda item: item.score.total, reverse=True)


def score_and_dedupe(
    records: list[SourceRecord],
    topics: list[TopicConfig],
    seen_keys: set[str],
    *,
    limit: int,
    soft: bool = False,
) -> list[CandidateItem]:
    scored = [
        candidate
        for record in records
        if (candidate := score_record(record, topics, seen_keys, soft=soft)) is not None
    ]
    return dedupe_candidates(scored)[:limit]


def group_by_topic(items: list[CandidateItem]) -> dict[str, list[CandidateItem]]:
    grouped: dict[str, list[CandidateItem]] = defaultdict(list)
    for item in items:
        for topic_id in item.topic_ids:
            grouped[topic_id].append(item)
    return dict(grouped)
