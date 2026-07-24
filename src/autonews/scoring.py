"""Candidate matching, deduplication, and scoring."""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from collections.abc import Mapping
from difflib import SequenceMatcher
from math import ceil
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from autonews.models import CandidateItem, ScoreBreakdown, SourceRecord, stable_hash
from autonews.topics import TopicConfig


def normalize_title(title: str) -> str:
    normalized = unicodedata.normalize("NFKC", title).casefold()
    normalized = re.sub(r"[^\w]+", " ", normalized, flags=re.UNICODE)
    return re.sub(r"\s+", " ", normalized.replace("_", " ")).strip()


def _normalize_doi(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).strip().casefold()
    normalized = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", normalized)
    return normalized.rstrip(" ./")


def _normalize_arxiv_id(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).strip().casefold()
    normalized = re.sub(r"^(?:https?://arxiv\.org/(?:abs|pdf)/|arxiv:\s*)", "", normalized)
    normalized = normalized.removesuffix(".pdf")
    return re.sub(r"v\d+$", "", normalized)


def _normalize_url(value: str) -> str:
    parsed = urlsplit(value.strip())
    if not parsed.scheme or not parsed.hostname:
        return value.strip().rstrip("/")
    host = parsed.hostname.casefold()
    try:
        port = parsed.port
    except ValueError:
        return value.strip().rstrip("/")
    if port and not (
        (parsed.scheme.casefold() == "http" and port == 80)
        or (parsed.scheme.casefold() == "https" and port == 443)
    ):
        host = f"{host}:{port}"
    query = urlencode(
        sorted(
            (key, item)
            for key, item in parse_qsl(parsed.query, keep_blank_values=True)
            if not key.casefold().startswith("utm_")
            and key.casefold() not in {"fbclid", "gclid"}
        )
    )
    path = parsed.path.rstrip("/") or "/"
    return urlunsplit((parsed.scheme.casefold(), host, path, query, ""))


def item_keys_from_record(record: SourceRecord) -> list[str]:
    keys = []
    if record.doi:
        keys.append(f"doi:{_normalize_doi(record.doi)}")
    if record.arxiv_id:
        keys.append(f"arxiv:{_normalize_arxiv_id(record.arxiv_id)}")
    if record.url:
        keys.append(f"url:{_normalize_url(record.url)}")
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
    normalized = unicodedata.normalize("NFKC", text).casefold()

    def matches(keyword: str) -> bool:
        needle = unicodedata.normalize("NFKC", keyword).strip().casefold()
        if not needle:
            return False
        if re.fullmatch(r"[a-z0-9][a-z0-9\s.+/#-]*", needle):
            escaped = re.escape(needle).replace(r"\ ", r"\s+")
            return bool(re.search(rf"(?<![a-z0-9]){escaped}(?![a-z0-9])", normalized))
        return needle in normalized

    return sum(1 for keyword in keywords if matches(keyword))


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
    source_adjustments: Mapping[str, float] | None = None,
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
    # 信源 credibility 调整：由调用方传入（保留给开发者程序化使用的扩展点），
    # 无数据时恒为 0，行为与此前完全一致。
    adjustment = (source_adjustments or {}).get(f"source:{record.source}", 0.0)
    credibility = min(1.0, max(0.0, max(source_weights) / 1.2 + adjustment))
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


def is_arxiv_source(item: CandidateItem) -> bool:
    """Return whether the item came directly from an arXiv source."""

    return item.source_type.casefold() == "arxiv"


def arxiv_soft_cap_count(item_count: int, max_arxiv_ratio: float) -> int:
    """Convert a ratio to an item target without excluding small editions entirely."""

    ratio = max(0.0, min(1.0, max_arxiv_ratio))
    return ceil(max(0, item_count) * ratio)


def select_source_diverse_items(
    ranked_items: list[CandidateItem],
    *,
    limit: int,
    max_arxiv_ratio: float,
) -> list[CandidateItem]:
    """Apply a soft arXiv cap while preserving the input ranking.

    The highest-ranked arXiv items are retained up to the target. Lower-ranked
    arXiv items are deferred in favor of other sources, then restored in their
    original order when there are not enough alternatives to fill the edition.
    """

    if limit <= 0 or not ranked_items:
        return []
    target_size = min(limit, len(ranked_items))
    arxiv_target = arxiv_soft_cap_count(target_size, max_arxiv_ratio)
    selected: list[tuple[int, CandidateItem]] = []
    deferred: list[tuple[int, CandidateItem]] = []
    arxiv_selected = 0

    for rank, item in enumerate(ranked_items):
        is_arxiv = is_arxiv_source(item)
        if is_arxiv and arxiv_selected >= arxiv_target:
            deferred.append((rank, item))
            continue
        selected.append((rank, item))
        arxiv_selected += int(is_arxiv)
        if len(selected) == target_size:
            break

    if len(selected) < target_size:
        selected.extend(deferred[: target_size - len(selected)])

    selected.sort(key=lambda entry: entry[0])
    return [item for _, item in selected]


def score_and_dedupe(
    records: list[SourceRecord],
    topics: list[TopicConfig],
    seen_keys: set[str],
    *,
    limit: int,
    soft: bool = False,
    max_arxiv_ratio: float | None = None,
    source_adjustments: Mapping[str, float] | None = None,
) -> list[CandidateItem]:
    scored = [
        candidate
        for record in records
        if (candidate := score_record(
            record, topics, seen_keys, soft=soft, source_adjustments=source_adjustments
        ))
        is not None
    ]
    ranked = dedupe_candidates(scored)
    if max_arxiv_ratio is not None:
        return select_source_diverse_items(
            ranked,
            limit=limit,
            max_arxiv_ratio=max_arxiv_ratio,
        )
    return ranked[:limit]


def group_by_topic(items: list[CandidateItem]) -> dict[str, list[CandidateItem]]:
    grouped: dict[str, list[CandidateItem]] = defaultdict(list)
    for item in items:
        for topic_id in item.topic_ids:
            grouped[topic_id].append(item)
    return dict(grouped)
