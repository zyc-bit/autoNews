"""Markdown report rendering."""

from __future__ import annotations

from datetime import UTC, datetime

from autonews.models import CandidateItem, NewsRun


def _fmt_score(item: CandidateItem) -> str:
    return (
        f"total {item.score.total:.2f}, relevance {item.score.relevance:.2f}, "
        f"novelty {item.score.novelty:.2f}, credibility {item.score.credibility:.2f}"
    )


def _fmt_authors(item: CandidateItem) -> str:
    if not item.authors:
        return "Unknown authors"
    if len(item.authors) <= 3:
        return ", ".join(item.authors)
    return f"{', '.join(item.authors[:3])}, et al."


def render_report(
    *,
    generated_at: datetime,
    since: str,
    items: list[CandidateItem],
    topic_names: dict[str, str],
    dry_run: bool,
    metadata: dict[str, object] | None = None,
) -> str:
    date = generated_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        f"# AutoNews Frontier Brief - {generated_at.astimezone(UTC).date().isoformat()}",
        "",
        f"Generated: {date}",
        f"Window: last {since}",
        f"Mode: {'dry-run sample' if dry_run else 'live'}",
        "",
        "## Executive Picks",
        "",
    ]
    if not items:
        lines.extend(
            [
                "No candidate crossed the configured thresholds in this window.",
                "",
            ]
        )
    for index, item in enumerate(items, start=1):
        topics = ", ".join(topic_names.get(topic_id, topic_id) for topic_id in item.topic_ids)
        title = item.title_zh or item.title
        summary = item.summary_zh or item.summary
        lines.extend(
            [
                f"### {index}. [{title}]({item.url})",
                "",
                f"- Source: {item.source} ({item.source_type})",
                f"- Published: {item.published_at.astimezone(UTC).date().isoformat()}",
                f"- Authors: {_fmt_authors(item)}",
                f"- Topics: {topics or 'unclassified'}",
                f"- Score: {_fmt_score(item)}",
                "",
            ]
        )
        if item.title_zh and item.title_zh != item.title:
            lines.extend([f"Original title: {item.title}", ""])
        if summary:
            lines.extend([summary.strip(), ""])
        if item.body_zh:
            lines.extend(["#### Deep Dive", "", item.body_zh.strip(), ""])
        if item.reasons:
            lines.extend(["Why selected:", *[f"- {reason}" for reason in item.reasons], ""])
        if item.evidence_urls:
            lines.extend(["Evidence:", *[f"- {url}" for url in item.evidence_urls], ""])
        if item.risk_flags:
            lines.extend(["Risks / caveats:", *[f"- {flag}" for flag in item.risk_flags], ""])
    lines.extend(
        [
            "## Method",
            "",
            "- Sources are collected from academic APIs and configured RSS feeds.",
            "- Items are matched to topic keywords, deduplicated by DOI/arXiv id/URL/title similarity, and scored for relevance, novelty, credibility, and impact.",
            "- SQLite history is used to reduce repeated pushes across runs.",
            "",
        ]
    )
    if metadata:
        lines.extend(["## Run Metadata", ""])
        for key, value in sorted(metadata.items()):
            lines.append(f"- {key}: {value}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def rerender_run(run: NewsRun, topic_names: dict[str, str]) -> NewsRun:
    run.markdown = render_report(
        generated_at=run.generated_at,
        since=run.since,
        items=run.items,
        topic_names=topic_names,
        dry_run=run.dry_run,
        metadata=run.metadata,
    )
    return run
