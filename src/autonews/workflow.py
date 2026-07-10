"""End-to-end workflow."""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime

import httpx

from autonews.exceptions import PublicationGateError, SupabaseError
from autonews.fetchers import FetchResult, fetch_all_sources
from autonews.models import NewsRun, SourceRecord, stable_hash, utc_now
from autonews.openai_agents import OpenAINewsOrchestrator
from autonews.render import render_report, rerender_run
from autonews.scoring import arxiv_soft_cap_count, is_arxiv_source, score_and_dedupe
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


def _summarize_sources(fetch_result: FetchResult) -> dict[str, object]:
    """把逐源健康统计压缩成可入库的运行元数据。"""

    by_type = Counter()
    for stat in fetch_result.stats:
        if stat.status == "ok":
            by_type[stat.source_type] += stat.count
    return {
        "sources_total": len(fetch_result.stats),
        "sources_ok": fetch_result.ok_sources,
        "sources_empty": sum(1 for stat in fetch_result.stats if stat.status == "empty"),
        "sources_failed": [stat.name for stat in fetch_result.failed_sources],
        "records_by_type": dict(by_type),
    }


def _enforce_publication_gate(fetch_result: FetchResult, settings: AppSettings) -> None:
    """Reject a degraded collection before it can replace the published edition."""

    total_sources = len(fetch_result.stats)
    successful_sources = sum(1 for stat in fetch_result.stats if stat.status != "error")
    success_ratio = successful_sources / total_sources if total_sources else 0.0
    min_records = int(getattr(settings, "min_records", 1))
    min_ratio = float(getattr(settings, "min_source_success_ratio", 0.2))
    failures: list[str] = []
    if len(fetch_result.records) < min_records:
        failures.append(f"仅采集到 {len(fetch_result.records)} 条记录，低于门槛 {min_records}")
    if success_ratio < min_ratio:
        failures.append(
            f"信源请求成功率 {success_ratio:.0%}，低于门槛 {min_ratio:.0%}"
        )
    if failures:
        raise PublicationGateError("发布质量门槛未通过：" + "；".join(failures))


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

    metadata: dict[str, object] = {"seen_keys_loaded": len(seen_keys)}

    if dry_run:
        records = sample_records()
        _progress(f"dry-run:使用样例数据 {len(records)} 条")
    else:
        _progress(f"抓取信源中(回溯窗口 {since},{len(sources.active)} 个启用源并行)…")
        fetch_result = await fetch_all_sources(
            topics.topics,
            sources.active,
            since_delta=since_delta,
            per_topic_limit=max(10, limit),
            proxy=settings.http_proxy,
            contact_email=settings.contact_email,
            semantic_scholar_api_key=settings.semantic_scholar_api_key,
        )
        records = fetch_result.records
        metadata.update(_summarize_sources(fetch_result))
        failed = fetch_result.failed_sources
        _progress(
            f"抓取完成:{len(records)} 条原始记录,来源 {fetch_result.ok_sources} 成功"
            + (f",{len(failed)} 失败({', '.join(s.name for s in failed[:4])}…)" if failed else "")
        )
        try:
            _enforce_publication_gate(fetch_result, settings)
        except PublicationGateError as exc:
            _progress(f"停止发布并保留上一正式版本:{exc}")
            raise

    topic_names = {topic.id: topic.name for topic in topics.topics}
    generated_at = utc_now()
    brief_zh = ""

    run_ai = use_ai and not dry_run
    if run_ai:
        # 软预筛：保留关键词命中的边缘条目，交给 triage 智能体做语义判断。
        candidates = score_and_dedupe(
            records,
            topics.topics,
            seen_keys,
            limit=settings.triage_cap,
            soft=True,
            max_arxiv_ratio=settings.max_arxiv_ratio,
        )
        _progress(f"软预筛得到 {len(candidates)} 条候选进入多智能体管线")
        orchestrator = OpenAINewsOrchestrator(settings, topics)
        result = await orchestrator.run_pipeline(
            items=candidates,
            since=since,
            limit=limit,
            on_progress=_progress,
        )
        items = result.items
        brief_zh = result.brief_zh
        metadata["items_selected"] = len(items)
        metadata["records_collected"] = len(records)
        metadata["stage_stats"] = result.stage_stats
        metadata["themes"] = result.themes
        metadata["selected_item_ids"] = result.selected_item_ids
        metadata["risk_flags"] = result.risk_flags
        # 通过 jsonb metadata 传导给前端，无需 Supabase 迁移即可读取导读。
        if brief_zh:
            metadata["brief_zh"] = brief_zh
    else:
        # 严格路径（--no-ai / dry-run）：按 min_score 硬阈值确定最终报告。
        items = score_and_dedupe(
            records,
            topics.topics,
            seen_keys,
            limit=limit,
            soft=False,
            max_arxiv_ratio=settings.max_arxiv_ratio,
        )
        _progress(f"筛选出 {len(items)} 条入选信号")
        metadata["items_selected"] = len(items)
        metadata["records_collected"] = len(records)

    arxiv_selected = sum(is_arxiv_source(item) for item in items)
    arxiv_target = arxiv_soft_cap_count(len(items), settings.max_arxiv_ratio)
    metadata["arxiv_items_selected"] = arxiv_selected
    metadata["arxiv_items_backfilled"] = max(0, arxiv_selected - arxiv_target)
    metadata["arxiv_ratio"] = round(arxiv_selected / len(items), 4) if items else 0.0
    metadata["max_arxiv_ratio_target"] = settings.max_arxiv_ratio

    markdown = render_report(
        generated_at=generated_at,
        since=since,
        items=items,
        topic_names=topic_names,
        dry_run=dry_run,
        metadata=metadata,
        brief_zh=brief_zh,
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
        brief_zh=brief_zh,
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
                extended=settings.supabase_extended_schema,
            )
            run.metadata["supabase"] = "synced"
            _progress("Supabase 同步完成")
        except (SupabaseError, httpx.HTTPError) as exc:
            logger.warning("Supabase sync failed (local copy saved): %s", exc)
            run.metadata["supabase_error"] = str(exc)
            run.metadata["supabase"] = "failed"
            _progress(f"Supabase 同步失败(本地副本已保存):{exc}")
            run = write_run_files(run, settings.output_dir)
            await save_run(settings.database_path, run)
            if isinstance(exc, SupabaseError):
                raise
            raise SupabaseError(f"Supabase sync failed after local save: {exc}") from exc
        run = write_run_files(run, settings.output_dir)
        await save_run(settings.database_path, run)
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
