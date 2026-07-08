"""End-to-end workflow."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime

import httpx

from autonews.exceptions import SupabaseError
from autonews.fetchers import fetch_all_sources
from autonews.models import NewsRun, SourceRecord, stable_hash, utc_now
from autonews.openai_agents import OpenAINewsOrchestrator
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

# 每天最多为评分 top N 条信号生成深度博客正文。
BLOG_LIMIT = 20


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
    use_ai: bool = True,
    on_progress: Callable[[str], None] | None = None,
) -> NewsRun:
    def _progress(message: str) -> None:
        if on_progress is not None:
            on_progress(message)

    since_delta = parse_duration(since)
    _progress("初始化本地数据库…")
    await init_db(settings.database_path)
    seen_keys = await load_seen_keys(settings.database_path)
    _progress(f"加载历史去重键 {len(seen_keys)} 条")
    if dry_run:
        records = sample_records()
        _progress(f"dry-run:使用样例数据 {len(records)} 条")
    else:
        _progress(f"抓取信源中(回溯窗口 {since})…")
        records = await fetch_all_sources(
            topics.topics,
            sources.rss,
            since_delta=since_delta,
            per_topic_limit=max(10, limit),
        )
        _progress(f"抓取完成,收到原始记录 {len(records)} 条")
    _progress("打分与去重中…")
    items = score_and_dedupe(records, topics.topics, seen_keys, limit=limit)
    _progress(f"筛选出 {len(items)} 条入选信号")
    topic_names = {topic.id: topic.name for topic in topics.topics}
    metadata = {
        "records_collected": len(records),
        "items_selected": len(items),
        "seen_keys_loaded": len(seen_keys),
    }

    generated_at = utc_now()
    markdown = render_report(
        generated_at=generated_at,
        since=since,
        items=items,
        topic_names=topic_names,
        dry_run=dry_run,
        metadata=metadata,
    )
    if use_ai and not dry_run:
        orchestrator = OpenAINewsOrchestrator(settings, topics)
        _progress("综合分析中(此步较慢,通常需要 30–120 秒)…")
        synthesis = await orchestrator.synthesize(
            items=items,
            since=since,
            limit=limit,
        )
        markdown = synthesis.get("markdown") or markdown
        selected_item_ids = ",".join(
            str(item_id) for item_id in synthesis.get("selected_item_ids", [])
        )
        risk_flags = "; ".join(
            str(flag) for flag in synthesis.get("risk_flags", [])
        )
        metadata["selected_item_ids"] = selected_item_ids
        metadata["risk_flags"] = risk_flags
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
        _progress("综合完成,已生成中文报告")
        blog_targets = items[:BLOG_LIMIT]
        if blog_targets:
            _progress(
                f"为 top {len(blog_targets)} 条撰写深度博客"
                "(可能需要数分钟)…"
            )
            bodies = await orchestrator.write_blogs(
                items=blog_targets,
                topic_names=topic_names,
                on_item=_progress,
            )
            for item in items:
                if item.id in bodies:
                    item.body_zh = bodies[item.id]
            _progress(f"博客撰写完成,共 {len(bodies)}/{len(blog_targets)} 篇")
        markdown = render_report(
            generated_at=generated_at,
            since=since,
            items=items,
            topic_names=topic_names,
            dry_run=dry_run,
            metadata=metadata,
        )

    run = NewsRun(
        id=stable_hash(f"{datetime.now(UTC).isoformat()}:{since}:{limit}:{dry_run}"),
        generated_at=generated_at,
        since=since,
        limit=limit,
        dry_run=dry_run,
        topics=[topic.id for topic in topics.topics],
        items=items,
        markdown=markdown,
        metadata=metadata,
    )
    _progress("保存条目与报告文件到本地…")
    await save_items(settings.database_path, items)
    run = write_run_files(run, settings.output_dir)
    await save_run(settings.database_path, run)
    if not dry_run and settings.supabase_url and settings.supabase_service_role_key:
        _progress("同步到 Supabase…")
        try:
            await save_run_supabase(
                run,
                base_url=settings.supabase_url,
                service_role_key=settings.supabase_service_role_key,
            )
            run.metadata["supabase"] = "synced"
            _progress("Supabase 同步完成")
        except (SupabaseError, httpx.HTTPError) as exc:
            # Best-effort mirror: local SQLite + report files already saved.
            logger.warning("Supabase sync failed (local copy saved): %s", exc)
            run.metadata["supabase_error"] = str(exc)
            _progress(f"Supabase 同步失败(本地副本已保存):{exc}")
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
