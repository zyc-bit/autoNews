"""Structured models for fetched records, scored items, and persisted runs."""

from __future__ import annotations

from datetime import UTC, datetime
from hashlib import sha256
from typing import Any

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator

PRIVATE_METADATA_KEYS = {
    "ai_provider",
    "agent_selected_item_ids",
    "agent_risk_flags",
    "openai_selected_item_ids",
    "openai_risk_flags",
}


def utc_now() -> datetime:
    return datetime.now(UTC)


def stable_hash(value: str, *, length: int = 16) -> str:
    return sha256(value.encode("utf-8")).hexdigest()[:length]


class ScoreBreakdown(BaseModel):
    relevance: float = Field(default=0.0, ge=0.0, le=1.0)
    novelty: float = Field(default=0.0, ge=0.0, le=1.0)
    credibility: float = Field(default=0.0, ge=0.0, le=1.0)
    impact: float = Field(default=0.0, ge=0.0, le=1.0)
    total: float = Field(default=0.0, ge=0.0, le=1.0)


class SourceRecord(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    id: str
    title: str
    summary: str = ""
    url: str
    source: str
    source_type: str = "rss"
    published_at: datetime = Field(default_factory=utc_now)
    authors: list[str] = Field(default_factory=list)
    doi: str | None = None
    arxiv_id: str | None = None
    image_url: str | None = None
    image_alt: str | None = None
    image_source: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("published_at", mode="before")
    @classmethod
    def ensure_datetime(cls, value: Any) -> datetime:
        if isinstance(value, datetime):
            return value if value.tzinfo else value.replace(tzinfo=UTC)
        if isinstance(value, str):
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
        return value


class CandidateItem(BaseModel):
    id: str
    title: str
    summary: str = ""
    url: str
    source: str
    source_type: str = "rss"
    published_at: datetime
    authors: list[str] = Field(default_factory=list)
    doi: str | None = None
    arxiv_id: str | None = None
    image_url: str | None = None
    image_alt: str | None = None
    image_source: str | None = None
    topic_ids: list[str] = Field(default_factory=list)
    evidence_urls: list[str] = Field(default_factory=list)
    score: ScoreBreakdown = Field(default_factory=ScoreBreakdown)
    reasons: list[str] = Field(default_factory=list)
    risk_flags: list[str] = Field(default_factory=list)
    title_zh: str | None = None
    summary_zh: str | None = None
    category: str | None = None
    body_zh: str | None = None
    # 由 analyst 智能体产出：要点与证据置信度（高/中/低）。
    key_points: list[str] = Field(default_factory=list)
    analysis_confidence: str | None = None
    # 探索位：低于常规入选阈值、为防反馈收敛而随机追加的条目。
    explore: bool = False
    # In-memory namespace for records fetched from an untrusted per-user feed.
    # It is intentionally excluded from model dumps: it is an authorization
    # boundary, not user-facing content or persisted metadata.
    private_scope: str | None = Field(default=None, exclude=True, repr=False)


class ReportPaths(BaseModel):
    model_config = ConfigDict(serialize_by_alias=True)

    markdown: str
    json_path: str = Field(
        validation_alias=AliasChoices("json_path", "json"),
        serialization_alias="json",
    )

    @property
    def json(self) -> str:
        """Backward-compatible attribute for report files written before 0.2."""

        return self.json_path


class NewsRun(BaseModel):
    id: str
    generated_at: datetime = Field(default_factory=utc_now)
    since: str
    limit: int
    dry_run: bool = False
    topics: list[str] = Field(default_factory=list)
    items: list[CandidateItem] = Field(default_factory=list)
    markdown: str = ""
    # 当日编辑导读（由 editor 智能体产出）。
    brief_zh: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)
    paths: ReportPaths | None = None

    @field_validator("metadata", mode="after")
    @classmethod
    def remove_private_metadata(cls, value: dict[str, Any]) -> dict[str, Any]:
        return {key: item for key, item in value.items() if key not in PRIVATE_METADATA_KEYS}
