"""Topic configuration and query construction."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from autonews.core.exceptions import ConfigError


class TopicConfig(BaseModel):
    id: str
    name: str
    name_zh: str | None = None
    description: str = ""
    keywords: list[str] = Field(default_factory=list)
    # 中文关键词：仅用于匹配中文标题/正文，不进入英文学术 API 查询。
    keywords_zh: list[str] = Field(default_factory=list)
    negative_keywords: list[str] = Field(default_factory=list)
    source_weights: dict[str, float] = Field(default_factory=dict)
    min_score: float = 0.5
    # False 时该主题不向 arXiv/OpenAlex/Semantic Scholar 发查询
    # （用于产业动态等主要靠新闻/博客源承接的主题）。
    academic_search: bool = True

    @property
    def match_keywords(self) -> list[str]:
        """用于关键词匹配的全部词（英文 + 中文）。"""

        return [*self.keywords, *self.keywords_zh]

    @property
    def display_name(self) -> str:
        """User-facing topic label, localized when configured."""

        return (self.name_zh or "").strip() or self.name


class TopicsConfig(BaseModel):
    topics: list[TopicConfig]

    def by_id(self) -> dict[str, TopicConfig]:
        return {topic.id: topic for topic in self.topics}

    @property
    def academic(self) -> list[TopicConfig]:
        return [topic for topic in self.topics if topic.academic_search]


def load_topics(path: Path) -> TopicsConfig:
    if not path.exists():
        raise ConfigError(f"Topic config not found: {path}")
    payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    config = TopicsConfig.model_validate(payload)
    if not config.topics:
        raise ConfigError("Topic config must contain at least one topic.")
    for topic in config.topics:
        if not topic.match_keywords:
            raise ConfigError(f"Topic {topic.id} must define keywords.")
    return config


def build_topic_query(topic: TopicConfig, *, max_terms: int = 8) -> str:
    """Build a broad boolean-ish query for academic APIs (English keywords only)."""

    terms = []
    for keyword in topic.keywords[:max_terms]:
        if " " in keyword:
            terms.append(f'"{keyword}"')
        else:
            terms.append(keyword)
    return " OR ".join(terms)


def topic_text_blob(topic: TopicConfig) -> str:
    return " ".join(
        [topic.name, topic.display_name, topic.description, *topic.match_keywords]
    ).lower()
