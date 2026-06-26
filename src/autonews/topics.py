"""Topic configuration and query construction."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from autonews.exceptions import ConfigError


class TopicConfig(BaseModel):
    id: str
    name: str
    description: str = ""
    keywords: list[str] = Field(default_factory=list)
    negative_keywords: list[str] = Field(default_factory=list)
    source_weights: dict[str, float] = Field(default_factory=dict)
    min_score: float = 0.5


class TopicsConfig(BaseModel):
    topics: list[TopicConfig]

    def by_id(self) -> dict[str, TopicConfig]:
        return {topic.id: topic for topic in self.topics}


def load_topics(path: Path) -> TopicsConfig:
    if not path.exists():
        raise ConfigError(f"Topic config not found: {path}")
    payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    config = TopicsConfig.model_validate(payload)
    if not config.topics:
        raise ConfigError("Topic config must contain at least one topic.")
    for topic in config.topics:
        if not topic.keywords:
            raise ConfigError(f"Topic {topic.id} must define keywords.")
    return config


def build_topic_query(topic: TopicConfig, *, max_terms: int = 8) -> str:
    """Build a broad boolean-ish query for academic APIs."""

    terms = []
    for keyword in topic.keywords[:max_terms]:
        if " " in keyword:
            terms.append(f'"{keyword}"')
        else:
            terms.append(keyword)
    return " OR ".join(terms)


def topic_text_blob(topic: TopicConfig) -> str:
    return " ".join([topic.name, topic.description, *topic.keywords]).lower()
