"""End-to-end workflow."""

from __future__ import annotations

import asyncio
import logging
import random
from collections import Counter, defaultdict
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import TypeVar

from autonews import localdb
from autonews.exceptions import (
    AutoNewsError,
    LarkBaseError,
    LarkWikiError,
    LocalDbError,
    PublicationGateError,
)
from autonews.enrich import enrich_images
from autonews.fetchers import (
    FetchResult,
    canonicalize_source_url,
    fetch_academic_query,
    fetch_all_sources,
    fetch_configured_sources,
    fetch_general_query,
)
from autonews.interests import (
    InterestSpec,
    build_search_query,
    is_excluded,
    match_interest,
    normalize_interest_payload,
)
from autonews.lark_sink import save_run_lark
from autonews.lark_wiki_sink import save_run_lark_wiki
from autonews.localdb import save_run_localdb
from autonews.models import CandidateItem, NewsRun, SourceRecord, stable_hash, utc_now
from autonews.openai_agents import OpenAINewsOrchestrator
from autonews.personal_editions import EditionCandidate, select_personal_edition
from autonews.personalize import build_source_health_digest, maybe_update_profiles
from autonews.render import render_report, rerender_run
from autonews.scoring import (
    arxiv_soft_cap_count,
    dedupe_source_records,
    is_arxiv_source,
    score_and_dedupe,
    score_explicit_record,
    score_explicit_records,
)
from autonews.settings import AppSettings
from autonews.source_notifications import (
    SourceFetchEvidence,
    configured_source_evidence,
    notify_sources_without_updates,
    previous_local_day_window,
)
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
from autonews.url_safety import configure_allowed_special_networks

logger = logging.getLogger(__name__)

_T = TypeVar("_T")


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


def _summarize_sources(
    fetch_result: FetchResult,
    *,
    records: list[SourceRecord] | None = None,
) -> dict[str, object]:
    """把逐源健康统计压缩成可入库的运行元数据。"""

    by_type = Counter()
    if records is None:
        for stat in fetch_result.stats:
            if stat.status == "ok":
                by_type[stat.source_type] += stat.count
    else:
        by_type.update(record.source_type for record in records)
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


def fit_explore_within_limit(
    selected: list[CandidateItem],
    explore_items: list[CandidateItem],
    *,
    limit: int,
) -> list[CandidateItem]:
    """Reserve exploration slots inside the edition limit, never beyond it."""

    budget = max(0, limit)
    explores = explore_items[:budget]
    keep_selected = max(0, budget - len(explores))
    return [*selected[:keep_selected], *explores]


def _interest_spec_from_row(row: dict[str, object]) -> InterestSpec:
    payload = dict(row.get("query") or {})
    stored_topics = [str(value) for value in (row.get("topic_ids") or []) if value]
    if stored_topics and not payload.get("topic_ids"):
        payload["topic_ids"] = stored_topics
    if not payload.get("query"):
        payload["query"] = str(row.get("raw_text") or row.get("name") or "")
    return normalize_interest_payload(payload)


def _record_source_key(record: SourceRecord) -> str | None:
    value = record.metadata.get("canonical_source_url")
    return canonicalize_source_url(value) if isinstance(value, str) and value else None


def _namespace_private_candidate(item: CandidateItem, source_key: str) -> CandidateItem:
    """Keep untrusted source variants isolated from other private feeds.

    Two private feeds can publish the same URL/title while carrying different
    summaries or access-controlled details.  Candidate IDs are persisted in a
    shared ``items`` table, so using the ordinary URL/title hash would let the
    first variant win the row and be reused for another user's edition.  Scope
    the ID to the canonical feed identity; subscribers to the *same* feed still
    share one analyzed item, while distinct private feeds remain separate.
    """

    namespace = stable_hash(f"private-source:{source_key}", length=12)
    if item.private_scope == namespace:
        # ``score_explicit_record`` already applies this scope to the identity
        # and candidate id. Avoid growing a second prefix on that normal path.
        return item
    return item.model_copy(
        update={
            "id": f"private-{namespace}-{item.id}",
            "private_scope": namespace,
        }
    )


def _scope_private_source_record(
    record: SourceRecord, source_key: str
) -> SourceRecord:
    """Attach the same non-serialised identity scope before record de-duplication."""

    namespace = stable_hash(f"private-source:{source_key}", length=12)
    metadata = dict(record.metadata)
    metadata["private_scope"] = namespace
    return record.model_copy(deep=True, update={"metadata": metadata})


def _fair_unique_union(
    entries_by_user: dict[int, list[tuple[str, _T]]],
    *,
    limit: int,
    rotation_seed: str,
) -> dict[str, _T]:
    """Select a bounded unique union with at most one new key per user/round.

    Both the starting user and each user's starting entry rotate between report
    dates, so neither later users nor a user's second/third subscription can be
    permanently starved. Duplicate keys never consume another slot and are
    still fanned out through the full subscription maps retained by the caller.
    """

    if limit <= 0:
        return {}
    user_ids = sorted(user_id for user_id, entries in entries_by_user.items() if entries)
    if not user_ids:
        return {}
    # Daily runs use a calendar ordinal, giving a true round-robin start across
    # consecutive dates instead of a hash that could repeatedly pick the same
    # user. Keep a deterministic hash fallback for non-date callers/tests.
    seed_date = rotation_seed.rsplit(":", 1)[-1]
    try:
        rotation_value = date.fromisoformat(seed_date).toordinal()
    except ValueError:
        rotation_value = int(stable_hash(rotation_seed)[:8], 16)
    offset = rotation_value % len(user_ids)
    user_ids = [*user_ids[offset:], *user_ids[:offset]]
    rotated_entries: dict[int, list[tuple[str, _T]]] = {}
    for user_id in user_ids:
        entries = entries_by_user[user_id]
        entry_offset = rotation_value % len(entries)
        rotated_entries[user_id] = [
            *entries[entry_offset:],
            *entries[:entry_offset],
        ]
    positions = {user_id: 0 for user_id in user_ids}
    selected: dict[str, _T] = {}
    while len(selected) < limit:
        progressed = False
        for user_id in user_ids:
            entries = rotated_entries[user_id]
            while positions[user_id] < len(entries):
                key, value = entries[positions[user_id]]
                positions[user_id] += 1
                if not key or key in selected:
                    continue
                selected[key] = value
                progressed = True
                break
            if len(selected) >= limit:
                break
        if not progressed:
            break
    return selected


async def _run_personal_editions(
    settings: AppSettings,
    topics: TopicsConfig,
    *,
    seen_keys: set[str],
    public_records: list[SourceRecord],
    public_candidates: list[CandidateItem],
    global_items: list[CandidateItem],
    public_source_urls: set[str],
    since_delta: timedelta,
    report_date_str: str,
    base_run_id: str | None = None,
    public_source_evidence: dict[str, SourceFetchEvidence] | None = None,
    run_ai: bool,
    on_progress: Callable[[str], None] | None = None,
) -> None:
    """Materialize one complete, independently selected edition per user.

    Personal URLs are fetched once for their global canonical union. Equivalent
    saved searches are also executed once and then fanned out to subscribers.
    Failures remain isolated from the shared publication.
    """

    def _progress(message: str) -> None:
        if on_progress is not None:
            on_progress(message)

    try:
        db = settings.local_web_db_path
        notification_now = utc_now()
        now_iso = notification_now.isoformat()
        await localdb.mark_user_sources_expired(db, now_iso=now_iso)
        await localdb.mark_interest_subscriptions_expired(db, now_iso=now_iso)
        users = await localdb.list_users(db)
        if not users:
            return

        # Explicit URL subscriptions: one fetch task per canonical URL, no
        # matter how many users subscribe to it. Shared configured URLs reuse
        # the records already collected by the global pass.
        source_rows = await localdb.list_active_user_sources(db, now_iso=now_iso)
        source_rows_by_user: dict[int, list[dict[str, object]]] = defaultdict(list)
        source_fetch_entries: dict[int, list[tuple[str, RssSource]]] = defaultdict(list)
        for raw_row in source_rows:
            row = dict(raw_row)
            user_id = int(row["user_id"])
            if len(source_rows_by_user[user_id]) >= settings.personal_sources_per_user:
                continue
            key = canonicalize_source_url(
                str(row.get("url") or row.get("canonical_url") or "")
            )
            if not key:
                continue
            source_rows_by_user[user_id].append(row)
            if key not in public_source_urls:
                source_fetch_entries[user_id].append(
                    (
                        key,
                        RssSource(
                            # Feed identity stays in per-user provenance only. A
                            # shared article may arrive through different private
                            # feeds, so even a feed hostname would leak across users.
                            name="Personal source",
                            # Canonical identity and fetch URL are deliberately
                            # separate; some servers distinguish /feed from /feed/.
                            url=str(row.get("url") or key),
                            source_type=str(row.get("source_type") or "rss"),
                            language=str(row.get("language") or "en"),
                            weight=row.get("weight"),
                            untrusted=True,
                        ),
                    )
                )

        unique_sources = _fair_unique_union(
            source_fetch_entries,
            limit=settings.personal_global_source_limit,
            rotation_seed=f"source:{report_date_str}",
        )

        personal_fetch = FetchResult()
        # ``since_delta`` is primarily a recommendation candidate window and
        # can be configured as low as one hour.  URL-source notices need the
        # whole previous local calendar day, so widen this fetch just enough to
        # cover that boundary.  This is recalculated here because the public AI
        # pipeline may have been running for hours before personal sources begin.
        source_fetch_reference = utc_now()
        notification_window = previous_local_day_window(
            source_fetch_reference,
            timezone_name=settings.mailbox_timezone,
        )
        notification_lookback = (
            source_fetch_reference.astimezone(UTC) - notification_window.start
        )
        personal_source_since_delta = max(
            since_delta,
            # The fetcher records its exact cutoff, and the notifier verifies it.
            # A small transport/scheduling margin makes ordinary calls complete
            # while retaining a conservative skip if an unusual delay exceeds it.
            notification_lookback + timedelta(seconds=5),
        )
        if unique_sources:
            try:
                personal_fetch = await fetch_configured_sources(
                    list(unique_sources.values()),
                    since_delta=personal_source_since_delta,
                    per_rss_limit=max(10, settings.personal_daily_limit),
                    # User-submitted URLs use direct egress so the validated
                    # public IP can be pinned to the actual TCP connection.
                    proxy=None,
                    timeout=settings.fetch_timeout,
                    use_environment_proxy=False,
                )
            except Exception as exc:  # noqa: BLE001 - shared report must survive
                logger.warning(
                    "personal source union fetch failed: %s", type(exc).__name__
                )

        records_by_source: dict[str, list[SourceRecord]] = defaultdict(list)
        for record in [*public_records, *personal_fetch.records]:
            key = _record_source_key(record)
            if key:
                records_by_source[key].append(record)

        # A no-update message requires positive evidence that this exact source
        # was attempted successfully.  Public configured sources reuse their
        # main-pass status; private sources use the bounded union status.  Rows
        # outside either budget and error stats have no qualifying evidence.
        attempted_sources = {
            **dict(public_source_evidence or {}),
            **configured_source_evidence(personal_fetch),
        }
        # Subscription state can change while external sources are in flight.
        # Deliver only to rows that existed in the start snapshot and are still
        # active now; this excludes both mid-fetch removals/expiry and brand-new
        # subscriptions that were never part of this run's fetch plan.
        initial_source_row_ids = {int(row["id"]) for row in source_rows}
        delivery_now = utc_now()
        current_source_rows = [
            row
            for row in await localdb.list_active_user_sources(
                db, now_iso=delivery_now.isoformat()
            )
            if int(row["id"]) in initial_source_row_ids
        ]
        notice_result = await notify_sources_without_updates(
            db,
            current_source_rows,
            records=[*public_records, *personal_fetch.records],
            attempted_sources=attempted_sources,
            now=delivery_now,
            timezone_name=settings.mailbox_timezone,
        )
        if notice_result.created or notice_result.existing:
            _progress(
                f"订阅源无更新通知：新增 {notice_result.created} 封，"
                f"幂等复用 {notice_result.existing} 封"
            )

        # Persistent natural-language subscriptions. General directions are
        # matched against the changing source union; academic/venue plans also
        # issue one de-duplicated query to each supported scholarly API.
        interest_rows = await localdb.list_active_interest_subscriptions(
            db, now_iso=now_iso
        )
        interests_by_user: dict[int, list[tuple[dict[str, object], InterestSpec]]] = (
            defaultdict(list)
        )
        interest_fetch_entries: dict[
            int, list[tuple[str, InterestSpec]]
        ] = defaultdict(list)
        for raw_row in interest_rows:
            row = dict(raw_row)
            spec = _interest_spec_from_row(row)
            if not (spec.query or spec.include_terms or spec.topic_ids or spec.venue):
                continue
            user_id = int(row["user_id"])
            if (
                len(interests_by_user[user_id])
                >= settings.personal_queries_per_user
            ):
                continue
            query_hash = str(row.get("query_hash") or spec.query_hash)
            interests_by_user[user_id].append((row, spec))
            interest_fetch_entries[user_id].append((query_hash, spec))

        unique_interests = _fair_unique_union(
            interest_fetch_entries,
            limit=settings.personal_global_query_limit,
            rotation_seed=f"query:{report_date_str}",
        )

        query_semaphore = asyncio.Semaphore(settings.personal_query_concurrency)

        async def fetch_saved_query(
            query_hash: str, spec: InterestSpec
        ) -> tuple[str, list[SourceRecord]]:
            is_academic = spec.academic is True or bool(spec.venue)
            query = build_search_query(spec, include_exclusions=is_academic)
            if not query:
                return query_hash, []
            async with query_semaphore:
                try:
                    if is_academic:
                        result = await fetch_academic_query(
                            query,
                            since_delta=since_delta,
                            per_source_limit=settings.personal_query_limit,
                            proxy=settings.http_proxy,
                            contact_email=settings.contact_email,
                            semantic_scholar_api_key=settings.semantic_scholar_api_key,
                            timeout=settings.fetch_timeout,
                        )
                    else:
                        web_search_key = settings.openai_web_search_api_key
                        if web_search_key is None and settings.openai_base_url is None:
                            web_search_key = settings.openai_api_key
                        result = await fetch_general_query(
                            query,
                            since_delta=since_delta,
                            per_source_limit=settings.personal_query_limit,
                            provider=settings.general_search_provider,
                            brave_api_key=settings.brave_search_api_key,
                            openai_api_key=web_search_key,
                            openai_model=settings.openai_web_search_model,
                            proxy=settings.http_proxy,
                            timeout=settings.fetch_timeout,
                        )
                    return query_hash, result.records
                except Exception as exc:  # noqa: BLE001 - isolate each query
                    logger.warning(
                        "personal query %s failed: %s", query_hash, type(exc).__name__
                    )
                    return query_hash, []

        query_records = dict(
            await asyncio.gather(
                *(
                    fetch_saved_query(query_hash, spec)
                    for query_hash, spec in unique_interests.items()
                )
            )
        )

        global_ids = {item.id for item in global_items}
        selections: dict[int, list] = {}
        extras_by_id: dict[str, CandidateItem] = {}
        extras_by_user: dict[int, list[tuple[str, CandidateItem]]] = defaultdict(list)
        for user in users:
            user_id = int(user["id"])
            try:
                own_source_records: list[SourceRecord] = []
                explicit_candidates: list[EditionCandidate] = []
                for row in source_rows_by_user.get(user_id, []):
                    key = canonicalize_source_url(
                        str(row.get("url") or row.get("canonical_url") or "")
                    )
                    source_records = records_by_source.get(key, [])
                    if key not in public_source_urls:
                        source_records = [
                            _scope_private_source_record(record, key)
                            for record in source_records
                        ]
                    own_source_records.extend(source_records)
                    source_name = str(row.get("name") or key)
                    # 同一文章可能由多个源收录。逐订阅建立 provenance，避免
                    # 全局按文章 URL 反查时把另一位用户的源名称串进推荐理由。
                    for item in score_explicit_records(
                        source_records, topics.topics, seen_keys
                    ):
                        # Configured public sources share the global identity;
                        # only user-supplied sources need the private scope.
                        if key not in public_source_urls:
                            item = _namespace_private_candidate(item, key)
                        explicit_candidates.append(
                            EditionCandidate(
                                item=item,
                                origin="source",
                                explicit_score=1.0,
                                reasons=[f"来自你订阅的信息源：{source_name}"],
                                subscription_key=f"source:{key}",
                            )
                        )

                for row, spec in interests_by_user.get(user_id, []):
                    query_hash = str(row.get("query_hash") or spec.query_hash)

                    def add_interest_record(
                        record: SourceRecord, *, provider_evidence: bool
                    ) -> None:
                        match = match_interest(spec, record, explicit_subscription=True)
                        if match.excluded or match.filter_mismatch:
                            return
                        if match.score <= 0 and not provider_evidence:
                            return
                        match_score = max(match.score, 0.45 if provider_evidence else 0.0)
                        match_reasons = list(match.reasons)
                        if provider_evidence and match.score <= 0:
                            match_reasons.append("外部检索服务判定相关")
                        explicit_candidates.append(
                            EditionCandidate(
                                item=score_explicit_record(record, topics.topics, seen_keys),
                                origin="interest",
                                explicit_score=match_score,
                                reasons=[
                                    f"命中你的保存检索："
                                    f"{row.get('name') or spec.query}",
                                    *match_reasons,
                                ],
                                subscription_key=f"interest:{query_hash}",
                            )
                        )

                    for record in dedupe_source_records(
                        [*public_records, *own_source_records]
                    ):
                        add_interest_record(record, provider_evidence=False)
                    # Results returned specifically for this saved query are
                    # bounded provider evidence even when a terse title omits
                    # the user's literal keywords. Hard negative and structured
                    # mismatch filters above still take precedence.
                    for record in dedupe_source_records(
                        query_records.get(query_hash, [])
                    ):
                        add_interest_record(record, provider_evidence=True)
                    # Candidate objects may already contain richer analyst/editor
                    # output than the corresponding raw records, so merge them too.
                    for item in public_candidates:
                        match = match_interest(spec, item, explicit_subscription=True)
                        if match.excluded or match.filter_mismatch or match.score <= 0:
                            continue
                        explicit_candidates.append(
                            EditionCandidate(
                                item=item,
                                origin="interest",
                                explicit_score=match.score,
                                reasons=[
                                    f"命中你的保存检索："
                                    f"{row.get('name') or spec.query}",
                                    *match.reasons,
                                ],
                                subscription_key=f"interest:{query_hash}",
                            )
                        )

                weights = {
                    weight_row["topic_id"]: weight_row["weight"]
                    for weight_row in await localdb.list_user_topic_weights(db, user_id)
                }
                feedback_count = await localdb.count_user_feedback(db, user_id)
                explicit_evidence = await localdb.count_explicit_interest_evidence(
                    db, user_id, now_iso=now_iso
                )
                user_specs = [
                    spec for _, spec in interests_by_user.get(user_id, [])
                ]

                def allowed(item: CandidateItem) -> bool:
                    # Explicit "不要/排除" clauses are hard constraints for
                    # the whole personal edition, not merely for query results.
                    return not any(is_excluded(spec, item) for spec in user_specs)

                selected = select_personal_edition(
                    global_items=[item for item in global_items if allowed(item)],
                    public_candidates=[
                        item for item in public_candidates if allowed(item)
                    ],
                    explicit_candidates=[
                        candidate
                        for candidate in explicit_candidates
                        if allowed(candidate.item)
                    ],
                    topic_weights=weights,
                    feedback_count=feedback_count,
                    explicit_evidence_count=explicit_evidence,
                    limit=settings.personal_daily_limit,
                    core_slots=settings.personal_core_slots,
                    explicit_slots=settings.personal_explicit_slots,
                    explore_slots=settings.personal_explore_slots,
                    seed=f"{user_id}:{report_date_str}",
                )
                selections[user_id] = selected
                for selected_item in selected:
                    if selected_item.item.id not in global_ids:
                        canonical_extra = extras_by_id.setdefault(
                            selected_item.item.id, selected_item.item
                        )
                        extras_by_user[user_id].append(
                            (selected_item.item.id, canonical_extra)
                        )
            except Exception as exc:  # noqa: BLE001 - one user cannot block others
                logger.warning(
                    "personal edition selection failed for user %s: %s",
                    user_id,
                    type(exc).__name__,
                )

        # Bound the all-user analyst cost independently of account count. The
        # fair union rotates the starting user by date and de-duplicates shared
        # items; entries outside this budget remain raw candidates below.
        analysis_extras = _fair_unique_union(
            extras_by_user,
            limit=settings.personal_global_analysis_limit,
            rotation_seed=f"analysis:{report_date_str}",
        )
        # Analyze each budgeted non-global selection once, then share the result
        # among all eligible users. Personal items intentionally skip writer/reviewer.
        if run_ai and analysis_extras:
            try:
                await OpenAINewsOrchestrator(settings, topics).analyze_items(
                    list(analysis_extras.values()), on_progress=_progress
                )
            except Exception as exc:  # noqa: BLE001 - keep raw selected items
                logger.warning(
                    "personal union analyst pass failed: %s", type(exc).__name__
                )
        if extras_by_id:
            await save_items(settings.database_path, list(extras_by_id.values()))

        analyzed_by_id = {**{item.id: item for item in global_items}, **extras_by_id}
        processed_users = 0
        total_items = 0
        for user_id, selected in selections.items():
            try:
                rows = []
                for rank, selected_item in enumerate(selected):
                    item = analyzed_by_id.get(selected_item.item.id, selected_item.item)
                    rows.append(
                        localdb.item_row_from_candidate(item)
                        | {
                            "rank": rank,
                            "origin": selected_item.origin,
                            "personalization_reasons": selected_item.reasons,
                        }
                    )
                await localdb.replace_user_edition_items(
                    db,
                    report_date_str,
                    user_id,
                    rows,
                    complete=True,
                    base_run_id=base_run_id,
                )
                processed_users += 1
                total_items += len(rows)
            except Exception as exc:  # noqa: BLE001 - persistence is per-user
                logger.warning(
                    "personal edition write failed for user %s: %s",
                    user_id,
                    type(exc).__name__,
                )
        _progress(
            f"完整个人日报生成：{processed_users}/{len(users)} 位用户，"
            f"共 {total_items} 条；个人源并集 {len(unique_sources)} 个，"
            f"去重检索 {len(unique_interests)} 个"
        )
    except Exception as exc:  # noqa: BLE001 - personal channel never blocks shared run
        logger.warning("personal edition channel failed: %s", type(exc).__name__)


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
    # TUN fake-IP handling is a runtime network policy, not a dotenv parsing
    # side effect. Apply it explicitly at the workflow boundary.
    configure_allowed_special_networks(settings.tun_fake_ip_cidrs)

    def _progress(message: str) -> None:
        if on_progress is not None:
            on_progress(message)

    since_delta = parse_duration(since)
    workflow_started_at = utc_now()
    mailbox_window = previous_local_day_window(
        workflow_started_at,
        timezone_name=settings.mailbox_timezone,
    )
    mailbox_lookback = (
        workflow_started_at.astimezone(UTC)
        - mailbox_window.start
        + timedelta(minutes=5)
    )
    personal_since_delta = max(
        since_delta,
        timedelta(hours=settings.personal_candidate_lookback_hours),
        mailbox_lookback,
    )
    _progress("初始化本地数据库…")
    await init_db(settings.database_path)
    seen_keys = await load_seen_keys(settings.database_path)
    _progress(f"加载历史去重键 {len(seen_keys)} 条")

    metadata: dict[str, object] = {
        "seen_keys_loaded": len(seen_keys),
        "personal_candidate_lookback_hours": round(
            personal_since_delta.total_seconds() / 3600,
            2,
        ),
    }
    personal_public_records: list[SourceRecord]
    public_source_evidence: dict[str, SourceFetchEvidence] = {}

    if dry_run:
        records = sample_records()
        personal_public_records = records
        _progress(f"dry-run:使用样例数据 {len(records)} 条")
    else:
        collection_started_at = utc_now()
        _progress(
            f"抓取信源中(公共窗口 {since}，个人候选窗口 "
            f"{personal_since_delta.total_seconds() / 3600:g}h，"
            f"{len(sources.active)} 个启用源并行)…"
        )
        fetch_result = await fetch_all_sources(
            topics.topics,
            sources.active,
            # 公共源只抓一次宽池，随后在内存中切出公共版原窗口，避免为
            # 个人推荐重复请求 RSS 和学术 API。
            since_delta=personal_since_delta,
            # Semantic Scholar caps one search response at 100 results.
            per_topic_limit=min(100, max(10, limit, settings.triage_cap)),
            proxy=settings.http_proxy,
            contact_email=settings.contact_email,
            semantic_scholar_api_key=settings.semantic_scholar_api_key,
            timeout=settings.fetch_timeout,
        )
        public_source_evidence = configured_source_evidence(fetch_result)
        personal_cutoff = collection_started_at - personal_since_delta
        public_cutoff = collection_started_at - since_delta
        personal_public_records = [
            record
            for record in fetch_result.records
            if record.published_at >= personal_cutoff
        ]
        records = [
            record
            for record in personal_public_records
            if record.published_at >= public_cutoff
        ]
        metadata["personal_candidate_records_collected"] = len(
            personal_public_records
        )
        metadata.update(_summarize_sources(fetch_result, records=records))
        failed = fetch_result.failed_sources
        _progress(
            f"抓取完成:{len(records)} 条公共窗口记录、"
            f"{len(personal_public_records)} 条个人候选记录，"
            f"来源 {fetch_result.ok_sources} 成功"
            + (f",{len(failed)} 失败({', '.join(s.name for s in failed[:4])}…)" if failed else "")
        )
        try:
            _enforce_publication_gate(
                FetchResult(records=records, stats=fetch_result.stats),
                settings,
            )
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

        # ``--no-ai`` still deserves the same visual metadata. Only final
        # selected items that lack an RSS/API thumbnail are fetched, once,
        # with a short timeout; individual network failures remain non-fatal.
        if not dry_run:
            missing_images = [item for item in items if not item.image_url]
            if missing_images:
                _progress(f"补充 {len(missing_images)} 条入选内容的远程配图…")
                try:
                    enriched_ids = await enrich_images(
                        missing_images,
                        proxy=settings.http_proxy,
                        timeout=min(float(settings.enrich_timeout), 15.0),
                    )
                    metadata["images_enriched"] = len(enriched_ids)
                    _progress(
                        f"配图补充完成 {len(enriched_ids)}/{len(missing_images)} 条"
                    )
                except Exception as exc:  # noqa: BLE001 - images never block publication
                    logger.info("image-only enrichment skipped: %s", type(exc).__name__)
                    metadata["images_enriched"] = 0
                    _progress("配图补充跳过（网络不可用，不影响发布）")

    if run_ai and settings.web_explore_slots > 0:
        explore_items = pick_explore_items(
            explore_pool, items, slots=settings.web_explore_slots
        )
        if explore_items:
            items = fit_explore_within_limit(items, explore_items, limit=limit)
            metadata["explore_items"] = len(explore_items)
            metadata["items_selected"] = len(items)
            _progress(f"纳入 {len(explore_items)} 条探索位条目（日报总量不超过 {limit}）")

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
        and run.metadata.get("localdb") == "synced"
        and settings.personal_daily_limit > 0
    ):
        # 个人画像补位也必须来自完整的宽窗口公共池；仅放宽个人 URL 和
        # 保存检索会让普通公共候选仍停留在公共日报的较短窗口。
        personal_public_candidates = score_and_dedupe(
            personal_public_records,
            topics.topics,
            seen_keys,
            limit=settings.triage_cap,
            soft=run_ai,
            max_arxiv_ratio=settings.max_arxiv_ratio,
        )
        # 为所有用户物化完整个人日报：公共抓取结果直接复用，个人 URL
        # 与保存检索分别求并集去重后 fan-out；失败不影响全局日报。
        await _run_personal_editions(
            settings,
            topics,
            seen_keys=seen_keys,
            public_records=personal_public_records,
            public_candidates=personal_public_candidates,
            global_items=items,
            public_source_urls={
                canonicalize_source_url(source.url) for source in sources.active
            },
            since_delta=personal_since_delta,
            report_date_str=report_date(run),
            base_run_id=run.id,
            public_source_evidence=public_source_evidence,
            run_ai=run_ai,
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

    if not dry_run and run_ai:
        # 反馈闭环维护：按需用 LLM 刷新用户画像文本。后台批处理，
        # 失败仅记日志不阻断；--no-ai 同样不会外发反馈标题。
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
