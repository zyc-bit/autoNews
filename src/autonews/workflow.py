"""End-to-end workflow."""

from __future__ import annotations

import asyncio
import logging
import random
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from autonews import localdb
from autonews.exceptions import (
    AutoNewsError,
    LarkBaseError,
    LarkWikiError,
    LocalDbError,
    PublicationGateError,
)
from autonews.fetchers import FetchResult, fetch_all_sources
from autonews.lark_sink import save_run_lark
from autonews.lark_wiki_sink import save_run_lark_wiki
from autonews.localdb import save_run_localdb
from autonews.models import CandidateItem, NewsRun, SourceRecord, stable_hash, utc_now
from autonews.openai_agents import OpenAINewsOrchestrator
from autonews.personalize import build_source_health_digest, maybe_update_profiles
from autonews.render import render_report, rerender_run
from autonews.scoring import arxiv_soft_cap_count, is_arxiv_source, score_and_dedupe
from autonews.settings import AppSettings
from autonews.sources import RssSource, SourcesConfig
from autonews.storage import (
    init_db,
    load_run_json,
    load_seen_keys,
    report_date,
    save_items,
    save_run,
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
            "Coupled Earth system model improves regional climate projections",
            "A new Earth system model couples atmosphere, ocean, land, and carbon-cycle processes for CMIP climate simulation.",
            "https://example.org/earth-system-model",
            "arxiv",
            "2606.00003",
            ["D. Modeler"],
        ),
        (
            "AI-HPC workflows couple foundation models with exascale simulations",
            "An AI-HPC convergence system combines machine learning for high-performance computing with in situ model steering.",
            "https://example.org/ai-hpc-convergence",
            "arxiv",
            "2606.00004",
            ["E. Systems Researcher"],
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


def pick_explore_items(
    pool: list[CandidateItem],
    selected: list[CandidateItem],
    *,
    slots: int,
) -> list[CandidateItem]:
    """从未入选候选中随机挑探索位条目并标注 explore=True。

    探索位用于防止反馈闭环收敛死：每日把少量低于常规入选线的条目追加到
    报告末尾，既给用户提供新信号，也为画像积累评估数据。无候选时优雅降级。
    """

    if slots <= 0:
        return []
    selected_ids = {item.id for item in selected}
    leftovers = [item for item in pool if item.id not in selected_ids]
    if not leftovers:
        return []
    picks = random.sample(leftovers, k=min(slots, len(leftovers)))
    for item in picks:
        item.explore = True
    return picks


async def _run_personal_sources(
    settings: AppSettings,
    topics: TopicsConfig,
    *,
    seen_keys: set[str],
    global_item_ids: set[str],
    since_delta: timedelta,
    report_date_str: str,
    on_progress: Callable[[str], None] | None = None,
) -> None:
    """为每位有 active 个人源的用户抓取并生成「为我推荐」个人条目。

    个人条目只写入 user_edition_items（该用户个人视图），绝不进入全局日报；
    任何环节失败仅记日志继续，整个通道绝不向外抛异常。
    """

    def _progress(message: str) -> None:
        if on_progress is not None:
            on_progress(message)

    try:
        db = settings.local_web_db_path
        now_iso = utc_now().isoformat()
        await localdb.mark_user_sources_expired(db, now_iso=now_iso)
        rows = await localdb.list_active_user_sources(db, now_iso=now_iso)
        if not rows:
            return
        by_user: dict[int, list[dict[str, object]]] = {}
        for row in rows:
            by_user.setdefault(row["user_id"], []).append(row)

        processed_users = 0
        total_items = 0
        for user_id, user_rows in by_user.items():
            try:
                rss_sources = [
                    RssSource(
                        name=row["name"],
                        url=row["url"],
                        source_type=row["source_type"] or "rss",
                        language=row["language"] or "en",
                        weight=row["weight"],
                    )
                    for row in user_rows[: settings.personal_sources_per_user]
                ]
                fetch_result = await fetch_all_sources(
                    topics.topics,
                    rss_sources,
                    since_delta=since_delta,
                    per_topic_limit=max(10, settings.personal_items_per_user * 2),
                    proxy=settings.http_proxy,
                    contact_email=settings.contact_email,
                    semantic_scholar_api_key=settings.semantic_scholar_api_key,
                    timeout=settings.fetch_timeout,
                )
                # 用户明确订阅的源宁低勿缺：soft=True 不按 min_score 硬过滤，
                # 只按分数取 top-N；同日全局已选条目不再重复进个人版。
                candidates = score_and_dedupe(
                    fetch_result.records,
                    topics.topics,
                    seen_keys,
                    limit=settings.personal_items_per_user,
                    soft=True,
                    max_arxiv_ratio=1.0,
                )
                candidates = [
                    item for item in candidates if item.id not in global_item_ids
                ]
                if not candidates:
                    continue
                try:
                    candidates = await OpenAINewsOrchestrator(
                        settings, topics
                    ).analyze_items(candidates)
                except Exception as exc:  # noqa: BLE001 - 分析失败保留未分析条目
                    logger.warning(
                        "personal analyze_items failed for user %s: %s", user_id, exc
                    )
                await localdb.replace_user_edition_items(
                    db,
                    report_date_str,
                    user_id,
                    [
                        localdb.item_row_from_candidate(item) | {"rank": idx}
                        for idx, item in enumerate(candidates)
                    ],
                )
                processed_users += 1
                total_items += len(candidates)
            except Exception as exc:  # noqa: BLE001 - 单用户失败不影响其他用户
                logger.warning(
                    "personal sources channel failed for user %s: %s", user_id, exc
                )
        _progress(
            f"个人订阅源通道完成：{processed_users}/{len(by_user)} 位用户，"
            f"共 {total_items} 条个人条目"
        )
    except Exception as exc:  # noqa: BLE001 - 个人通道绝不外抛
        logger.warning("personal sources channel failed: %s", exc)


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
            timeout=settings.fetch_timeout,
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

    topic_names = {topic.id: topic.display_name for topic in topics.topics}
    metadata["topic_names"] = topic_names
    generated_at = utc_now()
    brief_zh = ""

    run_ai = use_ai and not dry_run
    explore_pool: list[CandidateItem] = []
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
        # 通过 metadata 传导给前端，网页/API 直接读取导读。
        if brief_zh:
            metadata["brief_zh"] = brief_zh
        explore_pool = candidates
    else:
        # 严格路径（--no-ai / dry-run）：按 min_score 硬阈值确定最终报告。
        # 该路径保持完全确定性，不追加探索位（探索位只挂在 AI 管线路径上）。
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

    if run_ai and settings.web_explore_slots > 0:
        explore_items = pick_explore_items(
            explore_pool, items, slots=settings.web_explore_slots
        )
        if explore_items:
            items = [*items, *explore_items]
            metadata["explore_items"] = len(explore_items)
            _progress(f"追加 {len(explore_items)} 条探索位条目（低于常规入选线）")

    arxiv_selected = sum(is_arxiv_source(item) for item in items)
    arxiv_target = arxiv_soft_cap_count(len(items), settings.max_arxiv_ratio)
    metadata["arxiv_items_selected"] = arxiv_selected
    metadata["arxiv_items_backfilled"] = max(0, arxiv_selected - arxiv_target)
    metadata["arxiv_ratio"] = round(arxiv_selected / len(items), 4) if items else 0.0
    metadata["max_arxiv_ratio_target"] = settings.max_arxiv_ratio

    # 信源健康摘要：聚合全员 like/dislike 供开发者参考（不回流打分），
    # 随 run.metadata 持久化到本地 JSON、storage 与业务库；失败仅记日志不阻断。
    try:
        source_health = await build_source_health_digest(settings.local_web_db_path)
        metadata["source_health"] = source_health
        hinted = sum(1 for entry in source_health if "hint" in entry)
        _progress(
            f"信源健康摘要已生成：{len(source_health)} 个信源，"
            f"其中 {hinted} 个有差评/好评提示（仅供开发者参考）"
        )
    except Exception as exc:  # noqa: BLE001 - 摘要失败绝不阻断主流程
        logger.warning("source health digest failed: %s", exc)
        _progress(f"信源健康摘要生成失败（不影响主流程）：{exc}")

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

    sync_attempted = False
    sync_errors: list[AutoNewsError] = []
    stored_document_url = run.metadata.get("lark_wiki_url")
    document_url = (
        stored_document_url if isinstance(stored_document_url, str) else None
    )
    if not dry_run:
        # 本地业务库是内网 web 栈的唯一数据底座，默认开启；失败与其他 sink
        # 一样只记录错误并继续尝试其余 sink，最终汇总为非零退出。
        sync_attempted = True
        _progress("写入本地业务库…")
        try:
            await save_run_localdb(settings.local_web_db_path, report_date(run), run)
            run.metadata["localdb"] = "synced"
            run.metadata.pop("localdb_error", None)
            _progress("本地业务库写入完成")
        except LocalDbError as exc:
            logger.warning("Local web database write failed (local copy saved): %s", exc)
            run.metadata["localdb"] = "failed"
            run.metadata["localdb_error"] = str(exc)
            _progress(f"本地业务库写入失败（本地副本已保存）：{exc}")
            sync_errors.append(
                LocalDbError(f"Local web database write failed after local save: {exc}")
            )
    if (
        not dry_run
        and run_ai
        and settings.personal_items_per_user > 0
        and settings.personal_sources_per_user > 0
    ):
        # 个人订阅源通道：为每位用户生成「为我推荐」条目，只进个人视图；
        # 任何失败都在内部吞掉，不影响全局日报与其余 sink。
        await _run_personal_sources(
            settings,
            topics,
            seen_keys=seen_keys,
            global_item_ids={item.id for item in items},
            since_delta=since_delta,
            report_date_str=report_date(run),
            on_progress=_progress,
        )
    if not dry_run and settings.lark_wiki_enabled:
        sync_attempted = True
        _progress("发布 Markdown 到飞书知识库…")
        try:
            wiki_result = await asyncio.to_thread(
                save_run_lark_wiki,
                run,
                cli_bin=settings.lark_cli_bin,
                parent_url=settings.lark_wiki_parent_url,
                identity=settings.lark_identity,
                project_root=settings.project_root,
                timeout=settings.lark_timeout,
            )
            run.metadata["lark_wiki"] = "synced"
            run.metadata["lark_wiki_action"] = wiki_result.action
            run.metadata["lark_wiki_navigation_action"] = (
                wiki_result.navigation_action
            )
            run.metadata["lark_wiki_node_token"] = wiki_result.node_token
            run.metadata["lark_wiki_document_token"] = wiki_result.document_token
            run.metadata["lark_wiki_url"] = wiki_result.url
            document_url = wiki_result.url
            run.metadata.pop("lark_wiki_error", None)
            _progress(
                "飞书知识库发布完成"
                + ("（新建子文档）" if wiki_result.action == "created" else "（更新子文档）")
            )
        except LarkWikiError as exc:
            logger.warning("Lark Wiki publication failed (local copy saved): %s", exc)
            run.metadata["lark_wiki"] = "failed"
            run.metadata["lark_wiki_error"] = str(exc)
            for key in (
                "lark_wiki_action",
                "lark_wiki_navigation_action",
                "lark_wiki_node_token",
                "lark_wiki_document_token",
                "lark_wiki_url",
            ):
                run.metadata.pop(key, None)
            document_url = None
            _progress(f"飞书知识库发布失败（本地副本已保存）：{exc}")
            sync_errors.append(
                LarkWikiError(f"Lark Wiki publication failed after local save: {exc}")
            )

    if not dry_run and settings.lark_enabled:
        sync_attempted = True
        if not document_url:
            dependency_error = "飞书知识库文档链接不可用，已跳过多维表格同步"
            run.metadata["lark_base"] = "skipped"
            run.metadata["lark_base_error"] = dependency_error
            run.metadata.pop("lark_base_action", None)
            run.metadata.pop("lark_base_record_id", None)
            _progress(dependency_error)
            if not any(isinstance(error, LarkWikiError) for error in sync_errors):
                sync_errors.append(LarkBaseError(dependency_error))
        else:
            _progress("同步到飞书多维表格…")
            try:
                result = await asyncio.to_thread(
                    save_run_lark,
                    run,
                    cli_bin=settings.lark_cli_bin,
                    base_token=settings.lark_base_token,
                    table_id=settings.lark_table_id,
                    document_url=document_url,
                    identity=settings.lark_identity,
                    project_root=settings.project_root,
                    topic_names=topic_names,
                    timezone_name=settings.lark_timezone,
                    timeout=settings.lark_timeout,
                )
                run.metadata["lark_base"] = "synced"
                run.metadata["lark_base_action"] = result.action
                run.metadata["lark_base_record_id"] = result.record_id
                run.metadata.pop("lark_base_error", None)
                _progress(
                    "飞书多维表格同步完成"
                    + ("（新增）" if result.action == "created" else "（更新）")
                )
            except LarkBaseError as exc:
                logger.warning("Lark Base sync failed (local copy saved): %s", exc)
                run.metadata["lark_base"] = "failed"
                run.metadata["lark_base_error"] = str(exc)
                run.metadata.pop("lark_base_action", None)
                run.metadata.pop("lark_base_record_id", None)
                _progress(f"飞书多维表格同步失败（本地副本已保存）：{exc}")
                sync_errors.append(
                    LarkBaseError(f"Lark Base sync failed after local save: {exc}")
                )

    if sync_attempted:
        run = write_run_files(run, settings.output_dir)
        await save_run(settings.database_path, run)

    if not dry_run:
        # 反馈闭环维护：按需用 LLM 刷新用户画像文本。后台批处理，
        # 失败仅记日志不阻断。
        await maybe_update_profiles(settings, settings.local_web_db_path)

    if len(sync_errors) == 1:
        raise sync_errors[0]
    if sync_errors:
        details = "; ".join(str(error) for error in sync_errors)
        raise AutoNewsError(f"External syncs failed after local save: {details}")
    return run


def rerender_report_for_date(
    *,
    settings: AppSettings,
    topics: TopicsConfig,
    date: str,
) -> NewsRun:
    run = load_run_json(settings.output_dir, date)
    topic_names = {topic.id: topic.display_name for topic in topics.topics}
    rerender_run(run, topic_names)
    return write_run_files(run, settings.output_dir)
