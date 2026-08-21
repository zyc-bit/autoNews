"""Admin monitoring and user-management panel: auth and payload assembly.

The panel (``/admin``) is an operator view over the same SQLite business
database that backs the public site. Its management writes are registration
review, announcements, avatar/user moderation, and permanent discussion-thread
deletion; monitoring, configuration, and source-request views remain read-only.
The panel is **disabled unless**
``AUTO_NEWS_ADMIN_TOKEN`` is set in the project root ``.env``. When the token
is unset, ``webapi`` answers every ``/api/admin/*`` path with 404 so the
feature's existence is not observable.

The configured shared secret remains the feature gate and recovery credential.
Operators may authenticate either with its short-lived ``autonews_admin``
cookie or with a user account explicitly marked as an administrator. Ordinary
accounts use personal passwords. Administrator user tokens are still rotated
on promotion, and a legacy administrator without a password needs an existing
user session or the shared recovery session before setting one.
The shared-secret cookie stores a ``sha256`` digest (see :func:`session_value`),
so the plaintext token never rides in a cookie and the check stays stateless
across restarts and workers.

Unlike the rest of the JSON API, this module builds its **camelCase payloads
directly** rather than returning snake_case rows for ``webapi`` to serialize.
The panel contract is large and deeply nested, so keeping it in one place next
to the queries that feed it makes it easier to keep in sync with
``web/lib/admin/adminApi.ts``.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import secrets
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import orjson

from autonews.db import localdb
from autonews.agents import personalize
from autonews.pipeline import storage
from autonews.core.settings import AppSettings

logger = logging.getLogger(__name__)

COOKIE_NAME = "autonews_admin"
# 面板会话有意比普通用户 cookie（90 天）短得多：这是一个共享口令派生的
# 长期有效凭据，缩短窗口以限制 cookie 泄露的影响面。
COOKIE_MAX_AGE_SECONDS = 12 * 3600

# 失败节流：同一来源 IP 连续失败达 FAILURE_THRESHOLD 次后开始退避，
# 每多失败一次翻倍，上限 FAILURE_BACKOFF_CAP_SECONDS。成功即清零。
FAILURE_THRESHOLD = 5
FAILURE_BACKOFF_BASE_SECONDS = 5.0
FAILURE_BACKOFF_CAP_SECONDS = 300.0

# 日报新鲜度阈值（小时）：管线每天 UTC 00:01 出一版，26h 内算正常，
# 26–50h 之间算滞后，超过则视为缺失。
FRESH_MAX_AGE_HOURS = 26.0
STALE_MAX_AGE_HOURS = 50.0

# 单用户下钻的列表长度上限。
USER_FEEDBACK_LIMIT = 30
USER_COMMENT_LIMIT = 30
USER_FAVORITE_LIMIT = 30

# run metadata 里体积大且面板不需要的键（正文、全量 id、主题名映射）。
_METADATA_BULK_KEYS = frozenset(
    {"brief_zh", "selected_item_ids", "topic_names", "source_health"}
)

# 已被 _run_payload 显式建模的 metadata 键。面板会把两个集合之外的键名
# 放进 ``extraKeys``，这样管线新增元数据时不会静默消失在面板之外。
_METADATA_MODELLED_KEYS = frozenset(
    {
        "arxiv_items_backfilled",
        "arxiv_items_selected",
        "arxiv_ratio",
        "explore_items",
        "items_selected",
        "localdb",
        "localdb_error",
        "max_arxiv_ratio_target",
        "records_by_type",
        "records_collected",
        "risk_flags",
        "seen_keys_loaded",
        "sources_empty",
        "sources_failed",
        "sources_ok",
        "sources_total",
        "stage_stats",
        "themes",
    }
)


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------


def session_value(token: str) -> str:
    """Return the cookie value for ``token``.

    Domain-separated so the digest is meaningless outside this cookie, and a
    digest rather than the token itself so a captured cookie does not hand
    over the configured secret verbatim.
    """

    return hashlib.sha256(f"autonews-admin-v1:{token}".encode()).hexdigest()


def verify_token(configured: str, provided: str) -> bool:
    """Constant-time comparison of a submitted password against the config.

    Compared as UTF-8 bytes rather than ``str``: ``secrets.compare_digest``
    raises ``TypeError`` on non-ASCII strings, and both the configured
    password and a submitted one may legitimately contain non-ASCII
    characters — which must answer 401, not crash the request.
    """

    return secrets.compare_digest(configured.encode(), provided.encode())


def verify_session(configured: str, cookie_value: str) -> bool:
    """Constant-time check that ``cookie_value`` derives from ``configured``.

    Bytes for the same reason as :func:`verify_token`: a forged cookie can
    carry any character the HTTP header decoder produces.
    """

    return secrets.compare_digest(
        session_value(configured).encode(), cookie_value.encode()
    )


class FailureTracker:
    """In-memory, per-client backoff against password guessing.

    Process-local by design: the panel is a single shared secret on an
    intranet deployment, so a persisted counter would add a write path (and a
    lockout-by-proxy denial of service) for very little gain. Restarting the
    server clears the counters, which is acceptable — the exponential backoff
    exists to make online enumeration impractical, not to lock accounts.
    """

    def __init__(self) -> None:
        self._failures: dict[str, tuple[int, float]] = {}

    def retry_after(self, client: str) -> float:
        """Seconds the client must wait, or 0.0 when it may try now."""

        entry = self._failures.get(client)
        if entry is None:
            return 0.0
        _, blocked_until = entry
        return max(0.0, blocked_until - time.monotonic())

    def record_failure(self, client: str) -> float:
        """Count one failure and return the resulting backoff in seconds."""

        count = self._failures.get(client, (0, 0.0))[0] + 1
        if count < FAILURE_THRESHOLD:
            self._failures[client] = (count, 0.0)
            return 0.0
        exponent = count - FAILURE_THRESHOLD
        delay = min(
            FAILURE_BACKOFF_BASE_SECONDS * (2**exponent), FAILURE_BACKOFF_CAP_SECONDS
        )
        self._failures[client] = (count, time.monotonic() + delay)
        return delay

    def record_success(self, client: str) -> None:
        self._failures.pop(client, None)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _age_hours(value: str | None, *, now: datetime) -> float | None:
    parsed = _parse_iso(value)
    if parsed is None:
        return None
    return round((now - parsed).total_seconds() / 3600, 2)


def _file_state(path: Path) -> dict[str, Any]:
    """Size/mtime of one file, tolerating a missing path."""

    try:
        stat = path.stat()
    except OSError:
        return {"path": str(path), "present": False, "sizeBytes": None, "modifiedAt": None}
    return {
        "path": str(path),
        "present": True,
        "sizeBytes": stat.st_size,
        "modifiedAt": datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(),
    }


def _int_or_none(value: Any) -> int | None:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _float_or_none(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _string_list(value: Any) -> list[str]:
    return [str(entry) for entry in value] if isinstance(value, list) else []


# ---------------------------------------------------------------------------
# Local database status from the on-disk report JSON
# ---------------------------------------------------------------------------
#
# The SQLite metadata copy cannot carry the outcome of its own write: workflow
# constructs that row before it knows whether the transaction succeeded. The
# final report JSON is written afterwards, so the panel reads the localdb
# status from there and merges it with the run stored in the business database.
#
# Results are cached per (mtime, size): report artifacts are immutable once
# written, so the cache essentially always hits after the first read.

_SYNC_STATUS_KEYS = {
    "localdb": "localdb",
}
_SYNC_ERROR_KEYS = {
    "localdb_error": "localdb",
}
# 单个报告 JSON 的读取上限，避免异常大的文件拖垮面板请求。
MAX_REPORT_JSON_BYTES = 32 * 1024 * 1024
# 缓存条数上限；超过则整体丢弃重建（按日期为键，正常部署远达不到）。
_SYNC_CACHE_MAX_ENTRIES = 512
_sync_cache: dict[tuple[str, str], tuple[tuple[float, int], dict[str, Any]]] = {}


def _read_report_sync(output_dir: Path, date: str) -> dict[str, Any] | None:
    """Sink status for one day from its report JSON, or None if unreadable."""

    try:
        path = storage.resolve_run_json_path(output_dir, date)
        stat = path.stat()
    except (OSError, ValueError, orjson.JSONDecodeError):
        return None
    if stat.st_size > MAX_REPORT_JSON_BYTES:
        logger.warning("skipping oversized report JSON for admin panel: %s", path)
        return None

    cache_key = (str(output_dir), date)
    fingerprint = (stat.st_mtime, stat.st_size)
    cached = _sync_cache.get(cache_key)
    if cached is not None and cached[0] == fingerprint:
        return cached[1]

    try:
        payload = orjson.loads(path.read_bytes())
    except (OSError, orjson.JSONDecodeError):
        return None
    metadata = payload.get("metadata") if isinstance(payload, dict) else None
    if not isinstance(metadata, dict):
        return None

    status: dict[str, Any] = {
        field: metadata[key]
        for key, field in _SYNC_STATUS_KEYS.items()
        if metadata.get(key) is not None
    }
    status["errors"] = {
        field: str(metadata[key])
        for key, field in _SYNC_ERROR_KEYS.items()
        if metadata.get(key) is not None
    }
    if len(_sync_cache) >= _SYNC_CACHE_MAX_ENTRIES:
        _sync_cache.clear()
    _sync_cache[cache_key] = (fingerprint, status)
    return status


def _read_report_sync_batch(
    output_dir: Path, dates: list[str]
) -> dict[str, dict[str, Any] | None]:
    """Blocking batch read, meant to be dispatched via ``asyncio.to_thread``."""

    return {date: _read_report_sync(output_dir, date) for date in dates}


# ---------------------------------------------------------------------------
# Overview
# ---------------------------------------------------------------------------


def _run_payload(
    row: dict[str, Any], report_sync: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Flatten one ``runs`` row plus its metadata into panel fields.

    ``report_sync`` supplies the sink outcome from the on-disk report JSON;
    values already present in the SQLite metadata copy win, so if the pipeline
    ever starts persisting them the panel picks them up without a change here.
    """

    metadata = row.get("metadata") or {}
    stage_stats = metadata.get("stage_stats")
    sync: dict[str, Any] = {
        field: metadata.get(key) for key, field in _SYNC_STATUS_KEYS.items()
    }
    errors = {
        field: str(metadata[key])
        for key, field in _SYNC_ERROR_KEYS.items()
        if metadata.get(key) is not None
    }
    if report_sync is not None:
        for field, value in report_sync.items():
            if field == "errors":
                continue
            if sync.get(field) is None:
                sync[field] = value
        for field, message in report_sync.get("errors", {}).items():
            errors.setdefault(field, message)
    sync["fromReportJson"] = report_sync is not None

    return {
        "reportDate": row["report_date"],
        "runId": row["run_id"],
        "generatedAt": row["generated_at"],
        "editionItems": int(row["edition_items"] or 0),
        "markdownLength": int(row["markdown_length"] or 0),
        "briefLength": int(row["brief_length"] or 0),
        "itemsSelected": _int_or_none(metadata.get("items_selected")),
        "recordsCollected": _int_or_none(metadata.get("records_collected")),
        "exploreItems": _int_or_none(metadata.get("explore_items")),
        "arxivRatio": _float_or_none(metadata.get("arxiv_ratio")),
        "maxArxivRatioTarget": _float_or_none(metadata.get("max_arxiv_ratio_target")),
        "sourcesTotal": _int_or_none(metadata.get("sources_total")),
        "sourcesOk": _int_or_none(metadata.get("sources_ok")),
        "sourcesEmpty": _int_or_none(metadata.get("sources_empty")),
        "sourcesFailed": _string_list(metadata.get("sources_failed")),
        "recordsByType": metadata.get("records_by_type")
        if isinstance(metadata.get("records_by_type"), dict)
        else {},
        "themes": _string_list(metadata.get("themes")),
        "riskFlagCount": len(_string_list(metadata.get("risk_flags"))),
        "seenKeysLoaded": _int_or_none(metadata.get("seen_keys_loaded")),
        "stageStats": stage_stats if isinstance(stage_stats, dict) else {},
        "sync": sync,
        "errors": errors,
        # 管线新增的元数据键在这里露头，避免面板对新字段完全无感。
        "extraKeys": sorted(
            key
            for key in metadata
            if key not in _METADATA_MODELLED_KEYS
            and key not in _METADATA_BULK_KEYS
            and not key.startswith("_")
        ),
    }


def _config_payload(settings: AppSettings) -> dict[str, Any]:
    """Non-secret configuration snapshot.

    Only booleans are reported for anything credential-shaped; no key, token,
    URL, or password value is ever included.
    """

    return {
        "openaiModel": settings.openai_model,
        "agentReasoningEffort": settings.agent_reasoning_effort,
        "agentConcurrency": settings.agent_concurrency,
        "agentMaxTokens": settings.agent_max_tokens,
        "triageCap": settings.triage_cap,
        "maxArxivRatio": settings.max_arxiv_ratio,
        "webExploreSlots": settings.web_explore_slots,
        "generalSearchProvider": settings.general_search_provider,
        "envPermissionPolicy": settings.env_permission_policy,
        "personal": {
            "dailyLimit": settings.personal_daily_limit,
            "candidateLookbackHours": settings.personal_candidate_lookback_hours,
            "coreSlots": settings.personal_core_slots,
            "explicitSlots": settings.personal_explicit_slots,
            "exploreSlots": settings.personal_explore_slots,
            "sourcesPerUser": settings.personal_sources_per_user,
            "queriesPerUser": settings.personal_queries_per_user,
            "queryLimit": settings.personal_query_limit,
            "queryConcurrency": settings.personal_query_concurrency,
            "globalSourceLimit": settings.personal_global_source_limit,
            "globalQueryLimit": settings.personal_global_query_limit,
            "globalAnalysisLimit": settings.personal_global_analysis_limit,
        },
        "configured": {
            "openaiKey": bool(settings.openai_api_key),
            "openaiBaseUrl": bool(settings.openai_base_url),
            "braveKey": bool(settings.brave_search_api_key),
            "openaiWebSearchKey": bool(settings.openai_web_search_api_key),
            "semanticScholarKey": bool(settings.semantic_scholar_api_key),
            "httpProxy": bool(settings.http_proxy),
            "contactEmail": bool(settings.contact_email),
        },
    }


def _freshness(age_hours: float | None) -> str:
    if age_hours is None:
        return "none"
    if age_hours <= FRESH_MAX_AGE_HOURS:
        return "fresh"
    if age_hours <= STALE_MAX_AGE_HOURS:
        return "stale"
    return "missing"


async def build_overview(settings: AppSettings, db_path: Path) -> dict[str, Any]:
    """Assemble the panel's site status, totals, trend, runs, and health."""

    now = datetime.now(UTC)
    totals = await localdb.admin_totals(
        db_path, analytics_timezone=settings.analytics_timezone
    )
    avatar_totals = await localdb.avatar_storage_totals(db_path)
    activity = await localdb.admin_daily_activity(
        db_path, analytics_timezone=settings.analytics_timezone
    )
    runs = await localdb.admin_list_runs(db_path)
    source_health = await personalize.build_source_health_digest(db_path)
    top_items = await localdb.admin_top_items(db_path)
    top_pages = await localdb.admin_top_pages(
        db_path, analytics_timezone=settings.analytics_timezone
    )
    comments = await localdb.admin_recent_comments(db_path)
    pending_requests = await localdb.admin_list_source_requests(
        db_path, status="pending"
    )

    report_sync = await asyncio.to_thread(
        _read_report_sync_batch,
        settings.output_dir,
        [row["report_date"] for row in runs],
    )
    run_payloads = [
        _run_payload(row, report_sync.get(row["report_date"])) for row in runs
    ]
    latest = run_payloads[0] if run_payloads else None
    age_hours = _age_hours(latest["generatedAt"], now=now) if latest else None
    analytics_today = now.astimezone(ZoneInfo(settings.analytics_timezone)).date()
    wal = db_path.with_name(f"{db_path.name}-wal")

    return {
        "site": {
            "serverTime": now.isoformat(),
            "analyticsTimezone": settings.analytics_timezone,
            "freshness": _freshness(age_hours),
            "latestRun": latest,
            "latestRunAgeHours": age_hours,
            "todayHasRun": bool(
                latest and latest["reportDate"] == analytics_today.isoformat()
            ),
            "missingDates": [
                entry["date"] for entry in activity if not entry["has_run"]
            ],
            "database": _file_state(db_path),
            "databaseWal": _file_state(wal),
            "staticBuild": _file_state(settings.web_static_dir / "index.html"),
        },
        "totals": {
            "users": totals["users"],
            # 头像占用：需求要求「防止占用服务器空间」，这两个数就是约束成立的证据。
            "avatars": avatar_totals["avatars"],
            "avatarBytes": avatar_totals["avatar_bytes"],
            "items": totals["items"],
            "runs": totals["runs"],
            "editionItems": totals["edition_items"],
            "userEditions": totals["user_editions"],
            "feedback": totals["feedback"],
            "feedbackBySignal": totals["feedback_by_signal"],
            "interactionEvents30d": totals["interaction_events_30d"],
            "interactionEventsByType30d": totals[
                "interaction_events_by_type_30d"
            ],
            "pageViews30d": totals["page_views_30d"],
            "uniqueVisitors30d": totals["unique_visitors_30d"],
            "sessions30d": totals["sessions_30d"],
            "registeredVisitors30d": totals["registered_visitors_30d"],
            "anonymousVisitors30d": totals["anonymous_visitors_30d"],
            "favorites": totals["favorites"],
            "comments": totals["comments"],
            "notifications": totals["notifications"],
            "topicWeights": totals["topic_weights"],
            "canonicalSources": totals["canonical_sources"],
            "userSourcesByStatus": totals["user_sources_by_status"],
            "interestsByStatus": totals["interests_by_status"],
            "sourceRequestsByStatus": totals["source_requests_by_status"],
        },
        "activity": [
            {
                "date": entry["date"],
                "hasRun": entry["has_run"],
                "runId": entry["run_id"],
                "editionItems": entry["edition_items"],
                "feedback": entry["feedback"],
                "activeUsers": entry["active_users"],
                "originalOpens": entry["original_opens"],
                "expands": entry["expands"],
                "comments": entry["comments"],
                "pageViews": entry["page_views"],
                "uniqueVisitors": entry["unique_visitors"],
                "sessions": entry["sessions"],
                "registeredVisitors": entry["registered_visitors"],
                "anonymousVisitors": entry["anonymous_visitors"],
                "personalEditions": entry["personal_editions"],
                "completePersonalEditions": entry["complete_personal_editions"],
            }
            for entry in activity
        ],
        "runs": run_payloads,
        "sourceHealth": [
            {
                "source": entry["source"],
                "likes": entry["likes"],
                "dislikes": entry["dislikes"],
                "users": entry["users"],
                "wilsonLower": entry["wilson_lower"],
                "hint": entry.get("hint"),
            }
            for entry in source_health
        ],
        "topItems": [
            {
                "id": row["id"],
                "title": row["title_zh"] or row["title"],
                "url": row["url"],
                "source": row["source"],
                "reportDate": row["report_date"],
                "totalScore": row["total_score"],
                "likes": row["likes"],
                "dislikes": row["dislikes"],
                "clicks": row["clicks"],
                "originalOpens30d": row["original_opens_30d"],
                "expands30d": row["expands_30d"],
                "favorites": row["favorites"],
                "comments": row["comments"],
            }
            for row in top_items
        ],
        "topPages30d": [
            {
                "path": row["path"],
                "pageViews": row["page_views"],
                "uniqueVisitors": row["unique_visitors"],
                "sessions": row["sessions"],
            }
            for row in top_pages
        ],
        "recentComments": [
            {
                "id": row["id"],
                "userId": row["user_id"],
                "nickname": row["nickname"],
                "itemId": row["item_id"],
                "itemTitle": row["title_zh"] or row["title"],
                "body": row["body"],
                "isReply": row["parent_id"] is not None,
                "createdAt": row["created_at"],
            }
            for row in comments
        ],
        "pendingSourceRequests": [
            {
                "id": row["id"],
                "userId": row["user_id"],
                "nickname": row["nickname"],
                "kind": row["kind"],
                "name": row["name"],
                "url": row["url"],
                "note": row["note"],
                "duration": row["duration"],
                "createdAt": row["created_at"],
            }
            for row in pending_requests
        ],
        "config": _config_payload(settings),
    }


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------


def _user_summary(row: dict[str, Any], *, now: datetime) -> dict[str, Any]:
    return {
        "id": row["id"],
        "nickname": row["nickname"],
        "isAdmin": bool(row["is_admin"]),
        "avatarVersion": row["avatar_version"],
        "createdAt": row["created_at"],
        "lastActiveAt": row["last_active_at"],
        "lastActiveAgeHours": _age_hours(row["last_active_at"], now=now),
        "pageViewCount30d": row["page_view_count_30d"],
        "sessionCount30d": row["session_count_30d"],
        "visitActiveDays30d": row["visit_active_days_30d"],
        "lastVisitedAt": row["last_visited_at"],
        "lastVisitAgeHours": _age_hours(row["last_visited_at"], now=now),
        "topPaths30d": [
            {"path": entry["path"], "pageViews": entry["page_views"]}
            for entry in row["top_paths_30d"]
        ],
        "hasProfile": row["has_profile"],
        "profileUpdatedAt": row["profile_updated_at"],
        "feedbackCount": row["feedback_count"],
        "likeCount": row["like_count"],
        "dislikeCount": row["dislike_count"],
        "clickCount": row["click_count"],
        "originalOpenCount30d": row["original_open_count_30d"],
        "expandCount30d": row["expand_count_30d"],
        "favoriteCount": row["favorite_count"],
        "commentCount": row["comment_count"],
        "sourceCount": row["source_count"],
        "interestCount": row["interest_count"],
        "sourceRequestCount": row["source_request_count"],
        "pendingSourceRequestCount": row["pending_source_request_count"],
        "topicWeightCount": row["topic_weight_count"],
        "latestEdition": (
            {
                "reportDate": row["latest_edition_date"],
                "itemCount": row["latest_edition_item_count"],
                "isComplete": row["latest_edition_complete"],
            }
            if row["latest_edition_date"]
            else None
        ),
    }


async def build_user_list(
    db_path: Path, *, analytics_timezone: str = "Asia/Shanghai"
) -> dict[str, Any]:
    now = datetime.now(UTC)
    rows = await localdb.admin_list_users(
        db_path, analytics_timezone=analytics_timezone
    )
    return {"users": [_user_summary(row, now=now) for row in rows]}


async def build_user_detail(
    db_path: Path,
    user_id: int,
    *,
    analytics_timezone: str = "Asia/Shanghai",
) -> dict[str, Any] | None:
    """Drill-down for one user, or None when the id is unknown."""

    user = await localdb.admin_get_user(db_path, user_id)
    if user is None:
        return None

    now = datetime.now(UTC)
    summaries = await localdb.admin_list_users(
        db_path, analytics_timezone=analytics_timezone
    )
    summary = next(
        (_user_summary(row, now=now) for row in summaries if row["id"] == user_id),
        None,
    )
    weights = await localdb.list_user_topic_weights(db_path, user_id)
    recent_feedback = await localdb.list_recent_feedback(
        db_path, user_id, limit=USER_FEEDBACK_LIMIT
    )
    sources = await localdb.list_user_sources(db_path, user_id)
    interests = await localdb.list_user_interest_subscriptions(db_path, user_id)
    requests = await localdb.list_user_source_requests(db_path, user_id)
    comments = await localdb.admin_user_comments(
        db_path, user_id, limit=USER_COMMENT_LIMIT
    )
    favorites = await localdb.list_favorite_items(db_path, user_id)
    editions = await localdb.admin_user_edition_history(db_path, user_id)
    login_history = await localdb.list_user_login_history(db_path, user_id)
    visits = await localdb.admin_user_visit_detail(
        db_path, user_id, analytics_timezone=analytics_timezone
    )

    return {
        "user": summary,
        "profileText": user["profile_text"],
        "profileFeedbackCursor": user["profile_feedback_cursor"],
        "loginHistory": [
            {
                "id": row["id"],
                "ipAddress": row["ip_address"],
                "loggedInAt": row["logged_in_at"],
            }
            for row in login_history
        ],
        "firstVisitedAt": visits["first_visited_at"],
        "lastVisitedAt": visits["last_visited_at"],
        "topPath": (
            {
                "path": visits["top_path"]["path"],
                "pageViews": visits["top_path"]["page_views"],
            }
            if visits["top_path"]
            else None
        ),
        "visitHistory": [
            {
                "date": row["analytics_date"],
                "pageViews": row["page_views"],
                "sessions": row["sessions"],
            }
            for row in visits["visit_history"]
        ],
        "topicWeights": [
            {
                "topicId": row["topic_id"],
                "weight": row["weight"],
                "n": row["n"],
                "updatedAt": row["updated_at"],
            }
            for row in weights
        ],
        "recentFeedback": [
            {
                "itemId": row["item_id"],
                "title": row["title"],
                "signal": row["signal"],
                "topicIds": row["topic_ids"],
                "createdAt": row["created_at"],
            }
            for row in recent_feedback
        ],
        "sources": [
            {
                "id": row["id"],
                "name": row["name"],
                "url": row["url"],
                "sourceType": row["source_type"],
                "language": row["language"],
                "status": row["status"],
                "expiresAt": row["expires_at"],
                "createdAt": row["created_at"],
            }
            for row in sources
        ],
        "interests": [
            {
                "id": row["id"],
                "kind": row["kind"],
                "name": row["name"],
                "rawText": row["raw_text"],
                "status": row["status"],
                "topicIds": row["topic_ids"],
                "expiresAt": row["expires_at"],
                "createdAt": row["created_at"],
                "updatedAt": row["updated_at"],
            }
            for row in interests
        ],
        "sourceRequests": [
            {
                "id": row["id"],
                "kind": row["kind"],
                "name": row["name"],
                "url": row["url"],
                "note": row["note"],
                "duration": row["duration"],
                "status": row["status"],
                "reply": row["reply"],
                "createdAt": row["created_at"],
                "resolvedAt": row["resolved_at"],
            }
            for row in requests
        ],
        "comments": [
            {
                "id": row["id"],
                "itemId": row["item_id"],
                "itemTitle": row["title_zh"] or row["title"],
                "body": row["body"],
                "isReply": row["parent_id"] is not None,
                "createdAt": row["created_at"],
            }
            for row in comments
        ],
        "favorites": [
            {
                "id": row["id"],
                "title": row["title_zh"] or row["title"],
                "url": row["url"],
                "source": row["source"],
            }
            for row in favorites[:USER_FAVORITE_LIMIT]
        ],
        "editionHistory": [
            {
                "reportDate": row["report_date"],
                "isComplete": row["is_complete"],
                "itemCount": row["item_count"],
                "generatedAt": row["generated_at"],
                "baseRunId": row["base_run_id"],
                "origins": {
                    "core": row["core_count"],
                    "profile": row["profile_count"],
                    "source": row["source_count"],
                    "interest": row["interest_count"],
                    "explore": row["explore_count"],
                },
            }
            for row in editions
        ],
    }
