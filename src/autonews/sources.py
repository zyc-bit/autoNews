"""RSS/source configuration validation."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlparse

import httpx
import yaml
from pydantic import BaseModel, Field

from autonews.exceptions import ConfigError


class RssSource(BaseModel):
    name: str
    url: str
    source_type: str = "rss"
    language: str = "en"
    weight: float | None = None
    enabled: bool = True


class SourcesConfig(BaseModel):
    rss: list[RssSource] = Field(default_factory=list)

    @property
    def active(self) -> list[RssSource]:
        return [source for source in self.rss if source.enabled]


class SourceValidationIssue(BaseModel):
    source: str
    url: str | None = None
    severity: str = "error"
    message: str


class SourceValidationReport(BaseModel):
    ok: bool
    checked: int
    issues: list[SourceValidationIssue] = Field(default_factory=list)


def load_sources(path: Path) -> SourcesConfig:
    if not path.exists():
        raise ConfigError(f"Source config not found: {path}")
    payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return SourcesConfig.model_validate(payload)


def validate_sources_config(config: SourcesConfig) -> SourceValidationReport:
    issues: list[SourceValidationIssue] = []
    names: set[str] = set()
    for source in config.rss:
        if source.name in names:
            issues.append(
                SourceValidationIssue(
                    source=source.name,
                    url=source.url,
                    message="Duplicate source name.",
                )
            )
        names.add(source.name)
        parsed = urlparse(source.url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            issues.append(
                SourceValidationIssue(
                    source=source.name,
                    url=source.url,
                    message="Source URL must be absolute HTTP(S).",
                )
            )
    if not config.rss:
        issues.append(SourceValidationIssue(source="rss", message="No RSS sources configured."))
    return SourceValidationReport(ok=not issues, checked=len(config.rss), issues=issues)


async def validate_sources_live(
    config: SourcesConfig,
    *,
    timeout_seconds: float = 10.0,
) -> SourceValidationReport:
    report = validate_sources_config(config)
    issues = list(report.issues)
    async with httpx.AsyncClient(
        timeout=timeout_seconds,
        follow_redirects=True,
        trust_env=False,
    ) as client:
        for source in config.active:
            try:
                response = await client.get(source.url)
                if response.status_code >= 400:
                    issues.append(
                        SourceValidationIssue(
                            source=source.name,
                            url=source.url,
                            message=f"HTTP {response.status_code}",
                        )
                    )
            except httpx.HTTPError as exc:
                issues.append(
                    SourceValidationIssue(
                        source=source.name,
                        url=source.url,
                        message=str(exc),
                    )
                )
    return SourceValidationReport(ok=not issues, checked=len(config.active), issues=issues)
