"""Structured models for fetched records, scored items, and persisted runs."""

from __future__ import annotations

from datetime import UTC, datetime
from hashlib import sha256
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator


def utc_now() -> datetime:
    return datetime.now(UTC)


def stable_hash(value: str, *, length: int = 16) -> str:
    return sha256(value.encode("utf-8")).hexdigest()[:length]


class ScoreBreakdown(BaseModel):
    relevance: float = 0.0
    novelty: float = 0.0
    credibility: float = 0.0
    impact: float = 0.0
    total: float = 0.0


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
    topic_ids: list[str] = Field(default_factory=list)
    evidence_urls: list[str] = Field(default_factory=list)
    score: ScoreBreakdown = Field(default_factory=ScoreBreakdown)
    reasons: list[str] = Field(default_factory=list)
    risk_flags: list[str] = Field(default_factory=list)
    title_zh: str | None = None
    summary_zh: str | None = None
    category: str | None = None


class ReportPaths(BaseModel):
    markdown: str
    json: str


class NewsRun(BaseModel):
    id: str
    generated_at: datetime = Field(default_factory=utc_now)
    since: str
    limit: int
    dry_run: bool = False
    used_claude: bool = False
    topics: list[str] = Field(default_factory=list)
    items: list[CandidateItem] = Field(default_factory=list)
    markdown: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)
    paths: ReportPaths | None = None
