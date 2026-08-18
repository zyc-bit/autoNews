"""Pure helpers for structured, user-specific content interests.

The module deliberately has no network or database dependency.  It sits at the
boundary between an untrusted LLM response and fetch/ranking code: payloads are
bounded and normalised here, equivalent searches receive the same hash, and a
single matcher works for :class:`SourceRecord`, :class:`CandidateItem`, and
persisted dictionary rows.
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
from collections.abc import Mapping, Sequence
from hashlib import sha256
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator

# Limits apply both to LLM-produced payloads and direct InterestSpec
# construction.  They keep hashing/matching inexpensive even when input is
# adversarial rather than merely malformed.
MAX_QUERY_LENGTH = 500
MAX_TERM_LENGTH = 96
MAX_TERMS = 24
MAX_ENTITIES = 12
MAX_ALIASES_PER_ENTITY = 8
MAX_TOPIC_IDS = 12
MAX_CONTENT_TYPES = 8
MAX_VENUES = 8
MAX_TEXT_BLOB_LENGTH = 32_000
MAX_SEARCH_QUERY_LENGTH = 2_000

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SPACE_RE = re.compile(r"\s+")
_QUERY_TOKEN_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9.+#_-]*|[\u3400-\u9fff]{2,}")
_EXCLUSION_MARKERS = (
    "但不要",
    "并且不要",
    "同时不要",
    "不要",
    "不包括",
    "不想看",
    "不关注",
    "排除",
    "剔除",
)
_ENGLISH_EXCLUSION_RE = re.compile(
    r"\b(?:but\s+not|without|excluding|exclude)\b", re.IGNORECASE
)
_NEGATIVE_SPLIT_RE = re.compile(
    r"\s*(?:、|,|，|;|；|/|\band\b|\bor\b|或者|以及|和|与|及|或)\s*",
    re.IGNORECASE,
)
_QUERY_STOPWORDS = {
    "and",
    "the",
    "for",
    "news",
    "about",
    "latest",
    "关注",
    "相关",
    "最新",
    "新闻",
    "动态",
}

_CONTENT_TYPE_ALIASES = {
    "academic": "paper",
    "academic paper": "paper",
    "论文": "paper",
    "学术论文": "paper",
    "paper": "paper",
    "papers": "paper",
    "期刊论文": "paper",
    "article": "article",
    "文章": "article",
    "news": "news",
    "新闻": "news",
    "资讯": "news",
    "blog": "blog",
    "博客": "blog",
    "product": "product",
    "产品": "product",
    "产品动态": "product",
    "release": "release",
    "发布": "release",
    "conference": "conference",
    "会议": "conference",
    "journal": "journal",
    "期刊": "journal",
    "report": "report",
    "报告": "report",
    "policy": "policy",
    "政策": "policy",
    "dataset": "dataset",
    "数据集": "dataset",
    "code": "code",
    "代码": "code",
    "video": "video",
    "视频": "video",
    "podcast": "podcast",
    "播客": "podcast",
    "opinion": "opinion",
    "观点": "opinion",
}
_LANGUAGE_ALIASES = {
    "zh": "zh",
    "zh-cn": "zh",
    "zh-hans": "zh",
    "cn": "zh",
    "chinese": "zh",
    "中文": "zh",
    "en": "en",
    "en-us": "en",
    "en-gb": "en",
    "english": "en",
    "英文": "en",
    "any": "any",
    "all": "any",
    "不限": "any",
    "任意": "any",
    "multilingual": "any",
}
_ACADEMIC_SOURCE_TYPES = {
    "arxiv",
    "crossref",
    "dblp",
    "journal",
    "conference",
    "openalex",
    "paper",
    "semantic_scholar",
    "semanticscholar",
}


def _clean_text(value: Any, *, limit: int) -> str:
    """Return bounded NFKC text without invoking arbitrary ``__str__`` code."""

    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return ""
    if isinstance(value, float) and not math.isfinite(value):
        return ""
    text = unicodedata.normalize("NFKC", str(value))
    text = _CONTROL_RE.sub(" ", text)
    text = _SPACE_RE.sub(" ", text).strip()
    return text[:limit].rstrip()


def _match_key(value: Any) -> str:
    return _clean_text(value, limit=MAX_TEXT_BLOB_LENGTH).casefold()


def _bounded_list(
    value: Any,
    *,
    max_items: int,
    item_length: int = MAX_TERM_LENGTH,
) -> list[str]:
    if isinstance(value, (str, int, float)) and not isinstance(value, bool):
        values: Sequence[Any] = [value]
    elif isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        values = value[: max_items * 2]
    else:
        return []
    result: list[str] = []
    seen: set[str] = set()
    for item in values:
        text = _clean_text(item, limit=item_length)
        key = text.casefold()
        if text and key not in seen:
            seen.add(key)
            result.append(text)
        if len(result) >= max_items:
            break
    return result


def _normalise_content_types(value: Any) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for item in _bounded_list(value, max_items=MAX_CONTENT_TYPES):
        key = item.casefold()
        canonical = _CONTENT_TYPE_ALIASES.get(key, key.replace(" ", "_"))
        if canonical and canonical not in seen:
            seen.add(canonical)
            result.append(canonical)
    return result


def _normalise_language(value: Any) -> str | None:
    text = _clean_text(value, limit=24).casefold().replace("_", "-")
    if not text:
        return None
    canonical = _LANGUAGE_ALIASES.get(text)
    if canonical:
        return canonical
    prefix = text.split("-", 1)[0]
    return prefix if prefix in {"zh", "en"} else None


def _normalise_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        key = value.strip().casefold()
        if key in {"true", "yes", "1", "academic", "是", "需要", "学术"}:
            return True
        if key in {"false", "no", "0", "non-academic", "否", "不要", "非学术"}:
            return False
    return None


def _normalise_year(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        year = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return year if 1900 <= year <= 2200 else None


def _venue_values(value: Any, *, default_year: int | None = None) -> list[str]:
    """Accept strings, lists, or ``{"name": ..., "year": ...}`` venue objects."""

    if isinstance(value, Mapping):
        name = _clean_text(
            value.get("name") or value.get("venue") or value.get("title"),
            limit=MAX_TERM_LENGTH,
        )
        year = _normalise_year(value.get("year")) or default_year
        if not name:
            return []
        return [f"{name} {year}" if year and str(year) not in name else name]
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        venues: list[str] = []
        for item in value[: MAX_VENUES * 2]:
            venues.extend(_venue_values(item, default_year=default_year))
            if len(venues) >= MAX_VENUES:
                break
        return _bounded_list(venues, max_items=MAX_VENUES)
    return _bounded_list(value, max_items=MAX_VENUES)


def _normalise_aliases(value: Any) -> dict[str, list[str]]:
    if not isinstance(value, Mapping):
        return {}
    result: dict[str, list[str]] = {}
    seen_names: set[str] = set()
    for raw_name, raw_aliases in list(value.items())[: MAX_ENTITIES * 2]:
        name = _clean_text(raw_name, limit=MAX_TERM_LENGTH)
        key = name.casefold()
        if not name or key in seen_names:
            continue
        aliases = _bounded_list(raw_aliases, max_items=MAX_ALIASES_PER_ENTITY)
        aliases = [alias for alias in aliases if alias.casefold() != key]
        result[name] = aliases
        seen_names.add(key)
        if len(result) >= MAX_ENTITIES:
            break
    return result


def _normalise_entities(value: Any) -> tuple[list[str], dict[str, list[str]]]:
    if isinstance(value, (str, int, float)) and not isinstance(value, bool):
        values: Sequence[Any] = [value]
    elif isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        values = value[: MAX_ENTITIES * 2]
    elif isinstance(value, Mapping):
        # Also accept {"OpenAI": ["Open AI"]} shorthand.
        return list(_normalise_aliases(value)), _normalise_aliases(value)
    else:
        return [], {}

    entities: list[str] = []
    aliases: dict[str, list[str]] = {}
    seen: set[str] = set()
    for item in values:
        if isinstance(item, Mapping):
            name = _clean_text(
                item.get("name") or item.get("entity") or item.get("canonical"),
                limit=MAX_TERM_LENGTH,
            )
            item_aliases = _bounded_list(
                item.get("aliases") or item.get("alias"),
                max_items=MAX_ALIASES_PER_ENTITY,
            )
        else:
            name = _clean_text(item, limit=MAX_TERM_LENGTH)
            item_aliases = []
        key = name.casefold()
        if not name or key in seen:
            continue
        seen.add(key)
        entities.append(name)
        if item_aliases:
            aliases[name] = [alias for alias in item_aliases if alias.casefold() != key]
        if len(entities) >= MAX_ENTITIES:
            break
    return entities, aliases


def _split_natural_exclusions(query: str) -> tuple[str, list[str]]:
    """Extract only explicit, easy-to-audit negative clauses from free text."""

    marker_at: tuple[int, int] | None = None
    for marker in _EXCLUSION_MARKERS:
        index = query.find(marker)
        if index >= 0 and (marker_at is None or index < marker_at[0]):
            marker_at = (index, index + len(marker))
    english = _ENGLISH_EXCLUSION_RE.search(query)
    if english and (marker_at is None or english.start() < marker_at[0]):
        marker_at = (english.start(), english.end())
    if marker_at is None:
        return query, []
    positive = query[: marker_at[0]].strip(" ,，;；。.!！:：-")
    negative = query[marker_at[1] :].strip(" ,，;；。.!！:：-")
    terms = _bounded_list(
        [part for part in _NEGATIVE_SPLIT_RE.split(negative) if part],
        max_items=MAX_TERMS,
    )
    return positive or query, terms


class InterestSpec(BaseModel):
    """Bounded, JSON-serialisable description of one persistent interest."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    query: str = Field(default="", max_length=MAX_QUERY_LENGTH)
    # Optional English/provider-oriented form produced by the request parser.
    # The original query remains the local multilingual matching contract.
    external_query: str = Field(default="", max_length=MAX_QUERY_LENGTH)
    include_terms: list[str] = Field(default_factory=list, max_length=MAX_TERMS)
    exclude_terms: list[str] = Field(default_factory=list, max_length=MAX_TERMS)
    entities: list[str] = Field(default_factory=list, max_length=MAX_ENTITIES)
    aliases: dict[str, list[str]] = Field(default_factory=dict)
    topic_ids: list[str] = Field(default_factory=list, max_length=MAX_TOPIC_IDS)
    content_types: list[str] = Field(default_factory=list, max_length=MAX_CONTENT_TYPES)
    language: str | None = None
    academic: bool | None = None
    venue: list[str] = Field(default_factory=list, max_length=MAX_VENUES)
    year: int | None = None

    @field_validator("query", "external_query", mode="before")
    @classmethod
    def validate_query(cls, value: Any) -> str:
        return _clean_text(value, limit=MAX_QUERY_LENGTH)

    @field_validator("include_terms", "exclude_terms", mode="before")
    @classmethod
    def validate_terms(cls, value: Any) -> list[str]:
        return _bounded_list(value, max_items=MAX_TERMS)

    @field_validator("entities", mode="before")
    @classmethod
    def validate_entities(cls, value: Any) -> list[str]:
        return _bounded_list(value, max_items=MAX_ENTITIES)

    @field_validator("aliases", mode="before")
    @classmethod
    def validate_aliases(cls, value: Any) -> dict[str, list[str]]:
        return _normalise_aliases(value)

    @field_validator("topic_ids", mode="before")
    @classmethod
    def validate_topic_ids(cls, value: Any) -> list[str]:
        return _bounded_list(value, max_items=MAX_TOPIC_IDS)

    @field_validator("content_types", mode="before")
    @classmethod
    def validate_content_types(cls, value: Any) -> list[str]:
        return _normalise_content_types(value)

    @field_validator("language", mode="before")
    @classmethod
    def validate_language(cls, value: Any) -> str | None:
        return _normalise_language(value)

    @field_validator("academic", mode="before")
    @classmethod
    def validate_academic(cls, value: Any) -> bool | None:
        return _normalise_bool(value)

    @field_validator("venue", mode="before")
    @classmethod
    def validate_venue(cls, value: Any) -> list[str]:
        return _venue_values(value)

    @field_validator("year", mode="before")
    @classmethod
    def validate_year(cls, value: Any) -> int | None:
        return _normalise_year(value)

    @computed_field(return_type=str)
    @property
    def query_hash(self) -> str:
        """Stable identifier used to deduplicate equivalent subscriptions."""

        return interest_query_hash(self)


class InterestMatch(BaseModel):
    """Explainable result from :func:`match_interest`."""

    score: float = Field(ge=0.0, le=1.0)
    base_score: float = Field(ge=0.0, le=1.0)
    excluded: bool = False
    filter_mismatch: bool = False
    excluded_by: list[str] = Field(default_factory=list)
    matched_terms: list[str] = Field(default_factory=list)
    matched_entities: list[str] = Field(default_factory=list)
    matched_topic_ids: list[str] = Field(default_factory=list)
    matched_content_types: list[str] = Field(default_factory=list)
    matched_venues: list[str] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)


def normalize_interest_payload(payload: Any) -> InterestSpec:
    """Normalise an untrusted LLM payload into a bounded :class:`InterestSpec`.

    Unknown fields and non-scalar objects are ignored.  Common LLM field names
    (``positive_keywords``, ``negative_keywords``, ``venues`` and so on) are
    accepted to avoid making prompt wording part of the persistence contract.
    """

    if isinstance(payload, InterestSpec):
        # Revalidation gives callers a detached value and keeps this function's
        # behaviour consistent if a model was produced with model_construct().
        payload = payload.model_dump(exclude={"query_hash"})
    if isinstance(payload, str):
        raw: Mapping[str, Any] = {"query": payload}
    elif isinstance(payload, Mapping):
        raw = payload
    else:
        raw = {}

    query = _clean_text(
        raw.get("query")
        or raw.get("search_query")
        or raw.get("description")
        or raw.get("interest"),
        limit=MAX_QUERY_LENGTH,
    )
    query, implicit_excludes = _split_natural_exclusions(query)
    external_query = _clean_text(
        raw.get("external_query")
        or raw.get("search_query_en")
        or raw.get("query_en"),
        limit=MAX_QUERY_LENGTH,
    )

    includes: list[str] = []
    for key in ("include_terms", "positive_keywords", "keywords", "include"):
        includes.extend(_bounded_list(raw.get(key), max_items=MAX_TERMS))
    include_terms = _bounded_list(includes, max_items=MAX_TERMS)

    excludes: list[str] = list(implicit_excludes)
    for key in ("exclude_terms", "negative_keywords", "exclude", "blocked_terms"):
        excludes.extend(_bounded_list(raw.get(key), max_items=MAX_TERMS))
    exclude_terms = _bounded_list(excludes, max_items=MAX_TERMS)

    entities, embedded_aliases = _normalise_entities(raw.get("entities"))
    standalone_aliases = _normalise_aliases(raw.get("aliases"))
    alias_lookup = {name.casefold(): name for name in entities}
    aliases: dict[str, list[str]] = {}
    for source in (embedded_aliases, standalone_aliases):
        for raw_name, raw_values in source.items():
            canonical_name = alias_lookup.get(raw_name.casefold(), raw_name)
            if canonical_name.casefold() not in alias_lookup:
                if len(entities) >= MAX_ENTITIES:
                    continue
                entities.append(canonical_name)
                alias_lookup[canonical_name.casefold()] = canonical_name
            aliases[canonical_name] = _bounded_list(
                [*(aliases.get(canonical_name) or []), *raw_values],
                max_items=MAX_ALIASES_PER_ENTITY,
            )

    year = _normalise_year(raw.get("year"))
    venue_input = (
        raw.get("venue")
        or raw.get("venues")
        or raw.get("conference")
        or raw.get("journal")
    )
    venue = _venue_values(venue_input, default_year=year)

    return InterestSpec(
        query=query,
        external_query=external_query,
        include_terms=include_terms,
        exclude_terms=exclude_terms,
        entities=entities,
        aliases=aliases,
        topic_ids=raw.get("topic_ids") or raw.get("topics") or [],
        content_types=raw.get("content_types") or raw.get("content_type") or [],
        language=raw.get("language") or raw.get("lang"),
        academic=raw.get("academic") if "academic" in raw else raw.get("academic_search"),
        venue=venue,
        year=year,
    )


# British spelling is handy internally, while the exported American spelling
# matches the rest of the project's API vocabulary.
normalise_interest_payload = normalize_interest_payload


def _canonical_interest(spec: InterestSpec) -> dict[str, Any]:
    def keys(values: Sequence[str]) -> list[str]:
        return sorted({_match_key(value) for value in values if _match_key(value)})

    canonical_aliases: dict[str, list[str]] = {}
    for name, values in spec.aliases.items():
        canonical_aliases[_match_key(name)] = keys(values)
    return {
        "schema": 1,
        "query": _match_key(spec.query),
        "include_terms": keys(spec.include_terms),
        "exclude_terms": keys(spec.exclude_terms),
        "entities": keys(spec.entities),
        "aliases": canonical_aliases,
        "topic_ids": keys(spec.topic_ids),
        "content_types": keys(spec.content_types),
        "language": spec.language,
        "academic": spec.academic,
        "venue": keys(spec.venue),
        "year": spec.year,
    }


def interest_query_hash(spec: InterestSpec | Mapping[str, Any] | str, *, length: int = 32) -> str:
    """Hash semantic query fields independent of case, spacing, and list order."""

    normalised = spec if isinstance(spec, InterestSpec) else normalize_interest_payload(spec)
    canonical = json.dumps(
        _canonical_interest(normalised),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = sha256(canonical.encode("utf-8")).hexdigest()
    return digest[: max(8, min(int(length), len(digest)))]


def _quote_search_term(value: str) -> str:
    value = value.replace("\\", " ").replace('"', " ")
    value = _SPACE_RE.sub(" ", value).strip()
    if not value:
        return ""
    # Quoting phrases also prevents an LLM-provided AND/OR token from becoming
    # an unintended operator.
    return f'"{value}"' if (" " in value or value.upper() in {"AND", "OR", "NOT"}) else value


def build_search_query(
    spec: InterestSpec | Mapping[str, Any] | str,
    *,
    max_terms: int = 16,
    include_exclusions: bool = True,
) -> str:
    """Build a deterministic, provider-neutral boolean search expression."""

    interest = spec if isinstance(spec, InterestSpec) else normalize_interest_payload(spec)
    max_terms = max(1, min(int(max_terms), MAX_TERMS))
    base_query = interest.external_query or interest.query
    if interest.year and base_query and str(interest.year) not in base_query:
        base_query = f"{base_query} {interest.year}"
    venue_terms = [
        venue
        if not interest.year or str(interest.year) in venue
        else f"{venue} {interest.year}"
        for venue in interest.venue
    ]
    positives = _bounded_list(
        [
            base_query,
            *interest.include_terms,
            *interest.entities,
            *(alias for values in interest.aliases.values() for alias in values),
            *venue_terms,
        ],
        max_items=max_terms,
        item_length=MAX_QUERY_LENGTH,
    )
    rendered = [_quote_search_term(term) for term in positives]
    rendered = [term for term in rendered if term]
    if not rendered:
        return ""
    query = rendered[0] if len(rendered) == 1 else f"({' OR '.join(rendered)})"
    if include_exclusions:
        negatives = [_quote_search_term(term) for term in interest.exclude_terms[:max_terms]]
        negatives = [term for term in negatives if term]
        if negatives:
            negative_query = negatives[0] if len(negatives) == 1 else f"({' OR '.join(negatives)})"
            query = f"{query} NOT {negative_query}"
    return query[:MAX_SEARCH_QUERY_LENGTH].rstrip()


def _mapping_for_item(item: Any) -> Mapping[str, Any]:
    if isinstance(item, Mapping):
        return item
    if isinstance(item, BaseModel):
        return item.model_dump()
    # Duck typing keeps this helper usable for lightweight fetcher records, but
    # accesses only known fields and never serialises an arbitrary object.
    result: dict[str, Any] = {}
    for name in (
        "title",
        "summary",
        "url",
        "source",
        "source_type",
        "published_at",
        "authors",
        "doi",
        "arxiv_id",
        "topic_ids",
        "title_zh",
        "summary_zh",
        "body_zh",
        "category",
        "metadata",
    ):
        try:
            result[name] = getattr(item, name)
        except (AttributeError, TypeError):
            continue
    return result


def _text_values(value: Any, *, limit: int = 32) -> list[str]:
    if isinstance(value, (str, int, float)) and not isinstance(value, bool):
        text = _clean_text(value, limit=2_000)
        return [text] if text else []
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        result: list[str] = []
        for item in value[:limit]:
            result.extend(_text_values(item, limit=1))
        return result
    return []


def _item_parts(
    item: Any,
) -> tuple[str, set[str], set[str], str, bool | None, int | None]:
    row = _mapping_for_item(item)
    metadata = row.get("metadata") if isinstance(row.get("metadata"), Mapping) else {}
    text_fields = (
        "title",
        "summary",
        "description",
        "title_zh",
        "summary_zh",
        "body_zh",
        "category",
        "source",
        "authors",
        "keywords",
        "entities",
        "venue",
        "journal",
        "conference",
        "event",
        "booktitle",
        "container_title",
        "year",
    )
    metadata_text_fields = (
        "title",
        "summary",
        "description",
        "keywords",
        "entities",
        "venue",
        "journal",
        "conference",
        "event",
        "booktitle",
        "container_title",
        "content_type",
        "year",
    )
    text_values: list[str] = []
    for name in text_fields:
        text_values.extend(_text_values(row.get(name)))
    for name in metadata_text_fields:
        text_values.extend(_text_values(metadata.get(name)))
    blob = _match_key(" ".join(text_values))[:MAX_TEXT_BLOB_LENGTH]

    topic_values = [
        *_text_values(row.get("topic_ids")),
        *_text_values(row.get("topics")),
        *_text_values(metadata.get("topic_ids")),
        *_text_values(metadata.get("topics")),
    ]
    topics = {_match_key(value) for value in topic_values if _match_key(value)}

    type_values = [
        *_text_values(row.get("content_type")),
        *_text_values(row.get("content_types")),
        *_text_values(row.get("type")),
        *_text_values(row.get("category")),
        *_text_values(row.get("source_type")),
        *_text_values(metadata.get("content_type")),
        *_text_values(metadata.get("content_types")),
    ]
    content_types = set(_normalise_content_types(type_values))
    source_type = _match_key(row.get("source_type"))
    has_academic_id = bool(row.get("doi") or row.get("arxiv_id"))
    metadata_academic = _normalise_bool(
        row.get("academic") if "academic" in row else metadata.get("academic")
    )
    academic: bool | None
    if metadata_academic is not None:
        academic = metadata_academic
    elif (
        source_type in _ACADEMIC_SOURCE_TYPES
        or has_academic_id
        or bool({"paper", "conference", "journal"} & content_types)
    ):
        academic = True
        content_types.add("paper")
    elif source_type or content_types:
        academic = False
    else:
        academic = None

    language = _normalise_language(row.get("language") or metadata.get("language"))
    if language is None and blob:
        chinese_chars = len(re.findall(r"[\u3400-\u9fff]", blob))
        latin_chars = len(re.findall(r"[a-z]", blob))
        if chinese_chars >= 4 and chinese_chars > latin_chars / 3:
            language = "zh"
        elif latin_chars >= 10:
            language = "en"
    item_year = _normalise_year(row.get("year") or metadata.get("year"))
    if item_year is None:
        published = row.get("published_at") or metadata.get("published_at")
        match = re.match(r"\s*((?:19|20)\d{2})", str(published or ""))
        item_year = int(match.group(1)) if match else None
    return blob, topics, content_types, language or "", academic, item_year


def _contains_term(blob: str, term: str) -> bool:
    needle = _match_key(term)
    if not blob or not needle:
        return False
    if needle in blob:
        # Prevent a short ASCII interest such as "AI" matching "said".
        if needle.isascii() and needle.replace("-", "").isalnum() and len(needle) <= 3:
            return re.search(rf"(?<![\w]){re.escape(needle)}(?![\w])", blob) is not None
        return True
    # Treat punctuation and whitespace as equivalent separators for English
    # names ("AI-Agent" vs. "AI Agent").
    parts = [re.escape(part) for part in re.split(r"[\W_]+", needle) if part]
    return bool(len(parts) > 1 and re.search(r"[\W_]+".join(parts), blob))


def _query_match_terms(query: str) -> list[str]:
    terms = [query]
    terms.extend(
        token
        for token in _QUERY_TOKEN_RE.findall(query)
        if token.casefold() not in _QUERY_STOPWORDS and len(token) >= 2
    )
    return _bounded_list(terms, max_items=MAX_TERMS, item_length=MAX_QUERY_LENGTH)


def is_excluded(spec: InterestSpec | Mapping[str, Any] | str, item: Any) -> bool:
    """Return ``True`` when any explicit negative term occurs in the item."""

    interest = spec if isinstance(spec, InterestSpec) else normalize_interest_payload(spec)
    blob, _, _, _, _, _ = _item_parts(item)
    return any(_contains_term(blob, term) for term in interest.exclude_terms)


def apply_subscription_boost(
    score: float,
    *,
    explicit_subscription: bool = True,
    boost: float = 0.35,
) -> float:
    """Give explicit user intent precedence while preserving a 0..1 score.

    ``score + boost * (1-score)`` avoids flattening already-good matches at the
    ceiling.  Callers must apply exclusions first; :func:`match_interest` does
    this automatically and never revives excluded content.
    """

    value = max(0.0, min(float(score), 1.0))
    if not explicit_subscription or value <= 0.0:
        return value
    strength = max(0.0, min(float(boost), 1.0))
    return min(1.0, value + strength * (1.0 - value))


def match_interest(
    spec: InterestSpec | Mapping[str, Any] | str,
    item: Any,
    *,
    explicit_subscription: bool = False,
    subscription_boost: float = 0.35,
) -> InterestMatch:
    """Score one content item against an interest and explain every signal."""

    interest = spec if isinstance(spec, InterestSpec) else normalize_interest_payload(spec)
    (
        blob,
        item_topics,
        item_types,
        item_language,
        item_academic,
        item_year,
    ) = _item_parts(item)

    excluded_by = [term for term in interest.exclude_terms if _contains_term(blob, term)]
    if excluded_by:
        return InterestMatch(
            score=0.0,
            base_score=0.0,
            excluded=True,
            excluded_by=excluded_by,
            reasons=["命中排除词"],
        )

    # Explicit filters only reject when the item supplies enough metadata to
    # prove a mismatch.  Unknown metadata remains eligible for text matching.
    if (
        interest.academic is not None
        and item_academic is not None
        and interest.academic != item_academic
    ):
        return InterestMatch(
            score=0.0,
            base_score=0.0,
            filter_mismatch=True,
            reasons=["学术类型不匹配"],
        )
    if (
        interest.language not in (None, "any")
        and item_language
        and interest.language != item_language
    ):
        return InterestMatch(
            score=0.0,
            base_score=0.0,
            filter_mismatch=True,
            reasons=["语言不匹配"],
        )
    if interest.year is not None and item_year is not None and interest.year != item_year:
        return InterestMatch(
            score=0.0,
            base_score=0.0,
            filter_mismatch=True,
            reasons=["年份不匹配"],
        )

    matched_terms = [term for term in interest.include_terms if _contains_term(blob, term)]
    query_terms = _bounded_list(
        [
            *_query_match_terms(interest.query),
            *_query_match_terms(interest.external_query),
        ],
        max_items=MAX_TERMS,
        item_length=MAX_QUERY_LENGTH,
    )
    matched_query_terms = [term for term in query_terms if _contains_term(blob, term)]
    matched_topics = [
        topic_id for topic_id in interest.topic_ids if _match_key(topic_id) in item_topics
    ]
    matched_types = [
        content_type for content_type in interest.content_types if content_type in item_types
    ]
    matched_venues = [venue for venue in interest.venue if _contains_term(blob, venue)]

    matched_entities: list[str] = []
    for entity in interest.entities:
        aliases = next(
            (
                values
                for name, values in interest.aliases.items()
                if name.casefold() == entity.casefold()
            ),
            [],
        )
        if any(_contains_term(blob, term) for term in [entity, *aliases]):
            matched_entities.append(entity)

    score = 0.0
    reasons: list[str] = []
    if interest.include_terms and matched_terms:
        score += 0.45 * len(matched_terms) / len(interest.include_terms)
        reasons.append("命中关注词")
    if query_terms and matched_query_terms:
        # The full phrase is first and deserves slightly more credit, while
        # token matches make free-form Chinese/English queries tolerant.
        fraction = len(matched_query_terms) / len(query_terms)
        score += 0.20 * fraction
        reasons.append("命中自然语言检索词")
    if interest.entities and matched_entities:
        score += 0.25 * len(matched_entities) / len(interest.entities)
        reasons.append("命中实体或别名")
    if interest.topic_ids and matched_topics:
        score += 0.35 * len(matched_topics) / len(interest.topic_ids)
        reasons.append("命中主题")
    if interest.content_types and matched_types:
        score += 0.15 * len(matched_types) / len(interest.content_types)
        reasons.append("命中内容类型")
    if interest.venue and matched_venues:
        score += 0.25 * len(matched_venues) / len(interest.venue)
        reasons.append("命中会议或期刊")
    if interest.language not in (None, "any") and item_language == interest.language:
        score += 0.05
        reasons.append("语言匹配")
    if interest.academic is not None and item_academic == interest.academic:
        score += 0.05
        reasons.append("学术类型匹配")
    if interest.year is not None and item_year == interest.year:
        score += 0.10
        reasons.append("年份匹配")

    base_score = min(1.0, score)
    final_score = apply_subscription_boost(
        base_score,
        explicit_subscription=explicit_subscription,
        boost=subscription_boost,
    )
    if explicit_subscription and base_score > 0.0:
        reasons.append("明确订阅加权")
    return InterestMatch(
        score=round(final_score, 6),
        base_score=round(base_score, 6),
        matched_terms=matched_terms,
        matched_entities=matched_entities,
        matched_topic_ids=matched_topics,
        matched_content_types=matched_types,
        matched_venues=matched_venues,
        reasons=reasons,
    )


def interest_match_score(
    spec: InterestSpec | Mapping[str, Any] | str,
    item: Any,
    *,
    explicit_subscription: bool = False,
) -> float:
    """Numeric convenience wrapper around :func:`match_interest`."""

    return match_interest(
        spec,
        item,
        explicit_subscription=explicit_subscription,
    ).score


# Concise aliases for ranking code that reads item-first.
def score_interest(
    item: Any,
    spec: InterestSpec | Mapping[str, Any] | str,
    *,
    explicit_subscription: bool = False,
) -> float:
    return interest_match_score(spec, item, explicit_subscription=explicit_subscription)


__all__ = [
    "InterestMatch",
    "InterestSpec",
    "MAX_ALIASES_PER_ENTITY",
    "MAX_CONTENT_TYPES",
    "MAX_ENTITIES",
    "MAX_QUERY_LENGTH",
    "MAX_TERMS",
    "MAX_TOPIC_IDS",
    "MAX_VENUES",
    "apply_subscription_boost",
    "build_search_query",
    "interest_match_score",
    "interest_query_hash",
    "is_excluded",
    "match_interest",
    "normalise_interest_payload",
    "normalize_interest_payload",
    "score_interest",
]
