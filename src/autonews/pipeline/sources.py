"""RSS/source configuration validation."""

from __future__ import annotations

import asyncio
from pathlib import Path
from urllib.parse import urlparse

import httpx
import yaml
from pydantic import BaseModel, Field

from autonews.core.exceptions import ConfigError
from autonews.core.networking import DEFAULT_HTTP_HEADERS


class RssSource(BaseModel):
    name: str
    url: str
    source_type: str = "rss"
    language: str = "en"
    weight: float | None = None
    enabled: bool = True
    # Runtime-only trust marker. Sources loaded from the operator-owned config
    # keep the default; user-submitted URLs are checked before every request.
    untrusted: bool = False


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
    timeout_seconds: float = 30.0,
    proxy: str | None = None,
    concurrency: int = 10,
) -> SourceValidationReport:
    if concurrency < 1:
        raise ValueError("source validation concurrency must be positive")
    report = validate_sources_config(config)
    issues = list(report.issues)
    semaphore = asyncio.Semaphore(concurrency)
    async with httpx.AsyncClient(
        timeout=timeout_seconds,
        follow_redirects=True,
        trust_env=False,
        headers=DEFAULT_HTTP_HEADERS,
        proxy=proxy,
    ) as client:
        async def check(source: RssSource) -> SourceValidationIssue | None:
            try:
                async with semaphore:
                    response = await client.get(source.url)
                if response.status_code >= 400:
                    return SourceValidationIssue(
                        source=source.name,
                        url=source.url,
                        message=f"HTTP {response.status_code}",
                    )
                challenge = (
                    response.headers.get("cf-mitigated")
                    or response.headers.get("x-amzn-waf-action")
                    or ""
                ).casefold()
                if challenge == "challenge":
                    return SourceValidationIssue(
                        source=source.name,
                        url=source.url,
                        message=f"HTTP {response.status_code} challenge",
                    )
                if not response.content:
                    return SourceValidationIssue(
                        source=source.name,
                        url=source.url,
                        message=f"HTTP {response.status_code} empty response",
                    )
            except httpx.HTTPError as exc:
                detail = str(exc).strip()
                return SourceValidationIssue(
                    source=source.name,
                    url=source.url,
                    message=(
                        f"{type(exc).__name__}: {detail}"
                        if detail
                        else type(exc).__name__
                    ),
                )
            return None

        live_issues = await asyncio.gather(*(check(source) for source in config.active))
        issues.extend(issue for issue in live_issues if issue is not None)
    return SourceValidationReport(ok=not issues, checked=len(config.active), issues=issues)
