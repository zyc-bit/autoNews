"""Candidate matching, deduplication, and scoring."""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict, deque
from collections.abc import Mapping
from difflib import SequenceMatcher
from math import ceil
from urllib.parse import urlsplit, urlunsplit

from autonews.core.models import CandidateItem, ScoreBreakdown, SourceRecord, stable_hash
from autonews.pipeline.topics import TopicConfig


def normalize_title(title: str) -> str:
    normalized = unicodedata.normalize("NFKC", title).casefold()
    normalized = re.sub(r"[^\w]+", " ", normalized, flags=re.UNICODE)
    return re.sub(r"\s+", " ", normalized.replace("_", " ")).strip()


def fuzzy_title_pairs(
    normalized_titles: list[str],
    *,
    threshold: float = 0.92,
    candidates_per_block: int = 24,
):
    """Yield bounded likely-fuzzy pairs instead of comparing every title.

    A high SequenceMatcher ratio requires similar length and normally shares a
    stable prefix or suffix. Two small rolling blocks keep work O(n*k), even
    for adversarial same-prefix titles, while exact titles/DOI/URL remain
    handled by identity keys.
    """

    blocks: dict[str, deque[int]] = defaultdict(
        lambda: deque(maxlen=max(1, candidates_per_block))
    )
    for index, title in enumerate(normalized_titles):
        if not title:
            continue
        compact = title.replace(" ", "")
        keys = {f"p:{compact[:12]}", f"s:{compact[-12:]}"}
        candidates: set[int] = set()
        for key in keys:
            candidates.update(blocks[key])
        for previous in sorted(candidates):
            other = normalized_titles[previous]
            shorter, longer = sorted((len(title), len(other)))
            if not longer or shorter / longer < 0.85:
                continue
            if SequenceMatcher(None, title, other).ratio() >= threshold:
                yield index, previous
        for key in keys:
            blocks[key].append(index)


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
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    try:
        port = parsed.port
    except ValueError:
        return value.strip().rstrip("/")
    port_suffix = ""
    if port and not (
        (parsed.scheme.casefold() == "http" and port == 80)
        or (parsed.scheme.casefold() == "https" and port == 443)
    ):
        port_suffix = f":{port}"
    userinfo = parsed.netloc.rsplit("@", 1)[0] + "@" if "@" in parsed.netloc else ""
    # Article URLs from private feeds are security identities, not merely SEO
    # canonical hints. Preserve credentials, query ordering/encoding and a
    # non-root trailing slash; only normalize scheme/host/default port/fragment.
    path = parsed.path or "/"
    return urlunsplit(
        (
            parsed.scheme.casefold(),
            f"{userinfo}{host}{port_suffix}",
            path,
            parsed.query,
            "",
        )
    )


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


def _scope_identity_keys(keys: list[str], scope: str | None) -> list[str]:
    """Namespace every identity emitted by an untrusted source feed.

    Even a legitimate DOI/arXiv record can carry feed-specific summaries or
    access-controlled annotations.  Cross-scope merging would let the first
    private representation win a shared item row, so public and private copies
    stay distinct unless a later trusted ingestion explicitly reconciles them.
    """

    if not scope:
        return keys
    return [f"private:{scope}:{key}" for key in keys]


def _item_keys_from_record_scoped(record: SourceRecord) -> list[str]:
    scope_text = _record_private_scope(record)
    return _scope_identity_keys(item_keys_from_record(record), scope_text)


def _record_private_scope(record: SourceRecord) -> str | None:
    value = record.metadata.get("private_scope")
    return str(value).strip() if isinstance(value, str) and value.strip() else None


def _candidate_id(
    keys: set[str],
    fallback: str,
    *,
    private_scope: str | None,
) -> str:
    """Build a stable item id without crossing a private-source boundary."""

    digest = stable_hash("|".join(sorted(keys)) or fallback)
    return f"private-{private_scope}-{digest}" if private_scope else digest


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
    return _scope_identity_keys(
        item_keys_from_record(proxy),
        candidate.private_scope,
    )


def dedupe_source_records(records: list[SourceRecord]) -> list[SourceRecord]:
    """Merge cross-provider variants before user-interest matching.

    Scholarly providers often assign different record ids and landing URLs to
    the same paper. DOI/arXiv ids, normalized URLs, exact/fuzzy titles, and the
    richest available metadata are combined into one SourceRecord.
    """

    def richness(record: SourceRecord) -> tuple[int, int, int, float]:
        metadata = record.metadata
        return (
            int(bool(record.doi)) + int(bool(record.arxiv_id)),
            int(bool(metadata.get("venue"))) + int(bool(metadata.get("year"))),
            len(record.summary or ""),
            record.published_at.timestamp(),
        )

    def merge(primary: SourceRecord, secondary: SourceRecord) -> SourceRecord:
        if richness(secondary) > richness(primary):
            primary, secondary = secondary, primary
        metadata = dict(primary.metadata)
        for key, value in secondary.metadata.items():
            if key not in metadata or metadata[key] in (None, "", [], {}):
                metadata[key] = value
        image_record = primary if primary.image_url else secondary
        same_image = bool(
            primary.image_url
            and secondary.image_url
            and primary.image_url == secondary.image_url
        )
        return primary.model_copy(
            deep=True,
            update={
                "summary": max((primary.summary, secondary.summary), key=len),
                "authors": list(dict.fromkeys([*primary.authors, *secondary.authors])),
                "doi": primary.doi or secondary.doi,
                "arxiv_id": primary.arxiv_id or secondary.arxiv_id,
                "image_url": image_record.image_url,
                "image_alt": image_record.image_alt
                or (secondary.image_alt if same_image else None),
                "image_source": image_record.image_source
                or (secondary.image_source if same_image else None),
                "metadata": metadata,
            },
        )

    # A record can bridge two groups (for example, one provider knows only the
    # DOI, another only the arXiv id, and a third knows both).  Assigning each
    # key to a single mutable group misses that transitive relationship.  Build
    # connected components first, then merge every record in each component.
    parent = list(range(len(records)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left: int, right: int) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root == right_root:
            return
        # Keep the earliest record as the component root so output ordering is
        # deterministic and compatible with the previous first-seen behavior.
        if left_root < right_root:
            parent[right_root] = left_root
        else:
            parent[left_root] = right_root

    key_owner: dict[str, int] = {}
    normalized_titles: list[str] = []
    scope_groups: dict[str | None, list[int]] = defaultdict(list)
    for index, record in enumerate(records):
        for key in _item_keys_from_record_scoped(record):
            owner = key_owner.setdefault(key, index)
            union(index, owner)

        normalized_titles.append(normalize_title(record.title))
        scope_groups[_record_private_scope(record)].append(index)

    # Fuzzy title equality is not a safe bridge between a private tenant feed
    # and the public pool. Compare only within the same privacy scope; exact
    # identities above are scoped by the same rule.
    for indexes in scope_groups.values():
        scoped_titles = [normalized_titles[index] for index in indexes]
        for local_index, local_previous in fuzzy_title_pairs(scoped_titles):
            union(indexes[local_index], indexes[local_previous])

    components: dict[int, list[SourceRecord]] = {}
    for index, record in enumerate(records):
        components.setdefault(find(index), []).append(record)

    groups: list[SourceRecord] = []
    for component in components.values():
        combined = component[0].model_copy(deep=True)
        for record in component[1:]:
            combined = merge(combined, record)
        groups.append(combined)
    return groups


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

    keys = set(_item_keys_from_record_scoped(record))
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

    private_scope = _record_private_scope(record)
    return CandidateItem(
        id=_candidate_id(keys, record.id, private_scope=private_scope),
        title=record.title,
        summary=record.summary,
        url=record.url,
        source=record.source,
        source_type=record.source_type,
        published_at=record.published_at,
        authors=record.authors,
        doi=record.doi,
        arxiv_id=record.arxiv_id,
        image_url=record.image_url,
        image_alt=record.image_alt,
        image_source=record.image_source,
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
        private_scope=private_scope,
    )


def score_explicit_record(
    record: SourceRecord,
    topics: list[TopicConfig],
    seen_keys: set[str],
) -> CandidateItem:
    """Score a record from an explicitly subscribed source or saved search.

    Explicit subscriptions may extend beyond the shared topic taxonomy.  A
    normal topic match keeps the standard score; otherwise a conservative
    candidate is retained instead of silently dropping requested content.
    """

    matched = score_record(record, topics, seen_keys, soft=True)
    if matched is not None:
        matched.reasons = sorted({*matched.reasons, "explicit subscription"})
        return matched

    keys = set(_item_keys_from_record_scoped(record))
    seen = bool(keys.intersection(seen_keys))
    novelty = 0.25 if seen else 1.0
    raw_weight = record.metadata.get("source_weight")
    source_weight = float(raw_weight) if isinstance(raw_weight, (int, float)) else 0.9
    credibility = min(1.0, max(0.0, source_weight / 1.2))
    relevance = 0.5
    impact = 0.5
    total = round(
        relevance * 0.38 + novelty * 0.22 + credibility * 0.20 + impact * 0.20,
        4,
    )
    risk_flags = ["Outside shared topic taxonomy; retained for explicit subscription."]
    if seen:
        risk_flags.append("Previously seen; likely update or duplicate.")
    if not record.doi and not record.arxiv_id:
        risk_flags.append("No DOI/arXiv id detected.")
    private_scope = _record_private_scope(record)
    return CandidateItem(
        id=_candidate_id(keys, record.id, private_scope=private_scope),
        title=record.title,
        summary=record.summary,
        url=record.url,
        source=record.source,
        source_type=record.source_type,
        published_at=record.published_at,
        authors=record.authors,
        doi=record.doi,
        arxiv_id=record.arxiv_id,
        image_url=record.image_url,
        image_alt=record.image_alt,
        image_source=record.image_source,
        topic_ids=[],
        evidence_urls=[record.url],
        score=ScoreBreakdown(
            relevance=relevance,
            novelty=novelty,
            credibility=round(credibility, 4),
            impact=impact,
            total=total,
        ),
        reasons=["explicit subscription", "outside shared topic taxonomy"],
        risk_flags=risk_flags,
        private_scope=private_scope,
    )


def score_explicit_records(
    records: list[SourceRecord],
    topics: list[TopicConfig],
    seen_keys: set[str],
    *,
    limit: int | None = None,
) -> list[CandidateItem]:
    """Score and de-duplicate an explicit-source/query record collection."""

    ranked = dedupe_candidates(
        [score_explicit_record(record, topics, seen_keys) for record in records]
    )
    return ranked if limit is None else ranked[: max(0, limit)]


def dedupe_candidates(candidates: list[CandidateItem]) -> list[CandidateItem]:
    """De-duplicate candidates with exact identities and bounded fuzzy matching.

    The old implementation compared every new title with every existing group
    representative.  ``SequenceMatcher`` is relatively expensive, so a large
    provider response could make the synchronous scoring path quadratic.  Build
    connected components once instead: exact identities are indexed in O(n),
    while :func:`fuzzy_title_pairs` limits fuzzy comparisons to a small number
    of prefix/suffix neighbours.  Keeping the input sorted by score preserves
    the previous highest-score representative and stable output order.
    """

    if not candidates:
        return []

    ranked = sorted(candidates, key=lambda item: item.score.total, reverse=True)
    parent = list(range(len(ranked)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left: int, right: int) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root == right_root:
            return
        # The first (highest-scoring) occurrence remains the component root.
        if left_root < right_root:
            parent[right_root] = left_root
        else:
            parent[left_root] = right_root

    identity_owner: dict[str, int] = {}
    normalized_titles: list[str] = []
    scope_groups: dict[str | None, list[int]] = defaultdict(list)
    for index, candidate in enumerate(ranked):
        keys = item_keys_from_candidate(candidate)
        # ``CandidateItem.id`` is the only identity available for malformed
        # records that carry no URL/title/DOI/arXiv key; retain the old fallback
        # behaviour without making IDs override richer identities.
        if not keys:
            keys = [
                (
                    f"id:private:{candidate.private_scope}:{candidate.id}"
                    if candidate.private_scope
                    else f"id:{candidate.id}"
                )
            ]
        for key in keys:
            owner = identity_owner.setdefault(key, index)
            union(index, owner)
        normalized_titles.append(normalize_title(candidate.title))
        scope_groups[candidate.private_scope].append(index)

    for indexes in scope_groups.values():
        scoped_titles = [normalized_titles[index] for index in indexes]
        for local_index, local_previous in fuzzy_title_pairs(scoped_titles):
            union(indexes[local_index], indexes[local_previous])

    components: dict[int, list[CandidateItem]] = {}
    for index, candidate in enumerate(ranked):
        components.setdefault(find(index), []).append(candidate)

    merged: list[CandidateItem] = []
    for component in components.values():
        # Components are encountered in ranked order, so the first item is the
        # same representative the previous implementation would normally keep.
        primary = component[0]
        topic_ids: set[str] = set()
        evidence_urls: set[str] = set()
        reasons: set[str] = set()
        risk_flags: set[str] = set()
        for candidate in component:
            topic_ids.update(candidate.topic_ids)
            evidence_urls.update(candidate.evidence_urls)
            reasons.update(candidate.reasons)
            risk_flags.update(candidate.risk_flags)
            if candidate.score.total > primary.score.total:
                primary = candidate
        if not primary.image_url:
            image_candidate = next(
                (candidate for candidate in component if candidate.image_url),
                None,
            )
            if image_candidate is not None:
                primary.image_url = image_candidate.image_url
                primary.image_alt = image_candidate.image_alt
                primary.image_source = image_candidate.image_source
        elif not primary.image_alt or not primary.image_source:
            same_image = next(
                (
                    candidate
                    for candidate in component
                    if candidate.image_url == primary.image_url
                    and (candidate.image_alt or candidate.image_source)
                ),
                None,
            )
            if same_image is not None:
                primary.image_alt = primary.image_alt or same_image.image_alt
                primary.image_source = primary.image_source or same_image.image_source
        primary.topic_ids = sorted(topic_ids)
        primary.evidence_urls = sorted(evidence_urls)
        primary.reasons = sorted(reasons)
        primary.risk_flags = sorted(risk_flags)
        merged.append(primary)

    return merged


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
