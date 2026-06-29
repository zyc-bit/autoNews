"""End-to-end workflow."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

import httpx

from autonews.claude import ClaudeNewsOrchestrator
from autonews.exceptions import SupabaseError
from autonews.fetchers import fetch_all_sources
from autonews.models import NewsRun, SourceRecord, stable_hash, utc_now
from autonews.render import render_report, rerender_run
from autonews.scoring import score_and_dedupe
from autonews.settings import AppSettings
from autonews.sources import SourcesConfig
from autonews.storage import (
    init_db,
    load_run_json,
    load_seen_keys,
    save_items,
    save_run,
    save_run_supabase,
    write_run_files,
)
from autonews.timeutils import parse_duration
from autonews.topics import TopicsConfig

logger = logging.getLogger(__name__)


def sample_records(now: datetime | None = None) -> list[SourceRecord]:
    current = now or utc_now()
    rows = [
        (
            "AI Scientist agents propose and test scientific hypotheses",
            "A closed-loop system combines literature mining, hypothesis generation, and experiment planning for scientific discovery.",
            "https://arxiv.org/abs/2606.00001",
            "arxiv",
            "2606.00001",
            ["A. Researcher", "B. Scientist"],
        ),
        (
            "Foundation models accelerate protein and materials discovery",
            "A foundation model for science improves molecular discovery and protein design benchmarks.",
            "https://arxiv.org/abs/2606.00002",
            "arxiv",
            "2606.00002",
            ["C. Builder"],
        ),
        (
            "Energy efficient AI accelerators for distributed training",
            "A new accelerator design reduces energy for large-scale AI compute and distributed training.",
            "https://example.org/ai-compute",
            "rss",
            None,
            ["D. Engineer"],
        ),
    ]
    records = []
    for title, summary, url, source_type, arxiv_id, authors in rows:
        records.append(
            SourceRecord(
                id=stable_hash(url),
                title=title,
                summary=summary,
                url=url,
                source="Dry-run sample",
                source_type=source_type,
                published_at=current,
                authors=authors,
                arxiv_id=arxiv_id,
            )
        )
    return records


async def run_news_workflow(
    *,
    settings: AppSettings,
    topics: TopicsConfig,
    sources: SourcesConfig,
    since: str,
    limit: int,
    dry_run: bool = False,
    use_claude: bool = True,
) -> NewsRun:
    since_delta = parse_duration(since)
    await init_db(settings.database_path)
    seen_keys = await load_seen_keys(settings.database_path)
    if dry_run:
        records = sample_records()
    else:
        records = await fetch_all_sources(
            topics.topics,
            sources.rss,
            since_delta=since_delta,
            per_topic_limit=max(10, limit),
        )
    items = score_and_dedupe(records, topics.topics, seen_keys, limit=limit)
    topic_names = {topic.id: topic.name for topic in topics.topics}
    metadata = {
        "records_collected": len(records),
        "items_selected": len(items),
        "seen_keys_loaded": len(seen_keys),
    }

    generated_at = utc_now()
    used_claude = False
    markdown = render_report(
        generated_at=generated_at,
        since=since,
        items=items,
        topic_names=topic_names,
        used_claude=False,
        dry_run=dry_run,
        metadata=metadata,
    )
    if use_claude and not dry_run:
        synthesis = await ClaudeNewsOrchestrator(settings, topics).synthesize(
            items=items,
            since=since,
            limit=limit,
        )
        markdown = synthesis.get("markdown") or markdown
        metadata["claude_selected_item_ids"] = ",".join(
            str(item_id) for item_id in synthesis.get("selected_item_ids", [])
        )
        metadata["claude_risk_flags"] = "; ".join(
            str(flag) for flag in synthesis.get("risk_flags", [])
        )
        zh_by_id = {
            entry["id"]: entry
            for entry in synthesis.get("items", [])
            if isinstance(entry, dict) and entry.get("id")
        }
        for item in items:
            entry = zh_by_id.get(item.id)
            if entry:
                item.title_zh = entry.get("title_zh") or None
                item.summary_zh = entry.get("summary_zh") or None
                item.category = entry.get("category") or None
        used_claude = True

    run = NewsRun(
        id=stable_hash(f"{datetime.now(UTC).isoformat()}:{since}:{limit}:{dry_run}"),
        generated_at=generated_at,
        since=since,
        limit=limit,
        dry_run=dry_run,
        used_claude=used_claude,
        topics=[topic.id for topic in topics.topics],
        items=items,
        markdown=markdown,
        metadata=metadata,
    )
    await save_items(settings.database_path, items)
    run = write_run_files(run, settings.output_dir)
    await save_run(settings.database_path, run)
    if not dry_run and settings.supabase_url and settings.supabase_service_role_key:
        try:
            await save_run_supabase(
                run,
                base_url=settings.supabase_url,
                service_role_key=settings.supabase_service_role_key,
            )
            run.metadata["supabase"] = "synced"
        except (SupabaseError, httpx.HTTPError) as exc:
            # Best-effort mirror: local SQLite + report files already saved.
            logger.warning("Supabase sync failed (local copy saved): %s", exc)
            run.metadata["supabase_error"] = str(exc)
    return run


def rerender_report_for_date(
    *,
    settings: AppSettings,
    topics: TopicsConfig,
    date: str,
) -> NewsRun:
    run = load_run_json(settings.output_dir, date)
    topic_names = {topic.id: topic.name for topic in topics.topics}
    rerender_run(run, topic_names)
    return write_run_files(run, settings.output_dir)
