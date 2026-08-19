"""Local web business database (users, feedback, editions) backed by SQLite.

This is the single data store for the intranet web stack: daily editions are
mirrored here by the pipeline, and the FastAPI backend plus the personalization
engine read/write users, feedback, favorites, comments, and topic weights.
All tables live in one WAL-mode database file (default
``.runtime/autonews_web.sqlite3``), kept separate from the dedupe database in
``storage.py``.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from ipaddress import IPv6Address, ip_address
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4
from weakref import WeakKeyDictionary
from zoneinfo import ZoneInfo

import aiosqlite
import orjson

from autonews.core.exceptions import LocalDbError, StaleContentError
from autonews.core.models import CandidateItem, NewsRun
from autonews.web.nickname_policy import ensure_nickname_allowed
from autonews.pipeline.storage import report_date

logger = logging.getLogger(__name__)

_FEEDBACK_SIGNAL_VALUES = {"like": 1.0, "click": 0.3, "dislike": -1.0}
_INTERACTION_EVENT_TYPES = {"original_open", "expand"}
FEEDBACK_EMA_LAMBDA = 0.2
DEFAULT_CONTENT_RETENTION_DAYS = 30
INTERACTION_EVENT_RETENTION_DAYS = 30
PAGE_VIEW_EVENT_RETENTION_DAYS = 90
PAGE_VIEW_ANALYTICS_DAYS = 30
PAGE_VIEW_ANALYTICS_TIMEZONE_META_KEY = "page_view_analytics_timezone"
DEFAULT_SITE_NOTICE_CONTENT = "欢迎来到HEICS前沿信息网站"
SITE_NOTICE_MAX_LENGTH = 5000
MAX_REGISTRATION_REJECTIONS_PER_IP = 3
REDACTED_REGISTRATION_NICKNAME = "[redacted]"
# Board limits are duplicated in the HTTP request models so direct data-layer
# callers get the same basic guardrails as API clients.
BOARD_TITLE_MAX_LENGTH = 120
BOARD_BODY_MAX_LENGTH = 2000
BOARD_REPLY_MAX_LENGTH = 1000


class InvalidBoardReplyParentError(ValueError):
    """A requested board reply parent is missing or belongs to another post."""


class StaleSiteNoticeError(RuntimeError):
    """The notice changed after an administrator loaded the editor."""


_INIT_LOCKS_BY_LOOP: WeakKeyDictionary[object, dict[Path, asyncio.Lock]] = (
    WeakKeyDictionary()
)
_INIT_RETRY_DELAYS = (0.05, 0.1, 0.2, 0.4, 0.8, 1.6)

SCHEMA_DDL = """
CREATE TABLE IF NOT EXISTS runs (
    report_date TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    generated_at TEXT,
    summary_markdown TEXT,
    brief_zh TEXT,
    metadata_json TEXT
);
CREATE TABLE IF NOT EXISTS app_metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
-- Singleton notice shown before readers can interact with any public page.
-- ``revision`` only advances when the content actually changes, giving the
-- browser a stable acknowledgement key across reloads and page navigation.
CREATE TABLE IF NOT EXISTS site_notice (
    singleton_id INTEGER PRIMARY KEY CHECK(singleton_id = 1),
    content TEXT NOT NULL
        CHECK(length(trim(content)) BETWEEN 1 AND 5000),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS items (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    source TEXT,
    source_type TEXT,
    image_url TEXT,
    image_alt TEXT,
    image_source TEXT,
    published_at TEXT,
    authors_json TEXT,
    topic_ids_json TEXT,
    title_zh TEXT,
    summary_zh TEXT,
    body_zh TEXT,
    category TEXT,
    key_points_json TEXT,
    score_json TEXT,
    total_score REAL,
    doi TEXT,
    arxiv_id TEXT,
    evidence_urls_json TEXT,
    reasons_json TEXT,
    risk_flags_json TEXT,
    analysis_confidence REAL,
    explore INTEGER NOT NULL DEFAULT 0,
    last_seen_date TEXT
);
CREATE TABLE IF NOT EXISTS edition_items (
    report_date TEXT NOT NULL,
    item_id TEXT NOT NULL,
    rank INTEGER NOT NULL,
    PRIMARY KEY (report_date, item_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS edition_items_date_rank_idx
    ON edition_items (report_date, rank);
CREATE INDEX IF NOT EXISTS edition_items_item_id_idx
    ON edition_items (item_id, report_date DESC);
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nickname TEXT UNIQUE NOT NULL,
    token TEXT UNIQUE NOT NULL,
    -- NULL marks an account created before password login (or approved but
    -- not yet claimed).  The first successful setup writes an Argon2id hash
    -- and rotates token in one transaction.
    password_hash TEXT,
    profile_text TEXT,
    profile_updated_at TEXT,
    profile_feedback_cursor INTEGER NOT NULL DEFAULT 0,
    is_admin INTEGER NOT NULL DEFAULT 0 CHECK(is_admin IN (0, 1)),
    -- 头像存在标记 + 内容寻址版本（sha256 前缀）；NULL 表示未设置头像。
    -- 图片真身在 user_avatars，这里只是让 users 的序列化不必 JOIN 大字段。
    avatar_version TEXT,
    created_at TEXT NOT NULL
);
-- 每用户至多一张头像：PRIMARY KEY(user_id) 让「只允许一个」由 schema 保证，
-- 上传走 ON CONFLICT DO UPDATE，天然覆盖旧图，不需要任何清理阶段。
-- 列序有意义，不要重排：SQLite 只把行尾溢出到 overflow page，byte_size /
-- version 排在 data 之前，管理面板的 SUM(byte_size) 与 ETag 读取就不必走
-- BLOB 溢出页链。content_type 的 CHECK 是第二道独立防线，保证未经字节嗅探
-- 的类型不可能落库（见 autonews.web.avatars）。
CREATE TABLE IF NOT EXISTS user_avatars (
    user_id INTEGER PRIMARY KEY,
    content_type TEXT NOT NULL
        CHECK(content_type IN ('image/png', 'image/jpeg', 'image/webp')),
    byte_size INTEGER NOT NULL,
    version TEXT NOT NULL,
    data BLOB NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS user_login_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    ip_address TEXT NOT NULL,
    logged_in_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS user_login_history_user_idx
    ON user_login_history (user_id, logged_in_at DESC, id DESC);
CREATE TABLE IF NOT EXISTS user_registration_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nickname TEXT NOT NULL,
    ip_address TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK(status IN ('pending', 'approved', 'rejected')),
    created_at TEXT NOT NULL,
    resolved_at TEXT,
    user_id INTEGER
);
CREATE UNIQUE INDEX IF NOT EXISTS user_registration_requests_pending_nickname_idx
    ON user_registration_requests (nickname)
    WHERE status = 'pending';
CREATE INDEX IF NOT EXISTS user_registration_requests_status_created_idx
    ON user_registration_requests (status, created_at, id);
CREATE INDEX IF NOT EXISTS user_registration_requests_ip_status_idx
    ON user_registration_requests (ip_address, status);
CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    item_id TEXT NOT NULL,
    signal TEXT NOT NULL CHECK(signal IN ('like', 'dislike', 'click')),
    created_at TEXT NOT NULL,
    UNIQUE (user_id, item_id, signal)
);
CREATE INDEX IF NOT EXISTS feedback_item_id_idx ON feedback (item_id, signal);
-- Append-only interaction events preserve real activity volume separately
-- from ``feedback``.  A click feedback row remains the idempotent weak
-- personalization signal, while every original-open/expand request gets its
-- own event row. ``item_id`` intentionally has no foreign key: recent events
-- survive article eviction until their own retention window expires.
CREATE TABLE IF NOT EXISTS interaction_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    item_id TEXT NOT NULL,
    event_type TEXT NOT NULL CHECK(event_type IN ('original_open', 'expand')),
    created_at TEXT NOT NULL,
    legacy_feedback_id INTEGER UNIQUE
);
CREATE INDEX IF NOT EXISTS interaction_events_user_type_created_idx
    ON interaction_events (user_id, event_type, created_at DESC);
CREATE INDEX IF NOT EXISTS interaction_events_created_idx
    ON interaction_events (created_at);
-- Page views are deliberately separate from article interactions.  They cover
-- anonymous and authenticated navigation, use a client event id for retry
-- idempotency, and retain only hashes of the server-issued visitor/session
-- cookies. ``analytics_date`` is the configured local calendar date while
-- ``created_at`` remains an absolute UTC instant.
CREATE TABLE IF NOT EXISTS page_view_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT UNIQUE NOT NULL,
    user_id INTEGER,
    visitor_hash TEXT NOT NULL,
    session_hash TEXT NOT NULL,
    path TEXT NOT NULL,
    created_at TEXT NOT NULL,
    analytics_date TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS page_view_events_created_idx
    ON page_view_events (created_at);
CREATE INDEX IF NOT EXISTS page_view_events_date_idx
    ON page_view_events (analytics_date);
CREATE INDEX IF NOT EXISTS page_view_events_user_date_idx
    ON page_view_events (user_id, analytics_date, created_at DESC);
CREATE INDEX IF NOT EXISTS page_view_events_visitor_date_idx
    ON page_view_events (visitor_hash, analytics_date);
CREATE INDEX IF NOT EXISTS page_view_events_session_date_idx
    ON page_view_events (session_hash, analytics_date);
CREATE TABLE IF NOT EXISTS favorites (
    user_id INTEGER NOT NULL,
    item_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (user_id, item_id)
);
CREATE INDEX IF NOT EXISTS favorites_item_id_idx ON favorites (item_id);
CREATE TABLE IF NOT EXISTS comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    item_id TEXT NOT NULL,
    parent_id INTEGER,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS comments_item_id_idx ON comments (item_id, created_at);
-- Site-wide discussion board.  Board posts/replies intentionally live in
-- their own tables instead of overloading article comments: a board thread is
-- not tied to an edition item and therefore remains available when an item is
-- evicted by the content-retention job.
CREATE TABLE IF NOT EXISTS board_posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS board_posts_created_idx
    ON board_posts (created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS board_posts_user_idx
    ON board_posts (user_id, id DESC);
CREATE TABLE IF NOT EXISTS board_replies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    parent_id INTEGER,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS board_replies_post_idx
    ON board_replies (post_id, created_at ASC, id ASC);
CREATE INDEX IF NOT EXISTS board_replies_user_idx
    ON board_replies (user_id, id DESC);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    type TEXT NOT NULL
        CHECK(type IN (
            'comment_reply', 'board_reply', 'announcement', 'source_no_update'
        )),
    title TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    item_id TEXT,
    comment_id INTEGER,
    actor_nickname TEXT,
    excerpt TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    dedupe_key TEXT,
    broadcast_id TEXT,
    created_at TEXT NOT NULL,
    read_at TEXT
);
CREATE INDEX IF NOT EXISTS notifications_user_idx ON notifications (user_id, id DESC);
CREATE TABLE IF NOT EXISTS user_topic_weights (
    user_id INTEGER NOT NULL,
    topic_id TEXT NOT NULL,
    weight REAL NOT NULL DEFAULT 0,
    n INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT,
    PRIMARY KEY (user_id, topic_id)
);
CREATE TABLE IF NOT EXISTS source_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('wechat','site','conference','topic','other')),
    name TEXT NOT NULL,
    url TEXT,
    note TEXT,
    duration TEXT NOT NULL DEFAULT 'long' CHECK(duration IN ('long','temp')),
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','resolved','rejected')),
    reply TEXT,
    resolution_json TEXT,
    created_at TEXT NOT NULL,
    resolved_at TEXT
);
CREATE INDEX IF NOT EXISTS source_requests_user_idx ON source_requests (user_id, id DESC);
CREATE TABLE IF NOT EXISTS canonical_sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical_url TEXT UNIQUE NOT NULL,
    fetch_url TEXT NOT NULL,
    name TEXT NOT NULL,
    source_type TEXT NOT NULL DEFAULT 'rss',
    language TEXT NOT NULL DEFAULT 'zh',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS user_sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    source_id INTEGER,
    request_id INTEGER,
    name TEXT NOT NULL,
    url TEXT NOT NULL,
    source_type TEXT NOT NULL DEFAULT 'rss',
    language TEXT NOT NULL DEFAULT 'zh',
    weight REAL,
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','failed','expired','removed')),
    expires_at TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (user_id, url)
);
CREATE TABLE IF NOT EXISTS user_interest_subscriptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    request_id INTEGER,
    kind TEXT NOT NULL CHECK(kind IN ('conference','topic','other')),
    name TEXT NOT NULL,
    raw_text TEXT NOT NULL,
    query_json TEXT NOT NULL DEFAULT '{}',
    query_hash TEXT NOT NULL,
    topic_ids_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'active'
        CHECK(status IN ('active','failed','expired','removed')),
    weight REAL,
    expires_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (user_id, query_hash)
);
CREATE INDEX IF NOT EXISTS user_interest_subscriptions_active_idx
    ON user_interest_subscriptions (status, expires_at, user_id);
CREATE TABLE IF NOT EXISTS user_edition_items (
    report_date TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    item_id TEXT NOT NULL,
    rank INTEGER NOT NULL,
    origin TEXT NOT NULL DEFAULT 'source'
        CHECK(origin IN ('core','profile','source','interest','explore')),
    reason_json TEXT,
    PRIMARY KEY (report_date, user_id, item_id)
);
CREATE INDEX IF NOT EXISTS user_edition_items_user_item_date_idx
    ON user_edition_items (user_id, item_id, report_date DESC);
CREATE INDEX IF NOT EXISTS user_edition_items_user_date_rank_idx
    ON user_edition_items (user_id, report_date DESC, rank, item_id);
CREATE TABLE IF NOT EXISTS user_editions (
    report_date TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    base_run_id TEXT,
    is_complete INTEGER NOT NULL DEFAULT 0,
    item_count INTEGER NOT NULL DEFAULT 0,
    generated_at TEXT NOT NULL,
    PRIMARY KEY (report_date, user_id)
);
"""

_ITEM_COLUMNS = [
    "id",
    "title",
    "url",
    "source",
    "source_type",
    "image_url",
    "image_alt",
    "image_source",
    "published_at",
    "authors_json",
    "topic_ids_json",
    "title_zh",
    "summary_zh",
    "body_zh",
    "category",
    "key_points_json",
    "score_json",
    "total_score",
    "doi",
    "arxiv_id",
    "evidence_urls_json",
    "reasons_json",
    "risk_flags_json",
    "analysis_confidence",
    "explore",
]

_ITEM_JSON_LIST_COLUMNS = {
    "authors_json": "authors",
    "topic_ids_json": "topic_ids",
    "key_points_json": "key_points",
    "evidence_urls_json": "evidence_urls",
    "reasons_json": "reasons",
    "risk_flags_json": "risk_flags",
}


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _interaction_analytics_cutoff() -> str:
    """UTC ISO lower bound shared by every rolling interaction aggregate."""

    return (
        datetime.now(UTC) - timedelta(days=INTERACTION_EVENT_RETENTION_DAYS)
    ).isoformat()


def _analytics_calendar_window(
    timezone_name: str,
    *,
    days: int = PAGE_VIEW_ANALYTICS_DAYS,
    now: datetime | None = None,
) -> tuple[list[str], str, str]:
    """Return local calendar dates plus their half-open UTC time bounds."""

    if days < 1:
        raise ValueError("analytics days must be at least 1")
    zone = ZoneInfo(timezone_name)
    reference = now or datetime.now(UTC)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=UTC)
    local_today = reference.astimezone(zone).date()
    first = local_today - timedelta(days=days - 1)
    after_last = local_today + timedelta(days=1)
    first_local = datetime(first.year, first.month, first.day, tzinfo=zone)
    after_last_local = datetime(
        after_last.year,
        after_last.month,
        after_last.day,
        tzinfo=zone,
    )
    window = [
        (first + timedelta(days=offset)).isoformat() for offset in range(days)
    ]
    return (
        window,
        first_local.astimezone(UTC).isoformat(),
        after_last_local.astimezone(UTC).isoformat(),
    )


def _analytics_date(created_at: str, timezone_name: str) -> str:
    """Convert one stored UTC instant to the configured analytics date."""

    parsed = datetime.fromisoformat(created_at)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(ZoneInfo(timezone_name)).date().isoformat()


def _json_dumps(value: object) -> str:
    return orjson.dumps(value).decode("utf-8")


def _json_loads_list(value: str | None) -> list[Any]:
    if not value:
        return []
    parsed = orjson.loads(value)
    return parsed if isinstance(parsed, list) else []


def normalize_registration_ip_address(value: str) -> str:
    """Canonicalize an application peer IP, including IPv4-mapped IPv6."""

    parsed = ip_address(value)
    if isinstance(parsed, IPv6Address) and parsed.ipv4_mapped is not None:
        return str(parsed.ipv4_mapped)
    return str(parsed)


def canonicalize_source_url(value: str) -> str:
    """Return a stable identity URL for one user-provided source.

    Source URLs are compared without fragments or default ports and with
    hostname/scheme case normalised. Non-root trailing slashes are preserved
    because `/feed` and `/feed/` can route differently. Query strings stay intact:
    unlike article URLs, feed URLs may contain credentials or signatures.
    Invalid/relative values are normalized conservatively so legacy rows can
    be migrated without being discarded.
    """

    stripped = value.strip()
    try:
        parsed = urlsplit(stripped)
        hostname = parsed.hostname
    except ValueError:
        return stripped.rstrip("/")
    if not parsed.scheme or not parsed.netloc or not hostname:
        without_fragment = urlunsplit(
            (parsed.scheme, parsed.netloc, parsed.path, parsed.query, "")
        )
        return without_fragment.rstrip("/")
    scheme = parsed.scheme.casefold()
    host = hostname.casefold()
    if ":" in host:
        host = f"[{host}]"
    userinfo = ""
    if parsed.username is not None:
        userinfo = parsed.username
        if parsed.password is not None:
            userinfo += f":{parsed.password}"
        userinfo += "@"
    try:
        port = parsed.port
    except ValueError:
        return stripped.rstrip("/")
    if port is not None and not (
        (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    ):
        host = f"{host}:{port}"
    # Do not collapse `/feed` and `/feed/`: servers commonly route them to
    # different resources, so they are not safe canonical duplicates.
    path = parsed.path or "/"
    return urlunsplit((scheme, f"{userinfo}{host}", path, parsed.query, ""))


@asynccontextmanager
async def _connect(db_path: Path) -> AsyncIterator[aiosqlite.Connection]:
    connection = await aiosqlite.connect(db_path, timeout=5.0)
    connection.row_factory = aiosqlite.Row
    await connection.execute("PRAGMA busy_timeout=5000")
    try:
        yield connection
    finally:
        await connection.close()


async def init_web_db(db_path: Path) -> None:
    """Create the web business tables (idempotent) and enable WAL mode."""

    db_path.parent.mkdir(parents=True, exist_ok=True)
    lock_key = db_path.resolve()
    loop = asyncio.get_running_loop()
    loop_locks = _INIT_LOCKS_BY_LOOP.setdefault(loop, {})
    lock = loop_locks.setdefault(lock_key, asyncio.Lock())
    async with lock:
        for attempt in range(len(_INIT_RETRY_DELAYS) + 1):
            try:
                await _init_web_db_locked(db_path)
                return
            except sqlite3.OperationalError as exc:
                message = str(exc).casefold()
                retryable = "locked" in message or "duplicate column name" in message
                if not retryable or attempt >= len(_INIT_RETRY_DELAYS):
                    raise
                await asyncio.sleep(_INIT_RETRY_DELAYS[attempt])


async def ensure_page_view_analytics_timezone(
    db_path: Path, timezone_name: str
) -> bool:
    """Re-bucket retained page views once when the configured timezone changes.

    Returns ``True`` when the metadata value changed (including first setup).
    The metadata check and every date rewrite share ``BEGIN IMMEDIATE`` so two
    workers starting together cannot both scan/rewrite the event table.  The
    unchanged fast path reads only the one metadata row.

    ``init_web_db`` must be called first so both the metadata and event tables
    exist.  Settings validation normally checks the IANA name; resolving it
    again here keeps direct data-layer callers fail-fast too.
    """

    zone = ZoneInfo(timezone_name)

    def analytics_date_for_zone(created_at: str) -> str:
        parsed = datetime.fromisoformat(created_at)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.astimezone(zone).date().isoformat()

    async with _connect(db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            cursor = await db.execute(
                "SELECT value FROM app_metadata WHERE key = ?",
                (PAGE_VIEW_ANALYTICS_TIMEZONE_META_KEY,),
            )
            row = await cursor.fetchone()
            if row is not None and row["value"] == timezone_name:
                await db.commit()
                return False

            # A connection-local SQLite function streams the rewrite without
            # materialising up to 90 days of raw events in Python memory.
            await db.create_function(
                "autonews_analytics_date",
                1,
                analytics_date_for_zone,
                deterministic=True,
            )
            await db.execute(
                """
                UPDATE page_view_events
                SET analytics_date = autonews_analytics_date(created_at)
                """
            )
            await db.execute(
                """
                INSERT INTO app_metadata (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (
                    PAGE_VIEW_ANALYTICS_TIMEZONE_META_KEY,
                    timezone_name,
                    _utc_now(),
                ),
            )
            await db.commit()
            return True
        except BaseException:
            await db.rollback()
            raise


def _restrict_db_file_permissions(db_path: Path) -> None:
    """Keep session credentials and password hashes private on POSIX hosts."""

    if os.name != "posix":
        return
    for candidate in (
        db_path,
        Path(f"{db_path}-wal"),
        Path(f"{db_path}-shm"),
    ):
        try:
            candidate.chmod(0o600)
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise LocalDbError(
                f"cannot restrict local database permissions for {candidate}: {exc}"
            ) from exc


async def _ensure_board_reply_schema_locked(db: aiosqlite.Connection) -> None:
    """Add directed-reply support while the caller holds the init write lock."""

    if not db.in_transaction:
        raise RuntimeError("board reply schema migration requires a transaction")
    cursor = await db.execute("PRAGMA table_info(board_replies)")
    columns = {str(row["name"]) for row in await cursor.fetchall()}
    if "parent_id" not in columns:
        await db.execute("ALTER TABLE board_replies ADD COLUMN parent_id INTEGER")
    await db.execute(
        """
        CREATE INDEX IF NOT EXISTS board_replies_parent_idx
        ON board_replies (parent_id, id ASC)
        """
    )


async def _ensure_site_notice_locked(db: aiosqlite.Connection) -> None:
    """Write the initial public notice once without replacing admin edits."""

    if not db.in_transaction:
        raise RuntimeError("site notice initialization requires a transaction")
    await db.execute(
        """
        INSERT OR IGNORE INTO site_notice (
            singleton_id, content, revision, updated_at
        ) VALUES (1, ?, 1, ?)
        """,
        (DEFAULT_SITE_NOTICE_CONTENT, _utc_now()),
    )


async def _ensure_notification_schema_locked(db: aiosqlite.Connection) -> None:
    """Detect/rebuild the inbox schema while the caller holds a write lock.

    The detection must not happen before ``BEGIN IMMEDIATE``: process-local
    asyncio locks do not serialize separate workers, and a waiter must inspect
    the schema again after the winning worker commits its migration.
    """

    if not db.in_transaction:
        raise RuntimeError("notification schema migration requires a transaction")
    cursor = await db.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'notifications'"
    )
    notification_schema_row = await cursor.fetchone()
    notification_schema = (
        str(notification_schema_row["sql"] or "")
        if notification_schema_row is not None
        else ""
    )
    cursor = await db.execute("PRAGMA table_info(notifications)")
    notification_columns = {str(row["name"]) for row in await cursor.fetchall()}
    if "board_reply" not in notification_schema:
        await db.execute("DROP INDEX IF EXISTS notifications_user_idx")
        await db.execute("DROP INDEX IF EXISTS notifications_user_dedupe_idx")
        await db.execute(
            "ALTER TABLE notifications RENAME TO notifications_legacy"
        )
        await db.execute(
            """
            CREATE TABLE notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                type TEXT NOT NULL CHECK(type IN (
                    'comment_reply', 'board_reply', 'announcement',
                    'source_no_update'
                )),
                title TEXT NOT NULL DEFAULT '',
                content TEXT NOT NULL DEFAULT '',
                item_id TEXT,
                comment_id INTEGER,
                actor_nickname TEXT,
                excerpt TEXT,
                metadata_json TEXT NOT NULL DEFAULT '{}',
                dedupe_key TEXT,
                broadcast_id TEXT,
                created_at TEXT NOT NULL,
                read_at TEXT
            )
            """
        )
        modern_columns = {
            "title",
            "content",
            "metadata_json",
            "dedupe_key",
            "broadcast_id",
        }
        if modern_columns.issubset(notification_columns):
            # The immediately previous schema already supports system inbox
            # entries. Preserve every column while widening only the CHECK.
            await db.execute(
                """
                INSERT INTO notifications (
                    id, user_id, type, title, content, item_id, comment_id,
                    actor_nickname, excerpt, metadata_json, dedupe_key,
                    broadcast_id, created_at, read_at
                )
                SELECT id, user_id, type, title, content, item_id, comment_id,
                       actor_nickname, excerpt, metadata_json, dedupe_key,
                       broadcast_id, created_at, read_at
                FROM notifications_legacy
                """
            )
        else:
            # The original inbox table only carried article-comment replies.
            await db.execute(
                """
                INSERT INTO notifications (
                    id, user_id, type, title, content, item_id, comment_id,
                    actor_nickname, excerpt, metadata_json, created_at, read_at
                )
                SELECT id, user_id, type, '收到新回复', excerpt, item_id,
                       comment_id, actor_nickname, excerpt, '{}', created_at,
                       read_at
                FROM notifications_legacy
                """
            )
        await db.execute("DROP TABLE notifications_legacy")
    await db.execute(
        """
        CREATE INDEX IF NOT EXISTS notifications_user_idx
        ON notifications (user_id, id DESC)
        """
    )
    await db.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS notifications_user_dedupe_idx
        ON notifications (user_id, dedupe_key)
        WHERE dedupe_key IS NOT NULL
        """
    )


async def _backfill_legacy_click_events_locked(db: aiosqlite.Connection) -> None:
    """Create one raw original-open event for each retained pre-event click.

    ``legacy_feedback_id`` is also attached to the first event written by the
    new click path.  Consequently this migration can run at every startup
    without mistaking a current click signal for legacy data and adding an
    extra event later. Clicks already outside the raw-event window are skipped
    so startup cannot resurrect an event that retention already removed.
    """

    if not db.in_transaction:
        raise RuntimeError("interaction-event backfill requires a transaction")
    cutoff_at = datetime.now(UTC) - timedelta(days=INTERACTION_EVENT_RETENTION_DAYS)
    await db.execute(
        """
        INSERT OR IGNORE INTO interaction_events (
            user_id, item_id, event_type, created_at, legacy_feedback_id
        )
        SELECT f.user_id, f.item_id, 'original_open', f.created_at, f.id
        FROM feedback f
        JOIN users u ON u.id = f.user_id
        WHERE f.signal = 'click' AND f.created_at >= ?
        """,
        (cutoff_at.isoformat(),),
    )


async def _init_web_db_locked(db_path: Path) -> None:
    """Initialize/migrate one database while its per-path lock is held."""

    async with _connect(db_path) as db:
        # aiosqlite may have just created the main file using the caller's
        # umask. Tighten it before WAL/SHM sidecars are created.
        _restrict_db_file_permissions(db_path)
        await db.execute("PRAGMA journal_mode=WAL")
        await db.executescript(SCHEMA_DDL)
        # Both directed board replies and the inbox type CHECK need migrations
        # that are serialized across workers. Acquire the SQLite write lock
        # *before* detection, then alter/rebuild within the same transaction.
        await db.execute("BEGIN IMMEDIATE")
        try:
            await _ensure_board_reply_schema_locked(db)
            await _ensure_site_notice_locked(db)
            await _ensure_notification_schema_locked(db)
            await _backfill_legacy_click_events_locked(db)
            await db.commit()
        except BaseException:
            await db.rollback()
            raise
        # 平滑迁移：CREATE TABLE IF NOT EXISTS 不会给老表加列，缺列时 ALTER TABLE 补齐
        cursor = await db.execute("PRAGMA table_info(items)")
        item_columns = {row["name"] for row in await cursor.fetchall()}
        for column in ("image_url", "image_alt", "image_source"):
            if column not in item_columns:
                await db.execute(f"ALTER TABLE items ADD COLUMN {column} TEXT")
        if "last_seen_date" not in item_columns:
            await db.execute("ALTER TABLE items ADD COLUMN last_seen_date TEXT")

        # Existing databases predate the explicit retention clock. Recover the
        # most recent day on which each item appeared in either the public or a
        # personal edition. Legacy orphans remain NULL until the cleanup CLI
        # merges the pipeline database's independent ``last_seen`` evidence;
        # published_at is not used for rows that have any edition membership.
        await db.execute(
            """
            UPDATE items
            SET last_seen_date = (
                SELECT MAX(seen.report_date)
                FROM (
                    SELECT report_date
                    FROM edition_items
                    WHERE item_id = items.id
                    UNION ALL
                    SELECT report_date
                    FROM user_edition_items
                    WHERE item_id = items.id
                ) AS seen
            )
            WHERE last_seen_date IS NULL OR last_seen_date = ''
            """
        )
        await db.execute(
            """
            CREATE INDEX IF NOT EXISTS items_last_seen_date_idx
            ON items (last_seen_date)
            """
        )

        cursor = await db.execute("PRAGMA table_info(users)")
        user_columns = {row["name"] for row in await cursor.fetchall()}
        if "is_admin" not in user_columns:
            await db.execute(
                "ALTER TABLE users ADD COLUMN is_admin INTEGER NOT NULL "
                "DEFAULT 0 CHECK(is_admin IN (0, 1))"
            )
        if "avatar_version" not in user_columns:
            await db.execute("ALTER TABLE users ADD COLUMN avatar_version TEXT")
        if "password_hash" not in user_columns:
            await db.execute("ALTER TABLE users ADD COLUMN password_hash TEXT")

        cursor = await db.execute("PRAGMA table_info(comments)")
        columns = {row["name"] for row in await cursor.fetchall()}
        if "parent_id" not in columns:
            await db.execute("ALTER TABLE comments ADD COLUMN parent_id INTEGER")

        cursor = await db.execute("PRAGMA table_info(user_sources)")
        source_columns = {row["name"] for row in await cursor.fetchall()}
        if "source_id" not in source_columns:
            await db.execute("ALTER TABLE user_sources ADD COLUMN source_id INTEGER")

        cursor = await db.execute("PRAGMA table_info(canonical_sources)")
        canonical_columns = {row["name"] for row in await cursor.fetchall()}
        if "fetch_url" not in canonical_columns:
            await db.execute("ALTER TABLE canonical_sources ADD COLUMN fetch_url TEXT")
        # ALTER TABLE 可能已提交而进程在回填前退出，因此回填不能只放在
        # “刚加列”的分支里；每次初始化都修复残留的 NULL/空值。
        await db.execute(
            """
            UPDATE canonical_sources
            SET fetch_url = COALESCE(
                (
                    SELECT us.url FROM user_sources us
                    WHERE us.source_id = canonical_sources.id
                    ORDER BY us.id ASC
                    LIMIT 1
                ),
                canonical_url
            )
            WHERE fetch_url IS NULL OR fetch_url = ''
            """
        )

        # 老库以每个用户的原始 URL 为唯一键。升级时先建立全局规范源，
        # 再让所有订阅行引用它；同一用户的等价 URL 行折叠为一条。
        cursor = await db.execute(
            """
            SELECT id, user_id, name, url, source_type, language, status,
                   expires_at, created_at
            FROM user_sources
            WHERE source_id IS NULL
            ORDER BY user_id,
                CASE status
                    WHEN 'active' THEN 0
                    WHEN 'failed' THEN 1
                    WHEN 'expired' THEN 2
                    ELSE 3
                END,
                id DESC
            """
        )
        legacy_sources = await cursor.fetchall()
        now = _utc_now()
        for source in legacy_sources:
            canonical_url = canonicalize_source_url(source["url"])
            await db.execute(
                """
                INSERT INTO canonical_sources
                    (canonical_url, fetch_url, name, source_type, language,
                     created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(canonical_url) DO UPDATE SET
                    fetch_url = excluded.fetch_url,
                    source_type = excluded.source_type,
                    language = excluded.language,
                    updated_at = excluded.updated_at
                """,
                (
                    canonical_url,
                    source["url"],
                    source["name"],
                    source["source_type"],
                    source["language"],
                    now,
                    now,
                ),
            )
            canonical_cursor = await db.execute(
                "SELECT id FROM canonical_sources WHERE canonical_url = ?",
                (canonical_url,),
            )
            canonical_row = await canonical_cursor.fetchone()
            canonical_id = int(canonical_row["id"])
            existing_cursor = await db.execute(
                """
                SELECT id, expires_at, created_at FROM user_sources
                WHERE user_id = ? AND source_id = ? AND id != ?
                LIMIT 1
                """,
                (source["user_id"], canonical_id, source["id"]),
            )
            existing = await existing_cursor.fetchone()
            if existing is not None:
                # Equivalent legacy rows may represent a permanent and a
                # temporary subscription. Folding them must preserve the
                # broader entitlement: any permanent row makes the survivor
                # permanent; otherwise keep the later expiry and earliest
                # creation time.
                existing_expiry = existing["expires_at"]
                source_expiry = source["expires_at"]
                merged_expiry = (
                    None
                    if existing_expiry is None or source_expiry is None
                    else max(str(existing_expiry), str(source_expiry))
                )
                await db.execute(
                    """
                    UPDATE user_sources
                    SET expires_at = ?, created_at = MIN(created_at, ?)
                    WHERE id = ?
                    """,
                    (merged_expiry, source["created_at"], existing["id"]),
                )
                await db.execute("DELETE FROM user_sources WHERE id = ?", (source["id"],))
                continue
            await db.execute(
                "UPDATE user_sources SET source_id = ? WHERE id = ?",
                (canonical_id, source["id"]),
            )

        # Earlier releases collapsed non-root trailing slashes. Reconcile every
        # existing row against the current, safer identity derived from its own
        # fetch URL so `/feed` and `/feed/` cannot remain cross-user aliases
        # after an upgrade.
        cursor = await db.execute(
            """
            SELECT us.id, us.user_id, us.name, us.url, us.source_type,
                   us.language, us.expires_at, us.created_at,
                   cs.canonical_url
            FROM user_sources us
            JOIN canonical_sources cs ON cs.id = us.source_id
            ORDER BY us.id
            """
        )
        for source in await cursor.fetchall():
            desired_url = canonicalize_source_url(source["url"])
            if desired_url == source["canonical_url"]:
                continue
            await db.execute(
                """
                INSERT INTO canonical_sources
                    (canonical_url, fetch_url, name, source_type, language,
                     created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(canonical_url) DO NOTHING
                """,
                (
                    desired_url,
                    source["url"],
                    source["name"],
                    source["source_type"],
                    source["language"],
                    now,
                    now,
                ),
            )
            desired_cursor = await db.execute(
                "SELECT id FROM canonical_sources WHERE canonical_url = ?",
                (desired_url,),
            )
            desired = await desired_cursor.fetchone()
            desired_id = int(desired["id"])
            duplicate_cursor = await db.execute(
                """
                SELECT id, expires_at, created_at FROM user_sources
                WHERE user_id = ? AND source_id = ? AND id != ?
                LIMIT 1
                """,
                (source["user_id"], desired_id, source["id"]),
            )
            duplicate = await duplicate_cursor.fetchone()
            if duplicate is not None:
                merged_expiry = (
                    None
                    if duplicate["expires_at"] is None or source["expires_at"] is None
                    else max(str(duplicate["expires_at"]), str(source["expires_at"]))
                )
                await db.execute(
                    """
                    UPDATE user_sources
                    SET expires_at = ?, created_at = MIN(created_at, ?)
                    WHERE id = ?
                    """,
                    (merged_expiry, source["created_at"], duplicate["id"]),
                )
                await db.execute(
                    "DELETE FROM user_sources WHERE id = ?", (source["id"],)
                )
            else:
                await db.execute(
                    "UPDATE user_sources SET source_id = ? WHERE id = ?",
                    (desired_id, source["id"]),
                )
        await db.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS user_sources_user_source_idx
            ON user_sources (user_id, source_id)
            WHERE source_id IS NOT NULL
            """
        )
        await db.execute(
            """
            DELETE FROM canonical_sources
            WHERE NOT EXISTS (
                SELECT 1 FROM user_sources us WHERE us.source_id = canonical_sources.id
            )
            """
        )

        cursor = await db.execute("PRAGMA table_info(user_edition_items)")
        edition_columns = {row["name"] for row in await cursor.fetchall()}
        if "origin" not in edition_columns:
            await db.execute(
                """
                ALTER TABLE user_edition_items ADD COLUMN origin TEXT NOT NULL
                DEFAULT 'source'
                CHECK(origin IN ('core','profile','source','interest','explore'))
                """
            )
        if "reason_json" not in edition_columns:
            await db.execute("ALTER TABLE user_edition_items ADD COLUMN reason_json TEXT")
        cursor = await db.execute("PRAGMA table_info(user_editions)")
        user_edition_columns = {row["name"] for row in await cursor.fetchall()}
        if "base_run_id" not in user_edition_columns:
            await db.execute("ALTER TABLE user_editions ADD COLUMN base_run_id TEXT")
        # Existing complete editions predate generation pinning; associate them
        # with the run for the same date when one is available.
        await db.execute(
            """
            UPDATE user_editions
            SET base_run_id = (
                SELECT run_id FROM runs r WHERE r.report_date = user_editions.report_date
            )
            WHERE base_run_id IS NULL
            """
        )
        await db.commit()
        _restrict_db_file_permissions(db_path)


# ---------------------------------------------------------------------------
# Public site notice
# ---------------------------------------------------------------------------


def _site_notice_from_row(row: aiosqlite.Row) -> dict[str, Any]:
    return {
        "content": str(row["content"]),
        "revision": int(row["revision"]),
        "updated_at": str(row["updated_at"]),
    }


async def get_site_notice(db_path: Path) -> dict[str, Any]:
    """Return the singleton notice after ``init_web_db`` has initialized it."""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT content, revision, updated_at
            FROM site_notice
            WHERE singleton_id = 1
            """
        )
        row = await cursor.fetchone()
    if row is None:
        raise LocalDbError("site notice is not initialized")
    return _site_notice_from_row(row)


async def update_site_notice(
    db_path: Path,
    content: str,
    *,
    expected_revision: int | None = None,
) -> dict[str, Any]:
    """Publish changed notice text and advance its acknowledgement revision."""

    normalized = content.strip()
    if not normalized or len(normalized) > SITE_NOTICE_MAX_LENGTH:
        raise ValueError("site notice content must contain 1..5000 characters")
    if expected_revision is not None and (
        type(expected_revision) is not int or expected_revision < 1
    ):
        raise ValueError("site notice expected_revision must be a positive integer")

    await init_web_db(db_path)
    async with _connect(db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            cursor = await db.execute(
                """
                SELECT content, revision, updated_at
                FROM site_notice
                WHERE singleton_id = 1
                """
            )
            current = await cursor.fetchone()
            if current is None:
                raise LocalDbError("site notice is not initialized")
            if str(current["content"]) != normalized:
                if (
                    expected_revision is not None
                    and int(current["revision"]) != expected_revision
                ):
                    raise StaleSiteNoticeError("site notice revision changed")
                await db.execute(
                    """
                    UPDATE site_notice
                    SET content = ?, revision = revision + 1, updated_at = ?
                    WHERE singleton_id = 1
                    """,
                    (normalized, _utc_now()),
                )
                cursor = await db.execute(
                    """
                    SELECT content, revision, updated_at
                    FROM site_notice
                    WHERE singleton_id = 1
                    """
                )
                current = await cursor.fetchone()
            await db.commit()
        except BaseException:
            await db.rollback()
            raise
    if current is None:  # Defensive type narrowing; the transaction raises above.
        raise LocalDbError("site notice is not initialized")
    return _site_notice_from_row(current)


def run_row_from_newsrun(run: NewsRun, date: str) -> dict[str, Any]:
    """Map a NewsRun to a ``runs`` row."""

    return {
        "report_date": date,
        "run_id": run.id,
        "generated_at": run.generated_at.isoformat(),
        "summary_markdown": run.markdown,
        "brief_zh": run.brief_zh,
        "metadata_json": _json_dumps(run.metadata),
    }


def item_row_from_candidate(item: CandidateItem) -> dict[str, Any]:
    """Map a CandidateItem to an ``items`` row; complex fields become JSON TEXT."""

    return {
        "id": item.id,
        "title": item.title,
        "url": item.url,
        "source": item.source,
        "source_type": item.source_type,
        "image_url": item.image_url,
        "image_alt": item.image_alt,
        "image_source": item.image_source,
        "published_at": item.published_at.isoformat(),
        "authors_json": _json_dumps(item.authors),
        "topic_ids_json": _json_dumps(item.topic_ids),
        "title_zh": item.title_zh,
        "summary_zh": item.summary_zh,
        "body_zh": item.body_zh,
        "category": item.category,
        "key_points_json": _json_dumps(item.key_points),
        "score_json": _json_dumps(item.score.model_dump()),
        "total_score": item.score.total,
        "doi": item.doi,
        "arxiv_id": item.arxiv_id,
        "evidence_urls_json": _json_dumps(item.evidence_urls),
        "reasons_json": _json_dumps(item.reasons),
        "risk_flags_json": _json_dumps(item.risk_flags),
        "analysis_confidence": item.analysis_confidence,
        "explore": int(item.explore),
    }


def decode_item_row(row: aiosqlite.Row | dict[str, Any]) -> dict[str, Any]:
    """Convert a raw ``items`` row into a dict with parsed JSON list fields."""

    item = dict(row)
    for json_column, field in _ITEM_JSON_LIST_COLUMNS.items():
        item[field] = _json_loads_list(item.pop(json_column, None))
    score_raw = item.pop("score_json", None)
    item["score"] = orjson.loads(score_raw) if score_raw else None
    item["explore"] = bool(item.get("explore"))
    return item


def decode_run_row(row: aiosqlite.Row | dict[str, Any]) -> dict[str, Any]:
    run = dict(row)
    metadata_raw = run.pop("metadata_json", None)
    run["metadata"] = orjson.loads(metadata_raw) if metadata_raw else {}
    return run


async def replace_edition(
    db_path: Path,
    report_date: str,
    run_row: dict[str, Any],
    item_rows: list[dict[str, Any]],
) -> None:
    """Upsert one run/items and atomically replace that day's edition_items.

    ``item_rows`` carry the decoded ``items`` column values plus a ``rank``
    key. Used by the pipeline sink.
    """

    await init_web_db(db_path)
    item_columns = _ITEM_COLUMNS
    placeholders = ", ".join("?" for _ in item_columns)
    update_clause = ", ".join(f"{column} = excluded.{column}" for column in item_columns)
    async with _connect(db_path) as db:
        await db.execute(
            """
            INSERT INTO runs (report_date, run_id, generated_at, summary_markdown, brief_zh, metadata_json)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(report_date) DO UPDATE SET
                run_id = excluded.run_id,
                generated_at = excluded.generated_at,
                summary_markdown = excluded.summary_markdown,
                brief_zh = excluded.brief_zh,
                metadata_json = excluded.metadata_json
            """,
            (
                run_row["report_date"],
                run_row["run_id"],
                run_row["generated_at"],
                run_row["summary_markdown"],
                run_row["brief_zh"],
                run_row["metadata_json"],
            ),
        )
        # 不删除旧的个人版：它们可能是上一轮成功生成的 last-known-good
        # 快照。``base_run_id`` 会在读取时把它们与当前公共 run 比对；公共
        # run 换代后旧快照自动降级为不可用，并回退公共版。这样新一轮抓取
        # 或个人物化失败时，历史数据仍可审计，也不会出现“先删后失败”的空窗。
        await db.execute("DELETE FROM edition_items WHERE report_date = ?", (report_date,))
        for rank, item_row in enumerate(item_rows):
            values = [item_row.get(column) for column in item_columns]
            await db.execute(
                f"""
                INSERT INTO items ({", ".join(item_columns)}, last_seen_date)
                VALUES ({placeholders}, ?)
                ON CONFLICT(id) DO UPDATE SET
                    {update_clause},
                    last_seen_date = MAX(
                        COALESCE(items.last_seen_date, ''),
                        excluded.last_seen_date
                    )
                """,
                [*values, report_date],
            )
            await db.execute(
                "INSERT INTO edition_items (report_date, item_id, rank) VALUES (?, ?, ?)",
                (report_date, item_row["id"], rank),
            )
        await db.commit()


async def save_run_localdb(db_path: Path, report_date_str: str, run: NewsRun) -> None:
    """Idempotently mirror one dated edition into the local web database."""

    run_row = run_row_from_newsrun(run, report_date_str)
    item_rows = [item_row_from_candidate(item) for item in run.items]
    try:
        await replace_edition(db_path, report_date_str, run_row, item_rows)
    except (sqlite3.Error, OSError) as exc:
        raise LocalDbError(f"local web database write failed: {exc}") from exc


async def save_run_localdb_for_run(db_path: Path, run: NewsRun) -> None:
    """Convenience wrapper deriving the report date from the run itself."""

    await save_run_localdb(db_path, report_date(run), run)


# ---------------------------------------------------------------------------
# Runs / items queries
# ---------------------------------------------------------------------------


async def get_latest_run(db_path: Path) -> dict[str, Any] | None:
    async with _connect(db_path) as db:
        cursor = await db.execute(
            "SELECT * FROM runs ORDER BY report_date DESC LIMIT 1"
        )
        row = await cursor.fetchone()
    return decode_run_row(row) if row else None


async def get_item(db_path: Path, item_id: str) -> dict[str, Any] | None:
    async with _connect(db_path) as db:
        cursor = await db.execute("SELECT * FROM items WHERE id = ?", (item_id,))
        row = await cursor.fetchone()
    return decode_item_row(row) if row else None


async def get_latest_edition_membership(
    db_path: Path, item_id: str
) -> dict[str, Any] | None:
    """Latest (report_date, rank) membership of one item, if any."""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT report_date, rank FROM edition_items
            WHERE item_id = ?
            ORDER BY report_date DESC, rank ASC
            LIMIT 1
            """,
            (item_id,),
        )
        row = await cursor.fetchone()
    return dict(row) if row else None


async def get_latest_user_edition_membership(
    db_path: Path, user_id: int, item_id: str
) -> dict[str, Any] | None:
    """Latest personal-edition membership for one user and item, if any."""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT e.report_date, e.rank, e.origin,
                   e.reason_json AS personalization_reason_json
            FROM user_edition_items e
            LEFT JOIN user_editions d
              ON d.report_date = e.report_date AND d.user_id = e.user_id
            LEFT JOIN runs r ON r.report_date = e.report_date
            WHERE e.user_id = ? AND e.item_id = ?
              AND (
                d.user_id IS NULL
                OR d.is_complete = 0
                OR (d.is_complete = 1
                    AND (d.base_run_id IS NULL OR d.base_run_id = r.run_id))
              )
            ORDER BY e.report_date DESC, e.rank ASC
            LIMIT 1
            """,
            (user_id, item_id),
        )
        row = await cursor.fetchone()
    if row is None:
        return None
    membership = dict(row)
    membership["personalization_reasons"] = _json_loads_list(
        membership.pop("personalization_reason_json")
    )
    return membership


async def list_latest_edition_items(db_path: Path) -> tuple[str | None, list[dict[str, Any]]]:
    """All items of the newest edition in rank order, plus its report_date."""

    latest = await get_latest_run(db_path)
    if latest is None:
        return None, []
    date = latest["report_date"]
    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT e.report_date, e.rank, i.*
            FROM edition_items e JOIN items i ON i.id = e.item_id
            WHERE e.report_date = ?
            ORDER BY e.rank ASC, e.item_id ASC
            """,
            (date,),
        )
        rows = await cursor.fetchall()
    items = []
    for row in rows:
        item = decode_item_row(row)
        item["report_date"] = row["report_date"]
        item["rank"] = row["rank"]
        items.append(item)
    return date, items


async def list_edition_page(
    db_path: Path,
    *,
    after: tuple[str, int, str] | None,
    limit: int,
) -> list[dict[str, Any]]:
    """One page of edition items in global order (date desc, rank asc).

    ``after`` is the (report_date, rank, item_id) key of the last row of the
    previous page; pass ``None`` for the first page.
    """

    query = """
        SELECT e.report_date, e.rank, i.*
        FROM edition_items e JOIN items i ON i.id = e.item_id
    """
    params: list[Any] = []
    if after is not None:
        query += """
        WHERE e.report_date < ?
           OR (e.report_date = ? AND (e.rank > ? OR (e.rank = ? AND e.item_id > ?)))
        """
        params.extend([after[0], after[0], after[1], after[1], after[2]])
    query += " ORDER BY e.report_date DESC, e.rank ASC, e.item_id ASC LIMIT ?"
    params.append(limit)
    async with _connect(db_path) as db:
        cursor = await db.execute(query, params)
        rows = await cursor.fetchall()
    items = []
    for row in rows:
        item = decode_item_row(row)
        item["report_date"] = row["report_date"]
        item["rank"] = row["rank"]
        items.append(item)
    return items


async def list_items_by_ids(db_path: Path, item_ids: list[str]) -> list[dict[str, Any]]:
    """Fetch items by id, attaching their latest edition rank/report_date."""

    if not item_ids:
        return []
    placeholders = ", ".join("?" for _ in item_ids)
    async with _connect(db_path) as db:
        cursor = await db.execute(
            f"SELECT * FROM items WHERE id IN ({placeholders})", item_ids
        )
        rows = await cursor.fetchall()
    items = [decode_item_row(row) for row in rows]
    for item in items:
        membership = await get_latest_edition_membership(db_path, item["id"])
        item["report_date"] = membership["report_date"] if membership else None
        item["rank"] = membership["rank"] if membership else None
    return items


async def item_stats(
    db_path: Path,
    item_ids: list[str],
    *,
    user_id: int | None = None,
) -> dict[str, dict[str, Any]]:
    """Per-item counts, recent-comment previews, and requesting-user state."""

    stats = {
        item_id: {
            "like_count": 0,
            "dislike_count": 0,
            "favorite_count": 0,
            "comment_count": 0,
            "comment_preview": [],
            "my_feedback": [],
            "is_favorite": False,
        }
        for item_id in item_ids
    }
    if not item_ids:
        return stats
    placeholders = ", ".join("?" for _ in item_ids)
    async with _connect(db_path) as db:
        cursor = await db.execute(
            f"""
            SELECT item_id, signal, COUNT(*) AS n FROM feedback
            WHERE item_id IN ({placeholders}) AND signal IN ('like', 'dislike')
            GROUP BY item_id, signal
            """,
            item_ids,
        )
        for row in await cursor.fetchall():
            key = "like_count" if row["signal"] == "like" else "dislike_count"
            stats[row["item_id"]][key] = row["n"]
        cursor = await db.execute(
            f"""
            SELECT item_id, COUNT(*) AS n FROM favorites
            WHERE item_id IN ({placeholders})
            GROUP BY item_id
            """,
            item_ids,
        )
        for row in await cursor.fetchall():
            stats[row["item_id"]]["favorite_count"] = row["n"]
        # Rank all requested comments in one query so a signal page never
        # opens one connection/query per item.  We first select each item's
        # newest three, then reverse that slice for chronological display.
        # ``id`` makes both choices deterministic when timestamps tie.
        cursor = await db.execute(
            f"""
            WITH ranked_comments AS (
                SELECT c.id, c.item_id, c.user_id, c.body, c.created_at,
                       c.parent_id,
                       COUNT(*) OVER (PARTITION BY c.item_id) AS comment_count,
                       ROW_NUMBER() OVER (
                           PARTITION BY c.item_id
                           ORDER BY c.created_at DESC, c.id DESC
                       ) AS newest_rank
                FROM comments c
                WHERE c.item_id IN ({placeholders})
            )
            SELECT c.id, c.item_id, c.user_id, c.body, c.created_at,
                   c.parent_id, c.comment_count,
                   u.nickname, u.avatar_version,
                   pu.nickname AS reply_to_nickname
            FROM ranked_comments c
            LEFT JOIN users u ON u.id = c.user_id
            LEFT JOIN comments p ON p.id = c.parent_id
            LEFT JOIN users pu ON pu.id = p.user_id
            WHERE c.newest_rank <= 3
            ORDER BY c.item_id ASC, c.created_at ASC, c.id ASC
            """,
            item_ids,
        )
        for row in await cursor.fetchall():
            item_stat = stats[row["item_id"]]
            item_stat["comment_count"] = row["comment_count"]
            item_stat["comment_preview"].append(
                {
                    "id": row["id"],
                    "user_id": row["user_id"],
                    "nickname": row["nickname"],
                    "avatar_version": row["avatar_version"],
                    "body": row["body"],
                    "parent_id": row["parent_id"],
                    "reply_to_nickname": row["reply_to_nickname"],
                    "created_at": row["created_at"],
                }
            )
        if user_id is not None:
            cursor = await db.execute(
                f"""
                SELECT item_id, signal FROM feedback
                WHERE user_id = ? AND item_id IN ({placeholders})
                """,
                [user_id, *item_ids],
            )
            for row in await cursor.fetchall():
                stats[row["item_id"]]["my_feedback"].append(row["signal"])
            cursor = await db.execute(
                f"""
                SELECT item_id FROM favorites
                WHERE user_id = ? AND item_id IN ({placeholders})
                """,
                [user_id, *item_ids],
            )
            for row in await cursor.fetchall():
                stats[row["item_id"]]["is_favorite"] = True
    return stats


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------


class RegistrationRequestLimitReached(RuntimeError):
    """Raised when an IP address has exhausted its application allowance."""


class RegistrationRequestAlreadyResolved(RuntimeError):
    """Raised when an administrator reviews a non-pending application."""


class RegistrationRequestUserExists(RuntimeError):
    """Raised when an account appeared while an application was submitted."""


async def create_user(db_path: Path, nickname: str, *, token: str) -> dict[str, Any]:
    """Insert a non-reserved user; reject reserved or duplicate nicknames.

    The HTTP registration route applies the separate exact-name allowlist.
    Keeping that admission rule out of this storage primitive lets migrations
    and tests construct historical users, which must remain able to log in.
    """

    ensure_nickname_allowed(nickname)
    await init_web_db(db_path)
    created_at = _utc_now()
    async with _connect(db_path) as db:
        cursor = await db.execute(
            "INSERT INTO users (nickname, token, created_at) VALUES (?, ?, ?)",
            (nickname, token, created_at),
        )
        await db.commit()
        user_id = cursor.lastrowid
    return {
        "id": user_id,
        "nickname": nickname,
        "token": token,
        "password_hash": None,
        "is_admin": False,
        "created_at": created_at,
    }


async def create_or_get_user(
    db_path: Path, nickname: str, *, token: str
) -> dict[str, Any]:
    """Atomically return an existing user or create it with ``token``.

    This is the HTTP self-registration primitive. It prevents concurrent first
    requests for an allowlisted nickname from turning the losing insert into a
    500 response. If an older pending request exists because the allowlist was
    changed, allowlist admission resolves that request at the same time.
    """

    ensure_nickname_allowed(nickname)
    await init_web_db(db_path)
    async with _connect(db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            cursor = await db.execute(
                "SELECT * FROM users WHERE nickname = ?", (nickname,)
            )
            row = await cursor.fetchone()
            if row is not None:
                await db.commit()
                return _decode_user_row(row)

            created_at = _utc_now()
            cursor = await db.execute(
                "INSERT INTO users (nickname, token, created_at) VALUES (?, ?, ?)",
                (nickname, token, created_at),
            )
            user_id = int(cursor.lastrowid)
            await db.execute(
                """
                UPDATE user_registration_requests
                SET status = 'approved', resolved_at = ?, user_id = ?
                WHERE nickname = ? AND status = 'pending'
                """,
                (created_at, user_id, nickname),
            )
            await db.commit()
            return {
                "id": user_id,
                "nickname": nickname,
                "token": token,
                "password_hash": None,
                "profile_text": None,
                "profile_updated_at": None,
                "profile_feedback_cursor": 0,
                "is_admin": False,
                "avatar_version": None,
                "created_at": created_at,
            }
        except BaseException:
            await db.rollback()
            raise


def _decode_user_row(row: aiosqlite.Row) -> dict[str, Any]:
    user = dict(row)
    user["is_admin"] = bool(user.get("is_admin", 0))
    return user


async def get_user_by_token(db_path: Path, token: str) -> dict[str, Any] | None:
    async with _connect(db_path) as db:
        cursor = await db.execute("SELECT * FROM users WHERE token = ?", (token,))
        row = await cursor.fetchone()
    return _decode_user_row(row) if row else None


async def get_user_by_nickname(db_path: Path, nickname: str) -> dict[str, Any] | None:
    async with _connect(db_path) as db:
        cursor = await db.execute("SELECT * FROM users WHERE nickname = ?", (nickname,))
        row = await cursor.fetchone()
    return _decode_user_row(row) if row else None


async def list_users(db_path: Path) -> list[dict[str, Any]]:
    """Return every registered user in stable creation order."""

    async with _connect(db_path) as db:
        cursor = await db.execute("SELECT * FROM users ORDER BY id ASC")
        rows = await cursor.fetchall()
    return [_decode_user_row(row) for row in rows]


async def set_initial_user_password(
    db_path: Path,
    user_id: int,
    *,
    password_hash: str,
    allow_admin_setup: bool = False,
) -> tuple[str, dict[str, Any] | None]:
    """Atomically set a missing password and rotate the user's session token.

    Returns ``(status, user)`` where status is one of ``set``,
    ``already_set``, ``admin_authorization_required``, or ``missing``.  A
    concurrent caller that loses the first-set race receives ``already_set``
    and must authenticate against the winning hash before any cookie is
    issued.  Administrator accounts need an existing user session or the
    shared recovery session; the data-layer recheck closes a promotion race.
    """

    if not password_hash:
        raise ValueError("password_hash is required")
    await init_web_db(db_path)
    async with _connect(db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            cursor = await db.execute("SELECT * FROM users WHERE id = ?", (user_id,))
            row = await cursor.fetchone()
            if row is None:
                await db.rollback()
                return "missing", None
            if row["password_hash"]:
                await db.commit()
                return "already_set", _decode_user_row(row)
            if bool(row["is_admin"]) and not allow_admin_setup:
                await db.rollback()
                return "admin_authorization_required", _decode_user_row(row)

            await db.execute(
                "UPDATE users SET password_hash = ?, token = ? WHERE id = ?",
                (password_hash, new_user_token(), user_id),
            )
            cursor = await db.execute("SELECT * FROM users WHERE id = ?", (user_id,))
            updated = await cursor.fetchone()
            await db.commit()
        except BaseException:
            await db.rollback()
            raise
    return "set", _decode_user_row(updated)


async def set_user_admin(
    db_path: Path,
    user_id: int,
    *,
    is_admin: bool,
    rotate_token_on_promotion: bool = True,
) -> dict[str, Any] | None:
    """Change one user's administrator role and return the updated row.

    Promoting an account rotates its ordinary login token by default.  The
    nickname login endpoint deliberately refuses to reissue an administrator's
    token unless the caller already owns that user session or has first
    authenticated with the shared administrator password.  Rotating here
    therefore invalidates any nickname-only sessions that may have been issued
    before the account carried elevated privileges.
    """

    await init_web_db(db_path)
    async with _connect(db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            cursor = await db.execute("SELECT * FROM users WHERE id = ?", (user_id,))
            row = await cursor.fetchone()
            if row is None:
                await db.rollback()
                return None

            was_admin = bool(row["is_admin"])
            rotate_token = is_admin and not was_admin and rotate_token_on_promotion
            if rotate_token:
                await db.execute(
                    "UPDATE users SET is_admin = 1, token = ? WHERE id = ?",
                    (new_user_token(), user_id),
                )
            else:
                await db.execute(
                    "UPDATE users SET is_admin = ? WHERE id = ?",
                    (int(is_admin), user_id),
                )

            cursor = await db.execute("SELECT * FROM users WHERE id = ?", (user_id,))
            updated = await cursor.fetchone()
            await db.commit()
        except BaseException:
            await db.rollback()
            raise
    return _decode_user_row(updated)


async def set_user_avatar(
    db_path: Path,
    user_id: int,
    *,
    data: bytes,
    content_type: str,
    version: str,
) -> str | None:
    """Store this user's single avatar, replacing any previous one.

    Returns the stored version, or None when the account no longer exists (an
    administrator may delete it between authentication and this write).  The
    blob row and the ``users.avatar_version`` hint are written in one
    transaction, so the hint can never advertise a blob that is absent.
    """

    await init_web_db(db_path)
    updated_at = _utc_now()
    async with _connect(db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            cursor = await db.execute("SELECT 1 FROM users WHERE id = ?", (user_id,))
            if await cursor.fetchone() is None:
                await db.rollback()
                return None
            await db.execute(
                """
                INSERT INTO user_avatars
                    (user_id, content_type, byte_size, version, data, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    content_type = excluded.content_type,
                    byte_size = excluded.byte_size,
                    version = excluded.version,
                    data = excluded.data,
                    updated_at = excluded.updated_at
                """,
                (user_id, content_type, len(data), version, data, updated_at),
            )
            await db.execute(
                "UPDATE users SET avatar_version = ? WHERE id = ?",
                (version, user_id),
            )
            await db.commit()
        except BaseException:
            await db.rollback()
            raise
    return version


async def get_user_avatar(db_path: Path, user_id: int) -> dict[str, Any] | None:
    """Return one user's avatar for serving, or None when unset.

    ``user_avatars`` is the sole source of truth here: the
    ``users.avatar_version`` hint is deliberately not consulted, so a drifted
    hint degrades to a 404 (the frontend falls back to its initial-letter
    badge) instead of serving bytes under a version that does not describe
    them.
    """

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT content_type, byte_size, version, data, updated_at
            FROM user_avatars WHERE user_id = ?
            """,
            (user_id,),
        )
        row = await cursor.fetchone()
    if row is None:
        return None
    avatar = dict(row)
    avatar["data"] = bytes(avatar["data"])
    return avatar


async def delete_user_avatar(db_path: Path, user_id: int) -> bool:
    """Remove this user's avatar; False when there was nothing to remove."""

    await init_web_db(db_path)
    async with _connect(db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            cursor = await db.execute(
                "DELETE FROM user_avatars WHERE user_id = ?", (user_id,)
            )
            removed = cursor.rowcount == 1
            # 无条件清标记：即使 blob 本来就不存在，也顺手修好残留的脏标记。
            await db.execute(
                "UPDATE users SET avatar_version = NULL WHERE id = ?", (user_id,)
            )
            await db.commit()
        except BaseException:
            await db.rollback()
            raise
    return removed


async def avatar_storage_totals(db_path: Path) -> dict[str, int]:
    """Avatar count and total stored bytes, for the admin panel."""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT COUNT(*) AS avatars, COALESCE(SUM(byte_size), 0) AS avatar_bytes
            FROM user_avatars
            """
        )
        row = await cursor.fetchone()
    return {"avatars": int(row["avatars"]), "avatar_bytes": int(row["avatar_bytes"])}


_REGISTRATION_REQUEST_COLUMNS = """
    id, nickname, ip_address, status, created_at, resolved_at, user_id
"""


def _decode_registration_request_row(
    row: aiosqlite.Row, *, rejection_count: int | None = None
) -> dict[str, Any]:
    request = dict(row)
    if rejection_count is not None:
        request["rejection_count"] = rejection_count
    elif "rejection_count" in request:
        request["rejection_count"] = int(request["rejection_count"])
    return request


async def submit_registration_request(
    db_path: Path,
    nickname: str,
    *,
    ip_address: str,
    max_rejections: int = MAX_REGISTRATION_REJECTIONS_PER_IP,
) -> dict[str, Any]:
    """Create or return the pending application for ``nickname``.

    Only one pending row may exist for a nickname. Repeated submissions return
    that row without changing its original source IP or creation time. The IP
    rejection count and insert are protected by one immediate transaction, so
    concurrent requests cannot slip past the rejection ceiling.
    """

    ensure_nickname_allowed(nickname)
    ip_address = normalize_registration_ip_address(ip_address)
    await init_web_db(db_path)
    async with _connect(db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            # Close the small race between the route's account lookup and this
            # write. The caller can re-fetch the user and continue as a login.
            cursor = await db.execute(
                "SELECT 1 FROM users WHERE nickname = ?", (nickname,)
            )
            if await cursor.fetchone() is not None:
                raise RegistrationRequestUserExists(nickname)

            cursor = await db.execute(
                f"""
                SELECT {_REGISTRATION_REQUEST_COLUMNS}
                FROM user_registration_requests
                WHERE nickname = ? AND status = 'pending'
                """,
                (nickname,),
            )
            existing = await cursor.fetchone()

            cursor = await db.execute(
                """
                SELECT COUNT(*) AS n
                FROM user_registration_requests
                WHERE ip_address = ? AND status = 'rejected'
                """,
                (ip_address,),
            )
            rejection_count = int((await cursor.fetchone())["n"])
            if existing is not None and existing["ip_address"] == ip_address:
                await db.commit()
                return _decode_registration_request_row(
                    existing, rejection_count=rejection_count
                )
            if rejection_count >= max_rejections:
                raise RegistrationRequestLimitReached(
                    f"IP address has {rejection_count} rejected applications"
                )
            if existing is not None:
                # A nickname has one global pending application. Do not reveal
                # or replace its original IP when another allowed peer retries
                # the same name.
                cursor = await db.execute(
                    """
                    SELECT COUNT(*) AS n
                    FROM user_registration_requests
                    WHERE ip_address = ? AND status = 'rejected'
                    """,
                    (existing["ip_address"],),
                )
                existing_rejections = int((await cursor.fetchone())["n"])
                await db.commit()
                return _decode_registration_request_row(
                    existing, rejection_count=existing_rejections
                )

            created_at = _utc_now()
            cursor = await db.execute(
                """
                INSERT INTO user_registration_requests
                    (nickname, ip_address, status, created_at)
                VALUES (?, ?, 'pending', ?)
                """,
                (nickname, ip_address, created_at),
            )
            request_id = int(cursor.lastrowid)
            await db.commit()
            return {
                "id": request_id,
                "nickname": nickname,
                "ip_address": ip_address,
                "status": "pending",
                "created_at": created_at,
                "resolved_at": None,
                "user_id": None,
                "rejection_count": rejection_count,
            }
        except BaseException:
            await db.rollback()
            raise


async def list_pending_registration_requests(
    db_path: Path,
) -> list[dict[str, Any]]:
    """Return the administrator's pending registration queue, oldest first."""

    await init_web_db(db_path)
    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT rr.id, rr.nickname, rr.ip_address, rr.status,
                   rr.created_at, rr.resolved_at, rr.user_id,
                   (
                       SELECT COUNT(*)
                       FROM user_registration_requests rejected
                       WHERE rejected.ip_address = rr.ip_address
                         AND rejected.status = 'rejected'
                   ) AS rejection_count
            FROM user_registration_requests rr
            WHERE rr.status = 'pending'
            ORDER BY rr.created_at ASC, rr.id ASC
            """
        )
        rows = await cursor.fetchall()
    return [_decode_registration_request_row(row) for row in rows]


async def _resolve_registration_request(
    db_path: Path,
    request_id: int,
    *,
    decision: str,
    token: str | None = None,
) -> dict[str, Any] | None:
    """Resolve a pending request atomically, optionally creating its user."""

    if decision not in {"approved", "rejected"}:
        raise ValueError("decision must be approved or rejected")
    if decision == "approved" and not token:
        raise ValueError("an approval requires a user token")

    await init_web_db(db_path)
    async with _connect(db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            cursor = await db.execute(
                f"""
                SELECT {_REGISTRATION_REQUEST_COLUMNS}
                FROM user_registration_requests
                WHERE id = ?
                """,
                (request_id,),
            )
            request = await cursor.fetchone()
            if request is None:
                await db.rollback()
                return None
            if request["status"] != "pending":
                raise RegistrationRequestAlreadyResolved(
                    f"registration request {request_id} is {request['status']}"
                )

            resolved_at = _utc_now()
            user_id: int | None = None
            if decision == "approved":
                nickname = str(request["nickname"])
                ensure_nickname_allowed(nickname)
                cursor = await db.execute(
                    "SELECT id FROM users WHERE nickname = ?", (nickname,)
                )
                user = await cursor.fetchone()
                if user is None:
                    cursor = await db.execute(
                        """
                        INSERT INTO users (nickname, token, created_at)
                        VALUES (?, ?, ?)
                        """,
                        (nickname, token, resolved_at),
                    )
                    user_id = int(cursor.lastrowid)
                else:
                    user_id = int(user["id"])

            cursor = await db.execute(
                """
                UPDATE user_registration_requests
                SET nickname = CASE
                        WHEN ? = 'rejected' THEN ?
                        ELSE nickname
                    END,
                    status = ?, resolved_at = ?, user_id = ?
                WHERE id = ? AND status = 'pending'
                """,
                (
                    decision,
                    REDACTED_REGISTRATION_NICKNAME,
                    decision,
                    resolved_at,
                    user_id,
                    request_id,
                ),
            )
            if cursor.rowcount != 1:
                raise RegistrationRequestAlreadyResolved(
                    f"registration request {request_id} changed during review"
                )

            cursor = await db.execute(
                """
                SELECT COUNT(*) AS n
                FROM user_registration_requests
                WHERE ip_address = ? AND status = 'rejected'
                """,
                (request["ip_address"],),
            )
            rejection_count = int((await cursor.fetchone())["n"])
            cursor = await db.execute(
                f"""
                SELECT {_REGISTRATION_REQUEST_COLUMNS}
                FROM user_registration_requests
                WHERE id = ?
                """,
                (request_id,),
            )
            resolved = await cursor.fetchone()
            await db.commit()
            result = _decode_registration_request_row(
                resolved, rejection_count=rejection_count
            )
            # The admin just acted on this nickname and may show it in a toast,
            # but the durable rejected row keeps only the IP ledger required by
            # the rejection ceiling.
            if decision == "rejected":
                result["nickname"] = request["nickname"]
            return result
        except BaseException:
            await db.rollback()
            raise


async def approve_registration_request(
    db_path: Path, request_id: int, *, token: str
) -> dict[str, Any] | None:
    """Approve one pending request and create/link its account atomically."""

    return await _resolve_registration_request(
        db_path, request_id, decision="approved", token=token
    )


async def reject_registration_request(
    db_path: Path, request_id: int
) -> dict[str, Any] | None:
    """Reject one pending request and increment its source IP's durable count."""

    return await _resolve_registration_request(
        db_path, request_id, decision="rejected"
    )


async def record_user_login(
    db_path: Path,
    user_id: int,
    *,
    ip_address: str,
    analytics_visitor_hash: str | None = None,
    analytics_session_hash: str | None = None,
) -> dict[str, Any] | None:
    """Append one successful nickname login event.

    Login history is intentionally event-based rather than aggregated by IP:
    operators can see every login in chronological context, including repeated
    use of the same address.  The conditional ``INSERT ... SELECT`` avoids an
    orphan if an administrator deleted the user immediately before this write.
    """

    logged_in_at = _utc_now()
    async with _connect(db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            cursor = await db.execute(
                """
                INSERT INTO user_login_history (user_id, ip_address, logged_in_at)
                SELECT id, ?, ? FROM users WHERE id = ?
                """,
                (ip_address, logged_in_at, user_id),
            )
            login_id = cursor.lastrowid if cursor.rowcount == 1 else None
            if login_id is None:
                await db.rollback()
                return None
            if analytics_visitor_hash and analytics_session_hash:
                # Attribute only anonymous views in this exact browser session.
                # Existing rows owned by another account are never overwritten.
                await db.execute(
                    """
                    UPDATE page_view_events
                    SET user_id = ?
                    WHERE user_id IS NULL
                      AND visitor_hash = ?
                      AND session_hash = ?
                    """,
                    (user_id, analytics_visitor_hash, analytics_session_hash),
                )
            await db.commit()
        except BaseException:
            await db.rollback()
            raise
    return {
        "id": login_id,
        "user_id": user_id,
        "ip_address": ip_address,
        "logged_in_at": logged_in_at,
    }


async def list_user_login_history(
    db_path: Path, user_id: int
) -> list[dict[str, Any]]:
    """Return every login event for one user, newest first."""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT id, user_id, ip_address, logged_in_at
            FROM user_login_history
            WHERE user_id = ?
            ORDER BY logged_in_at DESC, id DESC
            """,
            (user_id,),
        )
        rows = await cursor.fetchall()
    return [dict(row) for row in rows]


async def record_page_view(
    db_path: Path,
    *,
    event_id: str,
    user_id: int | None,
    visitor_hash: str,
    session_hash: str,
    path: str,
    analytics_timezone: str,
    created_at: str | None = None,
) -> bool:
    """Idempotently append one anonymous or authenticated page view.

    The raw cookie tokens never reach this layer.  ``event_id`` is globally
    unique so a keepalive retry cannot inflate PV.  If an account disappears
    while an authenticated request waits for SQLite's write lock, the page view
    is retained as anonymous rather than leaving an orphaned user id.
    """

    observed_at = created_at or _utc_now()
    analytics_date = _analytics_date(observed_at, analytics_timezone)
    async with _connect(db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            effective_user_id = user_id
            if effective_user_id is not None and not await _user_exists_in_write_transaction(
                db, effective_user_id
            ):
                effective_user_id = None
            cursor = await db.execute(
                """
                INSERT OR IGNORE INTO page_view_events (
                    event_id, user_id, visitor_hash, session_hash, path,
                    created_at, analytics_date
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    effective_user_id,
                    visitor_hash,
                    session_hash,
                    path,
                    observed_at,
                    analytics_date,
                ),
            )
            recorded = cursor.rowcount > 0
            await db.commit()
            return recorded
        except BaseException:
            await db.rollback()
            raise


async def delete_user(db_path: Path, user_id: int) -> bool:
    """Atomically erase one user and all rows owned by that user.

    The historical schema does not declare foreign keys, so every dependent
    table is handled explicitly.  Cross-user article-comment replies are
    retained as the other author's data but detached from a deleted parent;
    board threads are standalone units, so a deleted user's post and every
    reply beneath it are removed together. Notifications pointing at comments
    written by the deleted user are removed before those comments.
    Canonical sources are global: only source rows that became unreferenced as
    a result of this deletion are removed.
    """

    await init_web_db(db_path)
    async with _connect(db_path) as db:
        # Make deletion of credentials and IP addresses overwrite SQLite cells
        # where supported.  The WAL is not checkpointed here because active web
        # readers may hold snapshots; normal checkpointing will reclaim it.
        await db.execute("PRAGMA secure_delete=ON")
        await db.execute("BEGIN IMMEDIATE")
        try:
            cursor = await db.execute(
                "SELECT nickname FROM users WHERE id = ?", (user_id,)
            )
            user = await cursor.fetchone()
            if user is None:
                await db.rollback()
                return False

            await db.execute(
                """
                CREATE TEMP TABLE deleted_user_source_ids (
                    source_id INTEGER PRIMARY KEY
                ) WITHOUT ROWID
                """
            )
            await db.execute(
                """
                INSERT OR IGNORE INTO deleted_user_source_ids (source_id)
                SELECT source_id FROM user_sources
                WHERE user_id = ? AND source_id IS NOT NULL
                """,
                (user_id,),
            )

            # comment_id identifies the actor's article comment or board reply;
            # type scopes those independent integer id spaces. Also match the
            # denormalized nickname to scrub any legacy orphan.
            await db.execute(
                """
                DELETE FROM notifications
                WHERE user_id = ?
                   OR (
                       type = 'comment_reply'
                       AND comment_id IN (
                           SELECT id FROM comments WHERE user_id = ?
                       )
                   )
                   OR (
                       type = 'board_reply'
                       AND comment_id IN (
                           SELECT r.id
                           FROM board_replies r
                           LEFT JOIN board_posts p ON p.id = r.post_id
                           WHERE r.user_id = ? OR p.user_id = ?
                       )
                   )
                   OR actor_nickname = ?
                """,
                (user_id, user_id, user_id, user_id, user["nickname"]),
            )
            await db.execute(
                """
                UPDATE comments
                SET parent_id = NULL
                WHERE user_id != ?
                  AND parent_id IN (
                      SELECT id FROM comments WHERE user_id = ?
                  )
                """,
                (user_id, user_id),
            )

            # Board posts are standalone discussion threads.  A deleted user
            # owns both posts and replies; remove replies first so no reply is
            # left pointing at a thread that is about to disappear.  Replies
            # written by other users under the deleted user's posts are part
            # of that thread and are removed with it as well.
            await db.execute(
                """
                UPDATE board_replies
                SET parent_id = NULL
                WHERE parent_id IN (
                    SELECT id FROM board_replies WHERE user_id = ?
                )
                """,
                (user_id,),
            )
            await db.execute(
                """
                DELETE FROM board_replies
                WHERE user_id = ?
                   OR post_id IN (
                       SELECT id FROM board_posts WHERE user_id = ?
                   )
                """,
                (user_id, user_id),
            )
            await db.execute(
                "DELETE FROM board_posts WHERE user_id = ?", (user_id,)
            )

            for table in (
                "page_view_events",
                "interaction_events",
                "feedback",
                "favorites",
                "comments",
                "user_topic_weights",
                "source_requests",
                "user_sources",
                "user_interest_subscriptions",
                "user_edition_items",
                "user_editions",
                "user_login_history",
                "user_avatars",
            ):
                await db.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))

            # Approved applications contain the account's nickname and source
            # IP, so they are part of the user's erasable data. Rejected rows
            # must retain their IP/status for the abuse-prevention limit, but
            # no longer need the deleted user's nickname.
            await db.execute(
                """
                DELETE FROM user_registration_requests
                WHERE user_id = ? AND status = 'approved'
                """,
                (user_id,),
            )
            await db.execute(
                """
                UPDATE user_registration_requests
                SET nickname = '[deleted]'
                WHERE status = 'rejected' AND nickname = ?
                """,
                (user["nickname"],),
            )

            # Preserve shared canonical sources, but do not retain a deleted
            # user's private URL/name when no surviving subscription uses it.
            await db.execute(
                """
                DELETE FROM canonical_sources
                WHERE id IN (SELECT source_id FROM deleted_user_source_ids)
                  AND NOT EXISTS (
                      SELECT 1 FROM user_sources us
                      WHERE us.source_id = canonical_sources.id
                  )
                """
            )
            cursor = await db.execute("DELETE FROM users WHERE id = ?", (user_id,))
            if cursor.rowcount != 1:
                raise sqlite3.IntegrityError("user changed during deletion")
            await db.commit()
            return True
        except BaseException:
            await db.rollback()
            raise


async def user_stats(db_path: Path, user_id: int) -> dict[str, int]:
    interaction_cutoff = _interaction_analytics_cutoff()
    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT signal, COUNT(*) AS n FROM feedback
            WHERE user_id = ?
            GROUP BY signal
            """,
            (user_id,),
        )
        counts = {row["signal"]: row["n"] for row in await cursor.fetchall()}
        cursor = await db.execute(
            "SELECT COUNT(*) AS n FROM favorites WHERE user_id = ?", (user_id,)
        )
        favorite_row = await cursor.fetchone()
        cursor = await db.execute(
            """
            SELECT event_type, COUNT(*) AS n
            FROM interaction_events
            WHERE user_id = ? AND created_at >= ?
            GROUP BY event_type
            """,
            (user_id, interaction_cutoff),
        )
        interaction_counts = {
            row["event_type"]: int(row["n"]) for row in await cursor.fetchall()
        }
    like_count = counts.get("like", 0)
    dislike_count = counts.get("dislike", 0)
    click_count = counts.get("click", 0)
    return {
        "feedback_count": like_count + dislike_count + click_count,
        "like_count": like_count,
        "dislike_count": dislike_count,
        "click_count": click_count,
        "original_open_count_30d": interaction_counts.get("original_open", 0),
        "expand_count_30d": interaction_counts.get("expand", 0),
        "favorite_count": favorite_row["n"] if favorite_row else 0,
    }


async def update_user_profile(
    db_path: Path, user_id: int, *, profile_text: str, cursor: int
) -> None:
    async with _connect(db_path) as db:
        await db.execute(
            """
            UPDATE users
            SET profile_text = ?, profile_updated_at = ?, profile_feedback_cursor = ?
            WHERE id = ?
            """,
            (profile_text, _utc_now(), cursor, user_id),
        )
        await db.commit()


# ---------------------------------------------------------------------------
# Feedback
# ---------------------------------------------------------------------------


async def _require_item_in_write_transaction(
    db: aiosqlite.Connection,
    item_id: str,
) -> None:
    """Recheck an item after taking the write lock used by interaction APIs."""

    cursor = await db.execute("SELECT 1 FROM items WHERE id = ?", (item_id,))
    if await cursor.fetchone() is None:
        raise StaleContentError("item no longer exists")


async def _user_exists_in_write_transaction(
    db: aiosqlite.Connection,
    user_id: int,
) -> bool:
    """Recheck identity after taking the interaction write lock."""

    cursor = await db.execute("SELECT 1 FROM users WHERE id = ?", (user_id,))
    return await cursor.fetchone() is not None


async def add_feedback(
    db_path: Path,
    user_id: int,
    item_id: str,
    signal: str,
    *,
    require_item: bool = False,
) -> bool:
    """Insert one feedback row; False when it already existed (idempotent)."""

    async with _connect(db_path) as db:
        if require_item:
            await db.execute("BEGIN IMMEDIATE")
            await _require_item_in_write_transaction(db, item_id)
        cursor = await db.execute(
            """
            INSERT OR IGNORE INTO feedback (user_id, item_id, signal, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (user_id, item_id, signal, _utc_now()),
        )
        await db.commit()
        return cursor.rowcount > 0


async def record_original_open(
    db_path: Path,
    user_id: int,
    item_id: str,
    *,
    ema_lambda: float = FEEDBACK_EMA_LAMBDA,
    require_item: bool = False,
) -> bool | None:
    """Record one raw open and its idempotent weak feedback atomically.

    Every call appends one ``original_open`` event.  The ``click`` feedback
    row remains unique per user/item and only its first insertion changes the
    topic profile.  Event insertion, feedback insertion, and the exact profile
    replay share one transaction so callers never observe a partial click.

    Returns ``True`` when this call inserted the weak feedback row, ``False``
    when only a repeated raw event was added, and ``None`` if the user was
    deleted before the transaction acquired its lock.
    """

    if not 0.0 < ema_lambda <= 1.0:
        raise ValueError("ema_lambda must be in (0, 1]")
    now = _utc_now()
    async with _connect(db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            if not await _user_exists_in_write_transaction(db, user_id):
                await db.rollback()
                return None
            if require_item:
                await _require_item_in_write_transaction(db, item_id)
            feedback_cursor = await db.execute(
                """
                INSERT OR IGNORE INTO feedback
                    (user_id, item_id, signal, created_at)
                VALUES (?, ?, 'click', ?)
                """,
                (user_id, item_id, now),
            )
            feedback_added = feedback_cursor.rowcount > 0
            legacy_feedback_id = (
                int(feedback_cursor.lastrowid) if feedback_added else None
            )
            await db.execute(
                """
                INSERT INTO interaction_events (
                    user_id, item_id, event_type, created_at, legacy_feedback_id
                )
                VALUES (?, ?, 'original_open', ?, ?)
                """,
                (user_id, item_id, now, legacy_feedback_id),
            )
            if feedback_added:
                await _rebuild_user_topic_weights_in_connection(
                    db,
                    user_id,
                    ema_lambda=ema_lambda,
                )
            await db.commit()
            return feedback_added
        except BaseException:
            await db.rollback()
            raise


async def record_interaction_event(
    db_path: Path,
    user_id: int,
    item_id: str,
    event_type: str,
    *,
    require_item: bool = False,
) -> int | None:
    """Append one raw event; return ``None`` if its user was just deleted."""

    if event_type not in _INTERACTION_EVENT_TYPES:
        raise ValueError(f"unsupported interaction event type: {event_type}")
    async with _connect(db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            if not await _user_exists_in_write_transaction(db, user_id):
                await db.rollback()
                return None
            if require_item:
                await _require_item_in_write_transaction(db, item_id)
            cursor = await db.execute(
                """
                INSERT INTO interaction_events
                    (user_id, item_id, event_type, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (user_id, item_id, event_type, _utc_now()),
            )
            event_id = int(cursor.lastrowid)
            await db.commit()
            return event_id
        except BaseException:
            await db.rollback()
            raise


async def remove_feedback(
    db_path: Path, user_id: int, item_id: str, signal: str
) -> bool:
    """Delete one feedback row; False when it did not exist."""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            "DELETE FROM feedback WHERE user_id = ? AND item_id = ? AND signal = ?",
            (user_id, item_id, signal),
        )
        await db.commit()
        return cursor.rowcount > 0


async def set_user_feedback(
    db_path: Path,
    user_id: int,
    item_id: str,
    signal: str,
    *,
    on: bool,
    require_item: bool = False,
) -> list[str]:
    """Atomically set one like/dislike and return the user's current signals.

    The opposite strong signal is removed in the same ``BEGIN IMMEDIATE``
    transaction as the target insert/delete. This prevents two browser tabs
    from leaving both ``like`` and ``dislike`` rows behind.
    """

    if signal not in {"like", "dislike"}:
        raise ValueError("set_user_feedback only accepts like/dislike")
    opposite = "dislike" if signal == "like" else "like"
    async with _connect(db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        if require_item:
            await _require_item_in_write_transaction(db, item_id)
        await db.execute(
            "DELETE FROM feedback WHERE user_id = ? AND item_id = ? AND signal = ?",
            (user_id, item_id, opposite),
        )
        if on:
            await db.execute(
                """
                INSERT OR IGNORE INTO feedback (user_id, item_id, signal, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (user_id, item_id, signal, _utc_now()),
            )
        else:
            await db.execute(
                "DELETE FROM feedback WHERE user_id = ? AND item_id = ? AND signal = ?",
                (user_id, item_id, signal),
            )
        cursor = await db.execute(
            "SELECT signal FROM feedback WHERE user_id = ? AND item_id = ? ORDER BY id",
            (user_id, item_id),
        )
        rows = await cursor.fetchall()
        await db.commit()
    return [row["signal"] for row in rows]


async def list_user_item_feedback(
    db_path: Path, user_id: int, item_id: str
) -> list[str]:
    async with _connect(db_path) as db:
        cursor = await db.execute(
            "SELECT signal FROM feedback WHERE user_id = ? AND item_id = ? ORDER BY id",
            (user_id, item_id),
        )
        rows = await cursor.fetchall()
    return [row["signal"] for row in rows]


async def get_item_topic_ids(db_path: Path, item_id: str) -> list[str]:
    item = await get_item(db_path, item_id)
    return item["topic_ids"] if item else []


async def count_user_feedback(db_path: Path, user_id: int) -> int:
    async with _connect(db_path) as db:
        cursor = await db.execute(
            "SELECT COUNT(*) AS n FROM feedback WHERE user_id = ?", (user_id,)
        )
        row = await cursor.fetchone()
    return row["n"] if row else 0


async def list_recent_feedback(
    db_path: Path,
    user_id: int,
    *,
    limit: int = 20,
    exclude_clicks: bool = False,
) -> list[dict[str, Any]]:
    """A user's newest feedback joined with item titles and topic ids."""

    query = """
        SELECT f.item_id, f.signal, f.created_at, i.title, i.topic_ids_json
        FROM feedback f LEFT JOIN items i ON i.id = f.item_id
        WHERE f.user_id = ?
    """
    params: list[Any] = [user_id]
    if exclude_clicks:
        query += " AND f.signal != 'click'"
    query += " ORDER BY f.id DESC LIMIT ?"
    params.append(limit)
    async with _connect(db_path) as db:
        cursor = await db.execute(query, params)
        rows = await cursor.fetchall()
    return [
        {
            "item_id": row["item_id"],
            "signal": row["signal"],
            "created_at": row["created_at"],
            "title": row["title"],
            "topic_ids": _json_loads_list(row["topic_ids_json"]),
        }
        for row in rows
    ]


# ---------------------------------------------------------------------------
# Topic weights (personal profile)
# ---------------------------------------------------------------------------


async def list_user_topic_weights(
    db_path: Path, user_id: int
) -> list[dict[str, Any]]:
    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT topic_id, weight, n, updated_at FROM user_topic_weights
            WHERE user_id = ?
            ORDER BY weight DESC, topic_id
            """,
            (user_id,),
        )
        rows = await cursor.fetchall()
    return [dict(row) for row in rows]


async def apply_topic_weight(
    db_path: Path,
    user_id: int,
    topic_id: str,
    signal_value: float,
    *,
    ema_lambda: float,
    rollback: bool = False,
) -> None:
    """One EMA step on a topic weight; ``rollback`` reverses a prior signal."""

    now = _utc_now()
    async with _connect(db_path) as db:
        if rollback:
            # 回滚等价于喂入反向信号；没有历史权重时无事可滚。
            await db.execute(
                """
                UPDATE user_topic_weights
                SET weight = (1 - ?) * weight + ? * ?,
                    n = MAX(0, n - 1),
                    updated_at = ?
                WHERE user_id = ? AND topic_id = ?
                """,
                (ema_lambda, ema_lambda, -signal_value, now, user_id, topic_id),
            )
        else:
            await db.execute(
                """
                INSERT INTO user_topic_weights (user_id, topic_id, weight, n, updated_at)
                VALUES (?, ?, ?, 1, ?)
                ON CONFLICT(user_id, topic_id) DO UPDATE SET
                    weight = (1 - ?) * weight + ? * ?,
                    n = n + 1,
                    updated_at = excluded.updated_at
                """,
                (
                    user_id,
                    topic_id,
                    ema_lambda * signal_value,
                    now,
                    ema_lambda,
                    ema_lambda,
                    signal_value,
                ),
            )
        await db.commit()


async def rebuild_user_topic_weights(
    db_path: Path,
    user_id: int,
    *,
    ema_lambda: float,
) -> None:
    """Recompute one user's EMA from the surviving feedback history.

    Feedback rows are mutable (a like can be removed or replaced by a
    dislike).  Trying to undo an EMA by feeding the opposite signal is not
    algebraically reversible and slowly drifts the profile.  Replaying the
    remaining rows in insertion order gives an exact, deterministic state and
    also removes topic rows whose last signal was deleted.
    """

    if not 0.0 < ema_lambda <= 1.0:
        raise ValueError("ema_lambda must be in (0, 1]")
    async with _connect(db_path) as db:
        # Serialize the read/replay/write cycle with feedback mutations. Without
        # this lock, an older rebuild could finish after a newer tab's update
        # and overwrite the profile with stale history.
        await db.execute("BEGIN IMMEDIATE")
        await _rebuild_user_topic_weights_in_connection(
            db, user_id, ema_lambda=ema_lambda
        )
        await db.commit()


async def _rebuild_user_topic_weights_in_connection(
    db: aiosqlite.Connection,
    user_id: int,
    *,
    ema_lambda: float,
) -> None:
    """Replay one user's surviving feedback inside the caller's transaction."""

    cursor = await db.execute(
        """
        SELECT f.signal, i.topic_ids_json
        FROM feedback f
        LEFT JOIN items i ON i.id = f.item_id
        WHERE f.user_id = ?
        ORDER BY f.id ASC
        """,
        (user_id,),
    )
    rows = await cursor.fetchall()
    weights: dict[str, tuple[float, int]] = {}
    for row in rows:
        signal_value = _FEEDBACK_SIGNAL_VALUES.get(row["signal"])
        if signal_value is None:
            continue
        topic_ids = _json_loads_list(row["topic_ids_json"])
        for raw_topic_id in topic_ids:
            topic_id = str(raw_topic_id).strip()
            if not topic_id:
                continue
            previous, count = weights.get(topic_id, (0.0, 0))
            weights[topic_id] = (
                (1 - ema_lambda) * previous + ema_lambda * signal_value,
                count + 1,
            )
    await db.execute("DELETE FROM user_topic_weights WHERE user_id = ?", (user_id,))
    now = _utc_now()
    for topic_id, (weight, count) in weights.items():
        await db.execute(
            """
            INSERT INTO user_topic_weights
                (user_id, topic_id, weight, n, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (user_id, topic_id, weight, count, now),
        )


async def list_users_pending_profile(
    db_path: Path, *, threshold: int
) -> list[dict[str, Any]]:
    """Users whose feedback count minus profile cursor reached ``threshold``."""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT u.*, (
                SELECT COUNT(*) FROM feedback f WHERE f.user_id = u.id
            ) AS feedback_count
            FROM users u
            """
        )
        rows = await cursor.fetchall()
    pending = []
    for row in rows:
        user = dict(row)
        if user["feedback_count"] - (user["profile_feedback_cursor"] or 0) >= threshold:
            pending.append(user)
    return pending


# ---------------------------------------------------------------------------
# Favorites
# ---------------------------------------------------------------------------


async def set_favorite(
    db_path: Path,
    user_id: int,
    item_id: str,
    *,
    on: bool,
    require_item: bool = False,
) -> bool:
    """Set or clear a favorite; returns the resulting is_favorite state."""

    async with _connect(db_path) as db:
        if require_item:
            await db.execute("BEGIN IMMEDIATE")
            await _require_item_in_write_transaction(db, item_id)
        if on:
            await db.execute(
                """
                INSERT OR IGNORE INTO favorites (user_id, item_id, created_at)
                VALUES (?, ?, ?)
                """,
                (user_id, item_id, _utc_now()),
            )
        else:
            await db.execute(
                "DELETE FROM favorites WHERE user_id = ? AND item_id = ?",
                (user_id, item_id),
            )
        await db.commit()
    return on


async def list_favorite_items(db_path: Path, user_id: int) -> list[dict[str, Any]]:
    """Favorited items newest-favorite-first, with latest edition membership."""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT f.created_at AS favorited_at, i.*
            FROM favorites f JOIN items i ON i.id = f.item_id
            WHERE f.user_id = ?
            ORDER BY f.created_at DESC, f.item_id
            """,
            (user_id,),
        )
        rows = await cursor.fetchall()
    items = []
    for row in rows:
        item = decode_item_row(row)
        item["favorited_at"] = row["favorited_at"]
        membership = await get_latest_edition_membership(db_path, item["id"])
        user_membership = await get_latest_user_edition_membership(
            db_path, user_id, item["id"]
        )
        if user_membership is not None and (
            membership is None
            or user_membership["report_date"] >= membership["report_date"]
        ):
            membership = user_membership
            item["origin"] = user_membership["origin"]
            item["personalization_reasons"] = user_membership[
                "personalization_reasons"
            ]
            item["personal"] = user_membership["origin"] in {"source", "interest"}
            item["explore"] = bool(item.get("explore")) or (
                user_membership["origin"] == "explore"
            )
        item["report_date"] = membership["report_date"] if membership else None
        item["rank"] = membership["rank"] if membership else None
        items.append(item)
    return items


# ---------------------------------------------------------------------------
# Comments
# ---------------------------------------------------------------------------


async def add_comment(
    db_path: Path,
    user_id: int,
    item_id: str,
    body: str,
    *,
    parent_id: int | None = None,
    require_item: bool = False,
) -> dict[str, Any]:
    created_at = _utc_now()
    async with _connect(db_path) as db:
        if require_item:
            await db.execute("BEGIN IMMEDIATE")
            await _require_item_in_write_transaction(db, item_id)
        cursor = await db.execute(
            """
            INSERT INTO comments (user_id, item_id, parent_id, body, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (user_id, item_id, parent_id, body, created_at),
        )
        await db.commit()
        comment_id = cursor.lastrowid
    return {"id": comment_id, "user_id": user_id, "item_id": item_id,
            "parent_id": parent_id, "body": body, "created_at": created_at}


async def get_comment(db_path: Path, comment_id: int) -> dict[str, Any] | None:
    """单条评论（含作者昵称）；用于回复时校验父评论并取被回复者信息。"""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT c.*, u.nickname
            FROM comments c JOIN users u ON u.id = c.user_id
            WHERE c.id = ?
            """,
            (comment_id,),
        )
        row = await cursor.fetchone()
    return dict(row) if row else None


async def list_comments(db_path: Path, item_id: str) -> list[dict[str, Any]]:
    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT c.id, c.user_id, c.body, c.created_at, c.parent_id,
                   u.nickname, u.avatar_version,
                   pu.nickname AS reply_to_nickname
            FROM comments c
            JOIN users u ON u.id = c.user_id
            LEFT JOIN comments p ON p.id = c.parent_id
            LEFT JOIN users pu ON pu.id = p.user_id
            WHERE c.item_id = ?
            ORDER BY c.created_at ASC, c.id ASC
            """,
            (item_id,),
        )
        rows = await cursor.fetchall()
    return [dict(row) for row in rows]


# ---------------------------------------------------------------------------
# Site-wide discussion board
# ---------------------------------------------------------------------------


def _validate_board_text(
    value: str | None,
    *,
    name: str,
    maximum: int,
    required: bool = True,
) -> str:
    """Normalize and validate text for direct localdb callers.

    HTTP callers are validated by Pydantic first, but the data layer is also
    used by maintenance scripts and tests.  Keeping this check here prevents
    those callers from bypassing the size/blank-content contract.
    """

    normalized = (value or "").strip()
    if required and not normalized:
        raise ValueError(f"{name} is required")
    if len(normalized) > maximum:
        raise ValueError(f"{name} is too long")
    return normalized


async def create_board_post(
    db_path: Path,
    user_id: int,
    *,
    body: str | None = None,
    title: str | None = None,
) -> dict[str, Any]:
    """Insert a board post and return its storage row.

    A title is optional at the API boundary; callers that omit it get an empty
    title.  For parity with the HTTP model, a title-only call uses the title as
    the body; the primitive never creates an unusable empty thread.
    """

    normalized_title = _validate_board_text(
        title, name="title", maximum=BOARD_TITLE_MAX_LENGTH, required=False
    )
    normalized_body = _validate_board_text(
        body or normalized_title,
        name="body",
        maximum=BOARD_BODY_MAX_LENGTH,
    )
    created_at = _utc_now()
    async with _connect(db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            user_cursor = await db.execute("SELECT 1 FROM users WHERE id = ?", (user_id,))
            if await user_cursor.fetchone() is None:
                await db.rollback()
                raise ValueError("user not found")
            cursor = await db.execute(
                """
                INSERT INTO board_posts (user_id, title, body, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (user_id, normalized_title, normalized_body, created_at, created_at),
            )
            post_id = int(cursor.lastrowid)
            await db.commit()
        except BaseException:
            if db.in_transaction:
                await db.rollback()
            raise
    return {
        "id": post_id,
        "user_id": user_id,
        "title": normalized_title,
        "body": normalized_body,
        "created_at": created_at,
        "updated_at": created_at,
        "reply_count": 0,
    }


async def get_board_post(
    db_path: Path, post_id: int
) -> dict[str, Any] | None:
    """Return one board post with author and reply count, or ``None``."""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT p.id, p.user_id, p.title, p.body, p.created_at, p.updated_at,
                   u.nickname, u.avatar_version,
                   COUNT(r.id) AS reply_count
            FROM board_posts p
            LEFT JOIN users u ON u.id = p.user_id
            LEFT JOIN board_replies r ON r.post_id = p.id
            WHERE p.id = ?
            GROUP BY p.id
            """,
            (post_id,),
        )
        row = await cursor.fetchone()
    return dict(row) if row is not None else None


async def list_board_replies(
    db_path: Path, post_id: int
) -> list[dict[str, Any]]:
    """Return replies in chronological order with author metadata."""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT r.id, r.post_id, r.user_id, r.parent_id, r.body,
                   r.created_at, u.nickname, u.avatar_version,
                   pu.nickname AS reply_to_nickname
            FROM board_replies r
            LEFT JOIN users u ON u.id = r.user_id
            LEFT JOIN board_replies p ON p.id = r.parent_id
            LEFT JOIN users pu ON pu.id = p.user_id
            WHERE r.post_id = ?
            ORDER BY r.created_at ASC, r.id ASC
            """,
            (post_id,),
        )
        rows = await cursor.fetchall()
    return [dict(row) for row in rows]


async def list_board_replies_for_posts(
    db_path: Path, post_ids: list[int]
) -> dict[int, list[dict[str, Any]]]:
    """Batch-load replies for a page of posts.

    The board list endpoint always embeds replies.  A single ``IN`` query
    avoids opening one SQLite connection per post (and gives a page a more
    coherent snapshot under concurrent writes) while preserving the same
    chronological ordering as :func:`list_board_replies`.
    """

    normalized_ids = list(dict.fromkeys(int(post_id) for post_id in post_ids))
    if not normalized_ids:
        return {}
    placeholders = ",".join("?" for _ in normalized_ids)
    async with _connect(db_path) as db:
        cursor = await db.execute(
            f"""
            SELECT r.id, r.post_id, r.user_id, r.parent_id, r.body,
                   r.created_at, u.nickname, u.avatar_version,
                   pu.nickname AS reply_to_nickname
            FROM board_replies r
            LEFT JOIN users u ON u.id = r.user_id
            LEFT JOIN board_replies p ON p.id = r.parent_id
            LEFT JOIN users pu ON pu.id = p.user_id
            WHERE r.post_id IN ({placeholders})
            ORDER BY r.post_id ASC, r.created_at ASC, r.id ASC
            """,
            normalized_ids,
        )
        rows = await cursor.fetchall()
    grouped: dict[int, list[dict[str, Any]]] = {post_id: [] for post_id in normalized_ids}
    for row in rows:
        grouped[int(row["post_id"])].append(dict(row))
    return grouped


async def get_board_reply(
    db_path: Path, reply_id: int
) -> dict[str, Any] | None:
    """Return one reply with author metadata, or ``None``."""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT r.id, r.post_id, r.user_id, r.parent_id, r.body,
                   r.created_at, u.nickname, u.avatar_version,
                   pu.nickname AS reply_to_nickname
            FROM board_replies r
            LEFT JOIN users u ON u.id = r.user_id
            LEFT JOIN board_replies p ON p.id = r.parent_id
            LEFT JOIN users pu ON pu.id = p.user_id
            WHERE r.id = ?
            """,
            (reply_id,),
        )
        row = await cursor.fetchone()
    return dict(row) if row is not None else None


async def create_board_reply(
    db_path: Path,
    user_id: int,
    post_id: int,
    *,
    body: str,
    parent_id: int | None = None,
) -> dict[str, Any]:
    """Insert one reply and its recipient notification in one transaction."""

    normalized_body = _validate_board_text(
        body, name="body", maximum=BOARD_REPLY_MAX_LENGTH
    )
    created_at = _utc_now()
    async with _connect(db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            post_cursor = await db.execute(
                "SELECT user_id FROM board_posts WHERE id = ?", (post_id,)
            )
            post = await post_cursor.fetchone()
            if post is None:
                await db.rollback()
                raise LookupError("board post not found")
            notification_user_id = int(post["user_id"])
            if parent_id is not None:
                parent_cursor = await db.execute(
                    "SELECT post_id, user_id FROM board_replies WHERE id = ?",
                    (parent_id,),
                )
                parent = await parent_cursor.fetchone()
                if parent is None or int(parent["post_id"]) != int(post_id):
                    await db.rollback()
                    raise InvalidBoardReplyParentError("invalid board reply parent")
                notification_user_id = int(parent["user_id"])
            user_cursor = await db.execute(
                "SELECT nickname FROM users WHERE id = ?", (user_id,)
            )
            user = await user_cursor.fetchone()
            if user is None:
                await db.rollback()
                raise ValueError("user not found")
            cursor = await db.execute(
                """
                INSERT INTO board_replies (
                    post_id, user_id, parent_id, body, created_at
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                (post_id, user_id, parent_id, normalized_body, created_at),
            )
            reply_id = int(cursor.lastrowid)
            await db.execute(
                "UPDATE board_posts SET updated_at = ? WHERE id = ?",
                (created_at, post_id),
            )
            if notification_user_id != int(user_id):
                excerpt = normalized_body[:120]
                metadata_json = _json_dumps(
                    {
                        "postId": int(post_id),
                        "replyId": reply_id,
                        "parentId": (
                            int(parent_id) if parent_id is not None else None
                        ),
                    }
                )
                await db.execute(
                    """
                    INSERT INTO notifications (
                        user_id, type, title, content, item_id, comment_id,
                        actor_nickname, excerpt, metadata_json, dedupe_key,
                        created_at
                    )
                    SELECT id, 'board_reply', '收到帖子回复', ?, NULL, ?, ?, ?,
                           ?, ?, ?
                    FROM users WHERE id = ?
                    """,
                    (
                        excerpt,
                        reply_id,
                        str(user["nickname"]),
                        excerpt,
                        metadata_json,
                        f"board_reply:{reply_id}",
                        created_at,
                        notification_user_id,
                    ),
                )
            await db.commit()
        except BaseException:
            if db.in_transaction:
                await db.rollback()
            raise
    return {
        "id": reply_id,
        "post_id": post_id,
        "user_id": user_id,
        "parent_id": parent_id,
        "body": normalized_body,
        "created_at": created_at,
    }


async def list_board_posts(
    db_path: Path,
    *,
    sort: str = "latest",
    after: tuple[int, int] | None = None,
    limit: int = 20,
) -> tuple[list[dict[str, Any]], int]:
    """List board posts and total count using a stable keyset cursor.

    ``after`` is ``(order_key, post_id)``: ``order_key`` is the reply count for
    ``popular`` and the post id for ``latest``. SQLite ids are monotonically
    increasing and therefore provide a compact, stable key for the latter.
    The API encodes this as ``(sort, key, id)``; this primitive accepts only the
    numeric key/id pair to stay easy to call from non-HTTP code.
    """

    if sort not in {"latest", "popular"}:
        raise ValueError("unsupported board sort")
    if limit < 1:
        return [], 0
    limit = min(int(limit), 100)
    async with _connect(db_path) as db:
        total_cursor = await db.execute("SELECT COUNT(*) AS n FROM board_posts")
        total_row = await total_cursor.fetchone()
        total = int(total_row["n"] if total_row is not None else 0)

        if sort == "latest":
            query = """
                SELECT p.id, p.user_id, p.title, p.body, p.created_at, p.updated_at,
                       u.nickname, u.avatar_version, COUNT(r.id) AS reply_count
                FROM board_posts p
                LEFT JOIN users u ON u.id = p.user_id
                LEFT JOIN board_replies r ON r.post_id = p.id
            """
            params: list[Any] = []
            if after is not None:
                # For latest the order key is the last post id.
                query += " WHERE p.id < ?"
                params.append(int(after[0]))
            query += """
                GROUP BY p.id
                ORDER BY p.id DESC
                LIMIT ?
            """
            params.append(limit)
        else:
            # Aggregate in a subquery so the reply count can be used both for
            # ordering and keyset filtering without relying on SQLite alias
            # resolution in WHERE.
            query = """
                SELECT * FROM (
                    SELECT p.id, p.user_id, p.title, p.body, p.created_at,
                           p.updated_at, u.nickname, u.avatar_version,
                           COUNT(r.id) AS reply_count
                    FROM board_posts p
                    LEFT JOIN users u ON u.id = p.user_id
                    LEFT JOIN board_replies r ON r.post_id = p.id
                    GROUP BY p.id
                ) AS board
            """
            params = []
            if after is not None:
                score, post_id = int(after[0]), int(after[1])
                query += " WHERE reply_count < ? OR (reply_count = ? AND id < ?)"
                params.extend((score, score, post_id))
            query += " ORDER BY reply_count DESC, id DESC LIMIT ?"
            params.append(limit)
        cursor = await db.execute(query, params)
        rows = await cursor.fetchall()
    return [dict(row) for row in rows], total


async def delete_board_post(db_path: Path, post_id: int, user_id: int) -> bool:
    """Delete a post and its replies when owned by ``user_id``."""

    async with _connect(db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            cursor = await db.execute(
                "SELECT 1 FROM board_posts WHERE id = ? AND user_id = ?",
                (post_id, user_id),
            )
            if await cursor.fetchone() is None:
                await db.rollback()
                return False
            # A board notification deep-links to the reply that created it.
            # Remove those rows before the thread itself disappears.
            await db.execute(
                """
                DELETE FROM notifications
                WHERE type = 'board_reply'
                  AND comment_id IN (
                      SELECT id FROM board_replies WHERE post_id = ?
                  )
                """,
                (post_id,),
            )
            await db.execute(
                "DELETE FROM board_replies WHERE post_id = ?", (post_id,)
            )
            deleted = await db.execute(
                "DELETE FROM board_posts WHERE id = ?", (post_id,)
            )
            await db.commit()
            return deleted.rowcount == 1
        except BaseException:
            if db.in_transaction:
                await db.rollback()
            raise


async def delete_board_reply(db_path: Path, reply_id: int, user_id: int) -> bool:
    """Delete a reply when owned by ``user_id`` and refresh its post timestamp."""

    async with _connect(db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            cursor = await db.execute(
                "SELECT post_id FROM board_replies WHERE id = ? AND user_id = ?",
                (reply_id, user_id),
            )
            row = await cursor.fetchone()
            if row is None:
                await db.rollback()
                return False
            post_id = int(row["post_id"])
            # Replies to this reply remain useful. Detach them to thread-level
            # replies and keep their notification metadata authoritative.
            await db.execute(
                "UPDATE board_replies SET parent_id = NULL WHERE parent_id = ?",
                (reply_id,),
            )
            await db.execute(
                """
                UPDATE notifications
                SET metadata_json = json_set(metadata_json, '$.parentId', NULL)
                WHERE type = 'board_reply'
                  AND json_extract(metadata_json, '$.parentId') = ?
                """,
                (reply_id,),
            )
            await db.execute(
                """
                DELETE FROM notifications
                WHERE type = 'board_reply' AND comment_id = ?
                """,
                (reply_id,),
            )
            deleted = await db.execute(
                "DELETE FROM board_replies WHERE id = ?", (reply_id,)
            )
            if deleted.rowcount == 1:
                latest_cursor = await db.execute(
                    "SELECT MAX(created_at) AS latest FROM board_replies WHERE post_id = ?",
                    (post_id,),
                )
                latest = await latest_cursor.fetchone()
                await db.execute(
                    "UPDATE board_posts SET updated_at = COALESCE(?, created_at) WHERE id = ?",
                    (latest["latest"] if latest is not None else None, post_id),
                )
            await db.commit()
            return deleted.rowcount == 1
        except BaseException:
            if db.in_transaction:
                await db.rollback()
            raise


# ---------------------------------------------------------------------------
# Notifications（回复提醒、公告与系统站内信）
# ---------------------------------------------------------------------------


SYSTEM_NOTIFICATION_TYPES = {"announcement", "source_no_update"}


@dataclass(frozen=True, slots=True)
class SystemNotificationDraft:
    """One requested system-inbox delivery for the batch writer."""

    user_id: int
    type: str
    title: str
    content: str
    dedupe_key: str
    metadata: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class SystemNotificationWriteResult:
    """Per-draft outcome; ``row=None`` means the recipient no longer exists."""

    row: dict[str, Any] | None
    created: bool


def _notification_from_row(row: aiosqlite.Row | dict[str, Any]) -> dict[str, Any]:
    notification = dict(row)
    if notification.get("type") == "comment_reply":
        notification["title"] = notification.get("title") or "收到新回复"
        notification["content"] = (
            notification.get("content") or notification.get("excerpt") or ""
        )
    raw_metadata = notification.pop("metadata_json", None)
    if isinstance(raw_metadata, str) and raw_metadata:
        try:
            parsed_metadata = orjson.loads(raw_metadata)
        except orjson.JSONDecodeError:
            parsed_metadata = {}
    else:
        parsed_metadata = {}
    notification["metadata"] = (
        parsed_metadata if isinstance(parsed_metadata, dict) else {}
    )
    return notification


async def add_notification(
    db_path: Path,
    user_id: int,
    *,
    type: str,
    item_id: str,
    comment_id: int,
    actor_nickname: str,
    excerpt: str,
    require_item: bool = False,
) -> dict[str, Any]:
    """写入一条评论回复通知，保留旧调用方的参数契约。"""

    if type != "comment_reply":
        raise ValueError("add_notification only accepts comment_reply")

    created_at = _utc_now()
    title = "收到新回复"
    async with _connect(db_path) as db:
        if require_item:
            await db.execute("BEGIN IMMEDIATE")
            await _require_item_in_write_transaction(db, item_id)
        cursor = await db.execute(
            """
            INSERT INTO notifications
                (user_id, type, title, content, item_id, comment_id,
                 actor_nickname, excerpt, metadata_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, '{}', ?)
            """,
            (
                user_id,
                type,
                title,
                excerpt,
                item_id,
                comment_id,
                actor_nickname,
                excerpt,
                created_at,
            ),
        )
        await db.commit()
        notification_id = cursor.lastrowid
    return {
        "id": notification_id,
        "user_id": user_id,
        "type": type,
        "title": title,
        "content": excerpt,
        "item_id": item_id,
        "comment_id": comment_id,
        "actor_nickname": actor_nickname,
        "excerpt": excerpt,
        "metadata": {},
        "dedupe_key": None,
        "broadcast_id": None,
        "created_at": created_at,
        "read_at": None,
    }


def _prepare_system_notification(
    draft: SystemNotificationDraft,
) -> tuple[int, str, str, str, str, str]:
    if type(draft.user_id) is not int or draft.user_id < 1:
        raise ValueError("notification user_id must be a positive integer")
    if draft.type not in SYSTEM_NOTIFICATION_TYPES:
        raise ValueError(f"unsupported system notification type: {draft.type}")
    title = draft.title.strip()
    content = draft.content.strip()
    dedupe_key = draft.dedupe_key.strip()
    if not title or len(title) > 100:
        raise ValueError("notification title must contain 1..100 characters")
    if not content or len(content) > 5000:
        raise ValueError("notification content must contain 1..5000 characters")
    if not dedupe_key or len(dedupe_key) > 500:
        raise ValueError("notification dedupe_key must contain 1..500 characters")
    return (
        draft.user_id,
        draft.type,
        title,
        content,
        dedupe_key,
        _json_dumps(draft.metadata or {}),
    )


async def add_system_notifications(
    db_path: Path,
    drafts: list[SystemNotificationDraft],
) -> list[SystemNotificationWriteResult]:
    """Create an idempotent batch with one initialization and write transaction.

    Results retain input order. A concurrently deleted/nonexistent recipient
    produces ``row=None`` without rolling back deliveries to valid users. The
    per-user ``dedupe_key`` unique index makes retries and duplicate drafts in
    the same batch safe.
    """

    if not drafts:
        return []
    # Validate and serialize every draft before opening the write transaction;
    # malformed input must not leave a partially delivered batch.
    prepared = [_prepare_system_notification(draft) for draft in drafts]
    created_at = _utc_now()

    await init_web_db(db_path)
    results: list[SystemNotificationWriteResult] = []
    async with _connect(db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            for (
                user_id,
                notification_type,
                title,
                content,
                dedupe_key,
                metadata_json,
            ) in prepared:
                cursor = await db.execute(
                    """
                    INSERT OR IGNORE INTO notifications (
                        user_id, type, title, content, metadata_json,
                        dedupe_key, created_at
                    )
                    SELECT id, ?, ?, ?, ?, ?, ? FROM users WHERE id = ?
                    """,
                    (
                        notification_type,
                        title,
                        content,
                        metadata_json,
                        dedupe_key,
                        created_at,
                        user_id,
                    ),
                )
                created = cursor.rowcount == 1
                cursor = await db.execute(
                    """
                    SELECT * FROM notifications
                    WHERE user_id = ? AND dedupe_key = ?
                    """,
                    (user_id, dedupe_key),
                )
                row = await cursor.fetchone()
                results.append(
                    SystemNotificationWriteResult(
                        row=_notification_from_row(row) if row is not None else None,
                        created=created,
                    )
                )
            await db.commit()
        except BaseException:
            await db.rollback()
            raise
    return results


async def add_system_notification(
    db_path: Path,
    user_id: int,
    *,
    type: str,
    title: str,
    content: str,
    dedupe_key: str,
    metadata: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], bool]:
    """Compatibility wrapper for one idempotent system inbox entry."""

    result = (
        await add_system_notifications(
            db_path,
            [
                SystemNotificationDraft(
                    user_id=user_id,
                    type=type,
                    title=title,
                    content=content,
                    dedupe_key=dedupe_key,
                    metadata=metadata,
                )
            ],
        )
    )[0]
    if result.row is None:
        raise ValueError(f"notification recipient not found: {user_id}")
    return result.row, result.created


async def broadcast_announcement(
    db_path: Path,
    *,
    title: str,
    content: str,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Atomically deliver an administrator announcement to every current user."""

    title = title.strip()
    content = content.strip()
    if not title or len(title) > 100:
        raise ValueError("announcement title must contain 1..100 characters")
    if not content or len(content) > 5000:
        raise ValueError("announcement content must contain 1..5000 characters")
    metadata_json = _json_dumps(metadata or {})
    broadcast_id = uuid4().hex
    created_at = _utc_now()

    await init_web_db(db_path)
    async with _connect(db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            await db.execute(
                """
                INSERT INTO notifications (
                    user_id, type, title, content, metadata_json,
                    broadcast_id, created_at
                )
                SELECT id, 'announcement', ?, ?, ?, ?, ?
                FROM users
                """,
                (title, content, metadata_json, broadcast_id, created_at),
            )
            cursor = await db.execute("SELECT changes() AS n")
            count_row = await cursor.fetchone()
            recipient_count = int(count_row["n"] if count_row else 0)
            await db.commit()
        except BaseException:
            await db.rollback()
            raise
    return {
        "broadcast_id": broadcast_id,
        "recipient_count": recipient_count,
        "created_at": created_at,
    }


async def list_notifications(
    db_path: Path,
    user_id: int,
    *,
    before_id: int | None = None,
    limit: int = 50,
) -> tuple[list[dict[str, Any]], int]:
    """某用户的通知（按 id 倒序游标分页）与全部未读数。"""

    async with _connect(db_path) as db:
        # Pin both SELECTs to one WAL snapshot. Without an explicit read
        # transaction, another tab could mark everything read between them and
        # produce rows with read_at=NULL alongside unread=0.
        await db.execute("BEGIN")
        try:
            cursor = await db.execute(
                """
                SELECT n.*, i.title AS item_title
                FROM notifications n LEFT JOIN items i ON i.id = n.item_id
                WHERE n.user_id = ?
                  AND (? IS NULL OR n.id < ?)
                ORDER BY n.id DESC
                LIMIT ?
                """,
                (user_id, before_id, before_id, limit),
            )
            rows = await cursor.fetchall()
            unread = await _count_unread_notifications(db, user_id)
            await db.commit()
        except BaseException:
            await db.rollback()
            raise
    return [_notification_from_row(row) for row in rows], unread


async def _count_unread_notifications(
    db: aiosqlite.Connection, user_id: int
) -> int:
    cursor = await db.execute(
        """
        SELECT COUNT(*) AS n FROM notifications
        WHERE user_id = ? AND read_at IS NULL
        """,
        (user_id,),
    )
    row = await cursor.fetchone()
    return int(row["n"] if row else 0)


async def count_unread_notifications(db_path: Path, user_id: int) -> int:
    """Return the user's unread inbox badge count without loading a page."""

    async with _connect(db_path) as db:
        return await _count_unread_notifications(db, user_id)


async def mark_notifications_read(
    db_path: Path, user_id: int, ids: list[int] | None = None
) -> int:
    """把该用户的通知标为已读；ids 为 None 表示全部，返回影响行数。"""

    if ids is not None and not ids:
        return 0
    now = _utc_now()
    async with _connect(db_path) as db:
        if ids is None:
            cursor = await db.execute(
                """
                UPDATE notifications SET read_at = ?
                WHERE user_id = ? AND read_at IS NULL
                """,
                (now, user_id),
            )
        else:
            placeholders = ", ".join("?" for _ in ids)
            cursor = await db.execute(
                f"""
                UPDATE notifications SET read_at = ?
                WHERE user_id = ? AND read_at IS NULL AND id IN ({placeholders})
                """,
                [now, user_id, *ids],
            )
        await db.commit()
        return cursor.rowcount


# ---------------------------------------------------------------------------
# Global adjustments (crowd feedback → scoring)
# ---------------------------------------------------------------------------


async def aggregate_source_feedback(db_path: Path) -> list[dict[str, Any]]:
    """Per-source like/dislike totals and distinct-user counts."""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT i.source AS source,
                   SUM(CASE WHEN f.signal = 'like' THEN 1 ELSE 0 END) AS likes,
                   SUM(CASE WHEN f.signal = 'dislike' THEN 1 ELSE 0 END) AS dislikes,
                   COUNT(DISTINCT f.user_id) AS users
            FROM feedback f JOIN items i ON i.id = f.item_id
            WHERE f.signal IN ('like', 'dislike')
            GROUP BY i.source
            """
        )
        rows = await cursor.fetchall()
    return [dict(row) for row in rows]


def new_user_token() -> str:
    """Opaque per-user credential stored in the autonews_token cookie."""

    return uuid4().hex + uuid4().hex


# ---------------------------------------------------------------------------
# Source requests (用户主动订阅信息源)
# ---------------------------------------------------------------------------


def _decode_source_request_row(row: aiosqlite.Row | dict[str, Any]) -> dict[str, Any]:
    request = dict(row)
    resolution_raw = request.pop("resolution_json", None)
    parsed = orjson.loads(resolution_raw) if resolution_raw else None
    request["resolution"] = parsed if isinstance(parsed, dict) else None
    return request


async def create_source_request(
    db_path: Path,
    user_id: int,
    *,
    kind: str,
    name: str,
    url: str | None,
    note: str | None,
    duration: str,
) -> dict[str, Any]:
    """插入一条 pending 的订阅请求并返回该行。"""

    await init_web_db(db_path)
    created_at = _utc_now()
    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            INSERT INTO source_requests (user_id, kind, name, url, note, duration, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
            """,
            (user_id, kind, name, url, note, duration, created_at),
        )
        await db.commit()
        request_id = cursor.lastrowid
        cursor = await db.execute(
            "SELECT * FROM source_requests WHERE id = ?", (request_id,)
        )
        row = await cursor.fetchone()
    return _decode_source_request_row(row)


async def resolve_source_request(
    db_path: Path,
    request_id: int,
    *,
    status: str,
    reply: str,
    resolution: dict[str, Any],
) -> dict[str, Any]:
    """写入 agent 的处理结果并返回更新后的行。"""

    async with _connect(db_path) as db:
        await db.execute(
            """
            UPDATE source_requests
            SET status = ?, reply = ?, resolution_json = ?, resolved_at = ?
            WHERE id = ?
            """,
            (status, reply, _json_dumps(resolution), _utc_now(), request_id),
        )
        await db.commit()
        cursor = await db.execute(
            "SELECT * FROM source_requests WHERE id = ?", (request_id,)
        )
        row = await cursor.fetchone()
    return _decode_source_request_row(row)


async def list_user_source_requests(
    db_path: Path, user_id: int, *, limit: int = 20
) -> list[dict[str, Any]]:
    """某用户最近的订阅请求，新的在前。"""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT * FROM source_requests
            WHERE user_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (user_id, limit),
        )
        rows = await cursor.fetchall()
    return [_decode_source_request_row(row) for row in rows]


# ---------------------------------------------------------------------------
# User sources (个人「我的专属内容」的专属信息源，不影响全局日报)
# ---------------------------------------------------------------------------


class SourceSubscriptionLimitError(LocalDbError):
    """Raised when atomically reviving/adding a source would exceed its cap."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        super().__init__(f"active source subscription limit reached: {limit}")


async def upsert_user_source(
    db_path: Path,
    user_id: int,
    *,
    request_id: int | None,
    name: str,
    url: str,
    source_type: str,
    language: str,
    weight: float | None,
    expires_at: str | None,
    max_active: int | None = None,
    now_iso: str | None = None,
) -> dict[str, Any]:
    """幂等订阅一个全局规范源；冲突时更新并复活为 active。

    ``max_active`` 给定时，容量检查和写入共享一个 ``BEGIN IMMEDIATE``
    事务。只有当前 active 且未过期的同一规范源可幂等绕过检查；复活已
    过期或已移除的订阅与新增源一样重新占用名额。
    """

    await init_web_db(db_path)
    canonical_url = canonicalize_source_url(url)
    fetch_url = url.strip()
    now = now_iso or _utc_now()
    async with _connect(db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            if max_active is not None:
                existing_cursor = await db.execute(
                    """
                    SELECT 1
                    FROM user_sources us
                    JOIN canonical_sources cs ON cs.id = us.source_id
                    WHERE us.user_id = ? AND cs.canonical_url = ?
                      AND us.status = 'active'
                      AND (us.expires_at IS NULL OR us.expires_at > ?)
                    """,
                    (user_id, canonical_url, now),
                )
                already_active = await existing_cursor.fetchone() is not None
                if not already_active:
                    count_cursor = await db.execute(
                        """
                        SELECT COUNT(*) AS n
                        FROM user_sources
                        WHERE user_id = ? AND status = 'active'
                          AND (expires_at IS NULL OR expires_at > ?)
                        """,
                        (user_id, now),
                    )
                    count_row = await count_cursor.fetchone()
                    if int(count_row["n"]) >= max_active:
                        raise SourceSubscriptionLimitError(max_active)

            await db.execute(
                """
                INSERT INTO canonical_sources
                    (canonical_url, fetch_url, name, source_type, language,
                     created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(canonical_url) DO UPDATE SET
                    fetch_url = excluded.fetch_url,
                    source_type = excluded.source_type,
                    language = excluded.language,
                    updated_at = excluded.updated_at
                """,
                (canonical_url, fetch_url, name, source_type, language, now, now),
            )
            cursor = await db.execute(
                "SELECT id FROM canonical_sources WHERE canonical_url = ?",
                (canonical_url,),
            )
            canonical = await cursor.fetchone()
            canonical_id = int(canonical["id"])
            await db.execute(
                """
                INSERT INTO user_sources
                    (user_id, source_id, request_id, name, url, source_type, language,
                     weight, status, expires_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
                ON CONFLICT(user_id, source_id) WHERE source_id IS NOT NULL DO UPDATE SET
                    name = excluded.name,
                    url = excluded.url,
                    source_type = excluded.source_type,
                    language = excluded.language,
                    weight = excluded.weight,
                    request_id = excluded.request_id,
                    expires_at = excluded.expires_at,
                    status = 'active'
                """,
                (
                    user_id,
                    canonical_id,
                    request_id,
                    name,
                    fetch_url,
                    source_type,
                    language,
                    weight,
                    expires_at,
                    now,
                ),
            )
            cursor = await db.execute(
                """
                SELECT us.*, cs.canonical_url AS canonical_url,
                       cs.fetch_url AS canonical_fetch_url
                FROM user_sources us
                JOIN canonical_sources cs ON cs.id = us.source_id
                WHERE us.user_id = ? AND us.source_id = ?
                """,
                (user_id, canonical_id),
            )
            row = await cursor.fetchone()
            await db.commit()
        except BaseException:
            await db.rollback()
            raise
    return dict(row)


async def list_active_user_sources(db_path: Path, *, now_iso: str) -> list[dict[str, Any]]:
    """全部用户当前生效（未过期）的个人信息源，按 user_id, id 排序。"""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT us.*, cs.canonical_url AS canonical_url,
                   cs.fetch_url AS canonical_fetch_url
            FROM user_sources us
            JOIN canonical_sources cs ON cs.id = us.source_id
            WHERE us.status = 'active'
              AND (us.expires_at IS NULL OR us.expires_at > ?)
            ORDER BY us.user_id, us.id
            """,
            (now_iso,),
        )
        rows = await cursor.fetchall()
    return [dict(row) for row in rows]


async def list_user_sources(db_path: Path, user_id: int) -> list[dict[str, Any]]:
    """该用户未删除的全部信息源，新的在前。"""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT us.*, cs.canonical_url AS canonical_url,
                   cs.fetch_url AS canonical_fetch_url
            FROM user_sources us
            JOIN canonical_sources cs ON cs.id = us.source_id
            WHERE us.user_id = ? AND us.status != 'removed'
            ORDER BY us.id DESC
            """,
            (user_id,),
        )
        rows = await cursor.fetchall()
    return [dict(row) for row in rows]


async def remove_user_source(db_path: Path, user_id: int, source_id: int) -> bool:
    """软删除一条个人信息源；不属于该用户时不做任何事并返回 False。"""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            UPDATE user_sources SET status = 'removed'
            WHERE id = ? AND user_id = ?
            """,
            (source_id, user_id),
        )
        await db.commit()
        return cursor.rowcount > 0


async def mark_user_sources_expired(db_path: Path, *, now_iso: str) -> int:
    """把到期时间的 active 源置为 expired，返回受影响行数。"""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            UPDATE user_sources SET status = 'expired'
            WHERE status = 'active' AND expires_at IS NOT NULL AND expires_at <= ?
            """,
            (now_iso,),
        )
        await db.commit()
        return cursor.rowcount


# ---------------------------------------------------------------------------
# Persistent interest searches (会议 / 主题 / 其他自然语言关注方向)
# ---------------------------------------------------------------------------


class InterestSubscriptionLimitError(LocalDbError):
    """Raised when atomically reviving/adding a search would exceed its cap."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        super().__init__(f"active interest subscription limit reached: {limit}")


def _decode_interest_subscription_row(
    row: aiosqlite.Row | dict[str, Any],
) -> dict[str, Any]:
    subscription = dict(row)
    query_raw = subscription.pop("query_json", None)
    parsed_query = orjson.loads(query_raw) if query_raw else {}
    subscription["query"] = parsed_query if isinstance(parsed_query, dict) else {}
    subscription["topic_ids"] = _json_loads_list(
        subscription.pop("topic_ids_json", None)
    )
    return subscription


async def upsert_user_interest_subscription(
    db_path: Path,
    user_id: int,
    *,
    request_id: int | None,
    kind: str,
    name: str,
    raw_text: str,
    query: dict[str, Any],
    query_hash: str,
    topic_ids: list[str],
    weight: float | None,
    expires_at: str | None,
    max_active: int | None = None,
    now_iso: str | None = None,
) -> dict[str, Any]:
    """Create or revive one user's idempotent structured search subscription.

    When ``max_active`` is supplied, the capacity check and upsert share one
    ``BEGIN IMMEDIATE`` transaction.  An existing row only bypasses the check
    while it is currently active and unexpired; reviving an expired/removed
    row consumes a slot exactly like inserting a new query.
    """

    await init_web_db(db_path)
    now = now_iso or _utc_now()
    async with _connect(db_path) as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            if max_active is not None:
                existing_cursor = await db.execute(
                    """
                    SELECT 1 FROM user_interest_subscriptions
                    WHERE user_id = ? AND query_hash = ?
                      AND status = 'active'
                      AND (expires_at IS NULL OR expires_at > ?)
                    """,
                    (user_id, query_hash, now),
                )
                already_active = await existing_cursor.fetchone() is not None
                if not already_active:
                    count_cursor = await db.execute(
                        """
                        SELECT COUNT(*) AS n
                        FROM user_interest_subscriptions
                        WHERE user_id = ? AND status = 'active'
                          AND (expires_at IS NULL OR expires_at > ?)
                        """,
                        (user_id, now),
                    )
                    count_row = await count_cursor.fetchone()
                    if int(count_row["n"]) >= max_active:
                        raise InterestSubscriptionLimitError(max_active)

            await db.execute(
                """
                INSERT INTO user_interest_subscriptions
                    (user_id, request_id, kind, name, raw_text, query_json, query_hash,
                     topic_ids_json, status, weight, expires_at, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?)
                ON CONFLICT(user_id, query_hash) DO UPDATE SET
                    request_id = excluded.request_id,
                    kind = excluded.kind,
                    name = excluded.name,
                    raw_text = excluded.raw_text,
                    query_json = excluded.query_json,
                    topic_ids_json = excluded.topic_ids_json,
                    status = 'active',
                    weight = excluded.weight,
                    expires_at = excluded.expires_at,
                    updated_at = excluded.updated_at
                """,
                (
                    user_id,
                    request_id,
                    kind,
                    name,
                    raw_text,
                    _json_dumps(query),
                    query_hash,
                    _json_dumps(topic_ids),
                    weight,
                    expires_at,
                    now,
                    now,
                ),
            )
            cursor = await db.execute(
                """
                SELECT * FROM user_interest_subscriptions
                WHERE user_id = ? AND query_hash = ?
                """,
                (user_id, query_hash),
            )
            row = await cursor.fetchone()
            await db.commit()
        except BaseException:
            await db.rollback()
            raise
    return _decode_interest_subscription_row(row)


async def list_active_user_interest_subscriptions(
    db_path: Path,
    *,
    now_iso: str,
    user_id: int | None = None,
) -> list[dict[str, Any]]:
    """List active, unexpired searches globally or for one user."""

    query = """
        SELECT * FROM user_interest_subscriptions
        WHERE status = 'active' AND (expires_at IS NULL OR expires_at > ?)
    """
    params: list[Any] = [now_iso]
    if user_id is not None:
        query += " AND user_id = ?"
        params.append(user_id)
    query += " ORDER BY user_id ASC, id ASC"
    async with _connect(db_path) as db:
        cursor = await db.execute(query, params)
        rows = await cursor.fetchall()
    return [_decode_interest_subscription_row(row) for row in rows]


async def list_active_interest_subscriptions(
    db_path: Path,
    *,
    now_iso: str,
    user_id: int | None = None,
) -> list[dict[str, Any]]:
    """Compatibility alias for ``list_active_user_interest_subscriptions``."""

    return await list_active_user_interest_subscriptions(
        db_path, now_iso=now_iso, user_id=user_id
    )


async def list_user_interest_subscriptions(
    db_path: Path, user_id: int
) -> list[dict[str, Any]]:
    """Return one user's non-removed structured search subscriptions."""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT * FROM user_interest_subscriptions
            WHERE user_id = ? AND status != 'removed'
            ORDER BY id DESC
            """,
            (user_id,),
        )
        rows = await cursor.fetchall()
    return [_decode_interest_subscription_row(row) for row in rows]


async def remove_user_interest_subscription(
    db_path: Path, user_id: int, subscription_id: int
) -> bool:
    """Soft-delete one structured search owned by the user."""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            UPDATE user_interest_subscriptions
            SET status = 'removed', updated_at = ?
            WHERE id = ? AND user_id = ?
            """,
            (_utc_now(), subscription_id, user_id),
        )
        await db.commit()
        return cursor.rowcount > 0


async def mark_user_interest_subscriptions_expired(
    db_path: Path, *, now_iso: str
) -> int:
    """Expire every active structured search whose deadline has passed."""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            UPDATE user_interest_subscriptions
            SET status = 'expired', updated_at = ?
            WHERE status = 'active'
              AND expires_at IS NOT NULL
              AND expires_at <= ?
            """,
            (now_iso, now_iso),
        )
        await db.commit()
        return cursor.rowcount


async def mark_interest_subscriptions_expired(
    db_path: Path, *, now_iso: str
) -> int:
    """Compatibility alias for ``mark_user_interest_subscriptions_expired``."""

    return await mark_user_interest_subscriptions_expired(db_path, now_iso=now_iso)


async def count_explicit_interest_evidence(
    db_path: Path, user_id: int, *, now_iso: str | None = None
) -> int:
    """Count current explicit source and structured-search choices for a user."""

    now_iso = now_iso or _utc_now()
    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM user_sources
                 WHERE user_id = ? AND status = 'active'
                   AND (expires_at IS NULL OR expires_at > ?))
              + (SELECT COUNT(*) FROM user_interest_subscriptions
                 WHERE user_id = ? AND status = 'active'
                   AND (expires_at IS NULL OR expires_at > ?)) AS n
            """,
            (user_id, now_iso, user_id, now_iso),
        )
        row = await cursor.fetchone()
    return int(row["n"]) if row else 0


# ---------------------------------------------------------------------------
# User edition items (「我的专属内容」个人版条目)
# ---------------------------------------------------------------------------


async def replace_user_edition_items(
    db_path: Path,
    report_date: str,
    user_id: int,
    item_rows: list[dict[str, Any]],
    *,
    complete: bool = False,
    base_run_id: str | None = None,
) -> None:
    """原子替换某用户某天的个人版条目。

    ``item_rows`` 是 item_row_from_candidate() 的输出再附加 ``rank`` 键；
    缺失的条目本体插入全局 items 表，既有共享条目不会被个人版本覆盖，
    归属关系写入 user_edition_items。
    ``complete=True`` 表示这批条目是可直接展示的完整个人日报；默认 False
    保持历史“仅存个人源补充条目”的语义。
    """

    await init_web_db(db_path)
    item_columns = _ITEM_COLUMNS
    placeholders = ", ".join("?" for _ in item_columns)
    async with _connect(db_path) as db:
        # Generation validation and replacement must share one write
        # transaction. Without the early write lock, a newer global run could
        # commit between the SELECT below and the DELETE, allowing a stale
        # worker to erase the newer user's materialized edition (it would be
        # hidden by base_run_id, but the user would lose personalization).
        await db.execute("BEGIN IMMEDIATE")
        if complete and base_run_id is not None:
            run_cursor = await db.execute(
                "SELECT run_id FROM runs WHERE report_date = ?",
                (report_date,),
            )
            run_row = await run_cursor.fetchone()
            if run_row is None or run_row["run_id"] != base_run_id:
                raise LocalDbError("personal edition is based on a stale global run")
        await db.execute(
            "DELETE FROM user_edition_items WHERE report_date = ? AND user_id = ?",
            (report_date, user_id),
        )
        for item_row in item_rows:
            values = [item_row.get(column) for column in item_columns]
            await db.execute(
                f"""
                INSERT INTO items ({", ".join(item_columns)}, last_seen_date)
                VALUES ({placeholders}, ?)
                ON CONFLICT(id) DO UPDATE SET
                    image_url = COALESCE(items.image_url, excluded.image_url),
                    image_alt = CASE
                        WHEN items.image_url IS NULL AND excluded.image_url IS NOT NULL
                            THEN excluded.image_alt
                        WHEN items.image_url = excluded.image_url
                            THEN COALESCE(items.image_alt, excluded.image_alt)
                        ELSE items.image_alt
                    END,
                    image_source = CASE
                        WHEN items.image_url IS NULL AND excluded.image_url IS NOT NULL
                            THEN excluded.image_source
                        WHEN items.image_url = excluded.image_url
                            THEN COALESCE(items.image_source, excluded.image_source)
                        ELSE items.image_source
                    END,
                    last_seen_date = MAX(
                        COALESCE(items.last_seen_date, ''),
                        excluded.last_seen_date
                    )
                """,
                [*values, report_date],
            )
            await db.execute(
                """
                INSERT INTO user_edition_items
                    (report_date, user_id, item_id, rank, origin, reason_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    report_date,
                    user_id,
                    item_row["id"],
                    item_row["rank"],
                    item_row.get("origin") or "source",
                    _json_dumps(_personalization_reasons_from_item_row(item_row)),
                ),
            )
        await db.execute(
            """
            INSERT INTO user_editions
                (report_date, user_id, base_run_id, is_complete, item_count, generated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(report_date, user_id) DO UPDATE SET
                base_run_id = excluded.base_run_id,
                is_complete = excluded.is_complete,
                item_count = excluded.item_count,
                generated_at = excluded.generated_at
            """,
            (report_date, user_id, base_run_id, int(complete), len(item_rows), _utc_now()),
        )
        await db.commit()


def _personalization_reasons_from_item_row(item_row: dict[str, Any]) -> list[Any]:
    """Normalize supported personalization-reason inputs to a JSON list."""

    raw = item_row.get("reasons_match")
    if raw is None:
        raw = item_row.get("personalization_reasons")
    if raw is None:
        raw = item_row.get("personalization_reason")
    if raw is None:
        return []
    if isinstance(raw, list):
        return raw
    if isinstance(raw, tuple):
        return list(raw)
    return [raw]


async def list_user_edition_items(
    db_path: Path, report_date: str, user_id: int
) -> list[dict[str, Any]]:
    """某用户某天个人版条目，按 rank 升序返回。"""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT e.report_date, e.rank, e.origin,
                   e.reason_json AS personalization_reason_json, i.*
            FROM user_edition_items e JOIN items i ON i.id = e.item_id
            LEFT JOIN user_editions d
              ON d.report_date = e.report_date AND d.user_id = e.user_id
            LEFT JOIN runs r ON r.report_date = e.report_date
            WHERE e.report_date = ? AND e.user_id = ?
              AND (
                d.user_id IS NULL
                OR d.is_complete = 0
                OR (d.is_complete = 1
                    AND (d.base_run_id IS NULL OR d.base_run_id = r.run_id))
              )
            ORDER BY e.rank ASC, e.item_id ASC
            """,
            (report_date, user_id),
        )
        rows = await cursor.fetchall()
    items = []
    for row in rows:
        item = decode_item_row(row)
        item["report_date"] = row["report_date"]
        item["rank"] = row["rank"]
        item["origin"] = row["origin"]
        item["personalization_reasons"] = _json_loads_list(
            row["personalization_reason_json"]
        )
        items.append(item)
    return items


async def list_complete_user_edition_page(
    db_path: Path,
    user_id: int,
    *,
    after: tuple[str, int, str] | None,
    limit: int,
) -> list[dict[str, Any]]:
    """Page across this user's materialized daily editions, newest first."""

    query = """
        SELECT e.report_date, e.rank, e.origin,
               e.reason_json AS personalization_reason_json, i.*
        FROM user_edition_items e
        JOIN user_editions d
          ON d.report_date = e.report_date AND d.user_id = e.user_id
        LEFT JOIN runs r ON r.report_date = e.report_date
        JOIN items i ON i.id = e.item_id
        WHERE e.user_id = ? AND d.is_complete = 1
          AND (d.base_run_id IS NULL OR d.base_run_id = r.run_id)
    """
    params: list[Any] = [user_id]
    if after is not None:
        query += """
          AND (e.report_date < ?
            OR (e.report_date = ? AND (
                e.rank > ? OR (e.rank = ? AND e.item_id > ?))))
        """
        params.extend([after[0], after[0], after[1], after[1], after[2]])
    query += " ORDER BY e.report_date DESC, e.rank ASC, e.item_id ASC LIMIT ?"
    params.append(limit)
    async with _connect(db_path) as db:
        cursor = await db.execute(query, params)
        rows = await cursor.fetchall()
    items: list[dict[str, Any]] = []
    for row in rows:
        item = decode_item_row(row)
        item["report_date"] = row["report_date"]
        item["rank"] = row["rank"]
        item["origin"] = row["origin"]
        item["personalization_reasons"] = _json_loads_list(
            row["personalization_reason_json"]
        )
        items.append(item)
    return items


async def list_effective_user_feed_page(
    db_path: Path,
    user_id: int,
    *,
    after: tuple[str, int, str] | None,
    limit: int,
) -> list[dict[str, Any]]:
    """Page the user's effective history, choosing one edition per date.

    A complete materialized personal edition replaces that date's public
    edition.  Dates without a complete personal edition fall back to the
    public edition, so a gap between two personal dates is never skipped.
    """

    query = """
        WITH effective_items AS (
            SELECT e.report_date, e.rank, e.item_id, e.origin, e.reason_json
            FROM user_edition_items e
            JOIN user_editions d
              ON d.report_date = e.report_date AND d.user_id = e.user_id
            LEFT JOIN runs r ON r.report_date = e.report_date
            WHERE e.user_id = ? AND d.is_complete = 1
              AND (d.base_run_id IS NULL OR d.base_run_id = r.run_id)

            UNION ALL

            SELECT e.report_date, e.rank, e.item_id,
                   NULL AS origin, NULL AS reason_json
            FROM edition_items e
            WHERE NOT EXISTS (
                SELECT 1 FROM user_editions d
                WHERE d.user_id = ?
                  AND d.report_date = e.report_date
                  AND d.is_complete = 1
                  AND (
                    d.base_run_id IS NULL
                    OR d.base_run_id = (
                        SELECT r.run_id FROM runs r
                        WHERE r.report_date = e.report_date
                    )
                  )
            )
        )
        SELECT e.report_date, e.rank, e.origin,
               e.reason_json AS personalization_reason_json, i.*
        FROM effective_items e
        JOIN items i ON i.id = e.item_id
        WHERE 1 = 1
    """
    params: list[Any] = [user_id, user_id]
    if after is not None:
        query += """
          AND (e.report_date < ?
            OR (e.report_date = ? AND (
                e.rank > ? OR (e.rank = ? AND e.item_id > ?))))
        """
        params.extend([after[0], after[0], after[1], after[1], after[2]])
    query += " ORDER BY e.report_date DESC, e.rank ASC, e.item_id ASC LIMIT ?"
    params.append(limit)
    async with _connect(db_path) as db:
        cursor = await db.execute(query, params)
        rows = await cursor.fetchall()

    items: list[dict[str, Any]] = []
    for row in rows:
        item = decode_item_row(row)
        item["report_date"] = row["report_date"]
        item["rank"] = row["rank"]
        item["origin"] = row["origin"]
        item["personalization_reasons"] = _json_loads_list(
            row["personalization_reason_json"]
        )
        items.append(item)
    return items


async def get_user_edition_status(
    db_path: Path, report_date: str, user_id: int
) -> dict[str, Any] | None:
    """Return completeness metadata for one user's dated edition, if generated."""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT d.report_date, d.user_id, d.is_complete, d.item_count,
                   d.generated_at
            FROM user_editions d
            LEFT JOIN runs r ON r.report_date = d.report_date
            WHERE d.report_date = ? AND d.user_id = ?
              AND (
                d.is_complete = 0
                OR d.base_run_id IS NULL
                OR d.base_run_id = r.run_id
              )
            """,
            (report_date, user_id),
        )
        row = await cursor.fetchone()
    if row is None:
        return None
    status = dict(row)
    status["is_complete"] = bool(status["is_complete"])
    return status


async def is_complete_user_edition(
    db_path: Path, report_date: str, user_id: int
) -> bool:
    """Whether one user's dated edition is a complete independently ranked list."""

    status = await get_user_edition_status(db_path, report_date, user_id)
    return bool(status and status["is_complete"])


# ---------------------------------------------------------------------------
# Content retention
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ContentCleanupResult:
    """Counts from one atomic stale-content cleanup pass."""

    cutoff_date: date
    deleted_item_ids: tuple[str, ...] = ()
    items_deleted: int = 0
    edition_items_deleted: int = 0
    user_edition_items_deleted: int = 0
    feedback_deleted: int = 0
    favorites_deleted: int = 0
    comments_deleted: int = 0
    notifications_deleted: int = 0
    interaction_events_deleted: int = 0
    page_view_events_deleted: int = 0
    user_editions_updated: int = 0
    runs_scrubbed: int = 0
    runs_deleted: int = 0

    @property
    def related_rows_deleted(self) -> int:
        return (
            self.edition_items_deleted
            + self.user_edition_items_deleted
            + self.feedback_deleted
            + self.favorites_deleted
            + self.comments_deleted
            + self.notifications_deleted
            + self.interaction_events_deleted
            + self.page_view_events_deleted
        )


def _retention_reference_datetime(value: date | datetime | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    if isinstance(value, datetime):
        aware = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return aware.astimezone(UTC)
    return datetime(value.year, value.month, value.day, tzinfo=UTC)


async def cleanup_stale_content(
    db_path: Path,
    *,
    retention_days: int = DEFAULT_CONTENT_RETENTION_DAYS,
    as_of: date | datetime | None = None,
) -> ContentCleanupResult:
    """Delete old items that nobody currently likes or has favorited.

    Age is measured from ``items.last_seen_date``, which is advanced whenever
    an item is written into a public or personal edition. The comparison is
    deliberately strict: with a 30-day retention window, an item last seen
    exactly 30 UTC calendar days ago remains until the next daily pass.

    Candidate selection and every dependent-row deletion share one
    ``BEGIN IMMEDIATE`` transaction. This matters because the schema predates
    foreign-key cascades and the web service may be writing interactions at
    the same time. Clicks, dislikes, comments, and notifications do not protect
    an item; they are deleted with it. Derived topic weights are replayed from
    the surviving feedback before the transaction commits.
    """

    if retention_days < 1:
        raise ValueError("retention_days must be at least 1")
    reference_at = _retention_reference_datetime(as_of)
    cutoff_date = reference_at.date() - timedelta(days=retention_days)
    event_cutoff_at = reference_at - timedelta(
        days=INTERACTION_EVENT_RETENTION_DAYS
    )
    page_view_cutoff_at = reference_at - timedelta(
        days=PAGE_VIEW_EVENT_RETENTION_DAYS
    )

    try:
        await init_web_db(db_path)
        async with _connect(db_path) as db:
            # Overwrite deleted cells where SQLite supports it; the following
            # checkpoint is best-effort because readers may still hold WAL
            # snapshots.
            await db.execute("PRAGMA secure_delete=ON")
            await db.execute("BEGIN IMMEDIATE")
            try:
                # Raw interaction volume has its own rolling retention clock.
                # It is intentionally unrelated to item eviction: a recent
                # event can outlive its article, while an old event is removed
                # even when a like/favorite protects the article indefinitely.
                cursor = await db.execute(
                    """
                    DELETE FROM interaction_events
                    WHERE created_at < ?
                    """,
                    (event_cutoff_at.isoformat(),),
                )
                interaction_events_deleted = max(0, cursor.rowcount)
                cursor = await db.execute(
                    """
                    DELETE FROM page_view_events
                    WHERE created_at < ?
                    """,
                    (page_view_cutoff_at.isoformat(),),
                )
                page_view_events_deleted = max(0, cursor.rowcount)
                await db.execute(
                    """
                    CREATE TEMP TABLE retention_candidates (
                        item_id TEXT PRIMARY KEY
                    ) WITHOUT ROWID
                    """
                )
                await db.execute(
                    """
                    INSERT INTO retention_candidates (item_id)
                    SELECT i.id
                    FROM items i
                    WHERE COALESCE(
                              i.last_seen_date,
                              CASE WHEN NOT EXISTS (
                                  SELECT 1 FROM edition_items e
                                  WHERE e.item_id = i.id
                              )
                              AND NOT EXISTS (
                                  SELECT 1 FROM user_edition_items ue
                                  WHERE ue.item_id = i.id
                              )
                              THEN substr(i.published_at, 1, 10)
                              END
                          ) < ?
                      AND NOT EXISTS (
                          SELECT 1
                          FROM feedback f
                          WHERE f.item_id = i.id AND f.signal = 'like'
                      )
                      AND NOT EXISTS (
                          SELECT 1
                          FROM favorites fav
                          WHERE fav.item_id = i.id
                      )
                    """,
                    (cutoff_date.isoformat(),),
                )
                cursor = await db.execute(
                    "SELECT COUNT(*) AS n FROM retention_candidates"
                )
                candidate_row = await cursor.fetchone()
                items_deleted = int(candidate_row["n"]) if candidate_row else 0

                cursor = await db.execute(
                    """
                    SELECT item_id FROM retention_candidates ORDER BY item_id
                    """
                )
                deleted_item_ids = tuple(
                    str(row["item_id"]) for row in await cursor.fetchall()
                )

                # ``runs`` is a materialized report snapshot and contains the
                # full article text in summary_markdown. Keep its identity row
                # (personal-edition base_run_id uses it), but scrub the payload
                # once the dated snapshot itself is outside retention.
                cursor = await db.execute(
                    """
                    UPDATE runs
                    SET summary_markdown = NULL,
                        brief_zh = NULL,
                        metadata_json = '{}'
                    WHERE report_date < ?
                      AND (
                          COALESCE(summary_markdown, '') <> ''
                          OR COALESCE(brief_zh, '') <> ''
                          OR COALESCE(metadata_json, '{}') NOT IN ('', '{}')
                      )
                    """,
                    (cutoff_date.isoformat(),),
                )
                runs_scrubbed = max(0, cursor.rowcount)

                async def delete_unreferenced_old_runs() -> int:
                    cursor = await db.execute(
                        """
                        DELETE FROM runs
                        WHERE report_date < ?
                          AND NOT EXISTS (
                              SELECT 1 FROM edition_items e
                              WHERE e.report_date = runs.report_date
                          )
                          AND NOT EXISTS (
                              SELECT 1 FROM user_edition_items ue
                              WHERE ue.report_date = runs.report_date
                          )
                        """,
                        (cutoff_date.isoformat(),),
                    )
                    return max(0, cursor.rowcount)

                if items_deleted == 0:
                    runs_deleted = await delete_unreferenced_old_runs()
                    await db.commit()
                    try:
                        await db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    except sqlite3.Error:
                        logger.debug("retention WAL checkpoint deferred", exc_info=True)
                    return ContentCleanupResult(
                        cutoff_date=cutoff_date,
                        deleted_item_ids=deleted_item_ids,
                        interaction_events_deleted=interaction_events_deleted,
                        page_view_events_deleted=page_view_events_deleted,
                        runs_scrubbed=runs_scrubbed,
                        runs_deleted=runs_deleted,
                    )

                # Keep the affected users and materialized-edition keys before
                # their source rows disappear; both are repaired below.
                await db.execute(
                    """
                    CREATE TEMP TABLE retention_affected_users (
                        user_id INTEGER PRIMARY KEY
                    ) WITHOUT ROWID
                    """
                )
                await db.execute(
                    """
                    INSERT OR IGNORE INTO retention_affected_users (user_id)
                    SELECT DISTINCT f.user_id
                    FROM feedback f
                    JOIN retention_candidates c ON c.item_id = f.item_id
                    """
                )
                await db.execute(
                    """
                    CREATE TEMP TABLE retention_affected_user_editions (
                        report_date TEXT NOT NULL,
                        user_id INTEGER NOT NULL,
                        PRIMARY KEY (report_date, user_id)
                    ) WITHOUT ROWID
                    """
                )
                await db.execute(
                    """
                    INSERT OR IGNORE INTO retention_affected_user_editions
                        (report_date, user_id)
                    SELECT e.report_date, e.user_id
                    FROM user_edition_items e
                    JOIN retention_candidates c ON c.item_id = e.item_id
                    """
                )

                async def delete_related(table: str) -> int:
                    cursor = await db.execute(
                        f"""
                        DELETE FROM {table}
                        WHERE item_id IN (
                            SELECT item_id FROM retention_candidates
                        )
                        """
                    )
                    return max(0, cursor.rowcount)

                # Notifications refer to comments as well as items, so remove
                # them before their comment targets.
                notifications_deleted = await delete_related("notifications")
                comments_deleted = await delete_related("comments")
                feedback_deleted = await delete_related("feedback")
                favorites_deleted = await delete_related("favorites")
                edition_items_deleted = await delete_related("edition_items")
                user_edition_items_deleted = await delete_related(
                    "user_edition_items"
                )

                cursor = await db.execute(
                    """
                    UPDATE user_editions
                    SET item_count = (
                        SELECT COUNT(*)
                        FROM user_edition_items e
                        WHERE e.report_date = user_editions.report_date
                          AND e.user_id = user_editions.user_id
                    )
                    WHERE EXISTS (
                        SELECT 1
                        FROM retention_affected_user_editions affected
                        WHERE affected.report_date = user_editions.report_date
                          AND affected.user_id = user_editions.user_id
                    )
                    """
                )
                user_editions_updated = max(0, cursor.rowcount)

                cursor = await db.execute(
                    "SELECT user_id FROM retention_affected_users ORDER BY user_id"
                )
                affected_user_ids = [
                    int(row["user_id"]) for row in await cursor.fetchall()
                ]
                for user_id in affected_user_ids:
                    await _rebuild_user_topic_weights_in_connection(
                        db,
                        user_id,
                        ema_lambda=FEEDBACK_EMA_LAMBDA,
                    )
                if affected_user_ids:
                    # The human-readable profile may quote titles that were
                    # just purged. Clear it and let the next profile batch
                    # rebuild from surviving feedback only.
                    await db.execute(
                        """
                        UPDATE users
                        SET profile_text = NULL,
                            profile_updated_at = NULL,
                            profile_feedback_cursor = 0
                        WHERE id IN (
                            SELECT user_id FROM retention_affected_users
                        )
                        """
                    )

                cursor = await db.execute(
                    """
                    DELETE FROM items
                    WHERE id IN (SELECT item_id FROM retention_candidates)
                    """
                )
                if cursor.rowcount != items_deleted:
                    raise sqlite3.IntegrityError(
                        "retention candidate count changed during cleanup"
                    )

                runs_deleted = await delete_unreferenced_old_runs()

                await db.commit()
                try:
                    await db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                except sqlite3.Error:
                    logger.debug("retention WAL checkpoint deferred", exc_info=True)
                return ContentCleanupResult(
                    cutoff_date=cutoff_date,
                    deleted_item_ids=deleted_item_ids,
                    items_deleted=items_deleted,
                    edition_items_deleted=edition_items_deleted,
                    user_edition_items_deleted=user_edition_items_deleted,
                    feedback_deleted=feedback_deleted,
                    favorites_deleted=favorites_deleted,
                    comments_deleted=comments_deleted,
                    notifications_deleted=notifications_deleted,
                    interaction_events_deleted=interaction_events_deleted,
                    page_view_events_deleted=page_view_events_deleted,
                    user_editions_updated=user_editions_updated,
                    runs_scrubbed=runs_scrubbed,
                    runs_deleted=runs_deleted,
                )
            except BaseException:
                await db.rollback()
                raise
    except (sqlite3.Error, OSError) as exc:
        raise LocalDbError(f"content cleanup failed: {exc}") from exc


async def list_retention_protected_item_ids(db_path: Path) -> set[str]:
    """Item ids protected indefinitely by at least one like or favorite."""

    await init_web_db(db_path)
    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT item_id FROM feedback WHERE signal = 'like'
            UNION
            SELECT item_id FROM favorites
            """
        )
        rows = await cursor.fetchall()
    return {str(row["item_id"]) for row in rows}


async def list_content_item_ids(db_path: Path) -> set[str]:
    """All item ids still retained by the web content store."""

    await init_web_db(db_path)
    async with _connect(db_path) as db:
        cursor = await db.execute("SELECT id FROM items")
        rows = await cursor.fetchall()
    return {str(row["id"]) for row in rows}


async def merge_item_last_seen_dates(
    db_path: Path,
    last_seen_dates: dict[str, str],
) -> int:
    """Merge independent pipeline last-seen evidence into the web database.

    Same-day pipeline and web writes are monotonic; an older external value
    must never move the retention clock backwards. Invalid dates are ignored so
    a corrupt legacy row cannot make content eligible for deletion.
    """

    if not last_seen_dates:
        return 0
    valid: list[tuple[str, str]] = []
    for item_id, seen_date in last_seen_dates.items():
        if (
            not isinstance(item_id, str)
            or not item_id
            or not isinstance(seen_date, str)
        ):
            continue
        try:
            parsed = date.fromisoformat(seen_date)
        except ValueError:
            continue
        if parsed.isoformat() == seen_date:
            valid.append((item_id, seen_date))
    if not valid:
        return 0
    try:
        await init_web_db(db_path)
        async with _connect(db_path) as db:
            await db.execute("BEGIN IMMEDIATE")
            cursor = await db.executemany(
                """
                UPDATE items
                SET last_seen_date = CASE
                    WHEN last_seen_date IS NULL OR last_seen_date = ''
                        THEN ?
                    WHEN last_seen_date < ?
                        THEN ?
                    ELSE last_seen_date
                END
                WHERE id = ?
                """,
                (
                    (seen_date, seen_date, seen_date, item_id)
                    for item_id, seen_date in valid
                ),
            )
            await db.commit()
        return max(0, cursor.rowcount)
    except (sqlite3.Error, OSError) as exc:
        raise LocalDbError(f"retention clock merge failed: {exc}") from exc


# ---------------------------------------------------------------------------
# Admin dashboard aggregates (read-only; user deletion is a separate primitive)
# ---------------------------------------------------------------------------
#
# 这些聚合查询只服务于 /admin 监控面板且全部只读；用户删除另走独立事务。
# 它们从不 SELECT ``users.token`` 或 ``users.password_hash``：两者都是用户
# 的认证凭据，不能出现在任何面板响应里。
# 互动时间戳以 UTC 保存，逐日面板统一转换到配置的 analytics 时区；日报
# ``report_date`` 仍沿用管线自己的日期键。

# 面板列表类查询的默认上限，避免库变大后一次性拉全表。
ADMIN_RUNS_LIMIT = 30
ADMIN_COMMENTS_LIMIT = 30
ADMIN_TOP_ITEMS_LIMIT = 15
ADMIN_TOP_PAGES_LIMIT = 10
ADMIN_USER_TOP_PATHS_LIMIT = 3
ADMIN_ACTIVITY_DAYS = PAGE_VIEW_ANALYTICS_DAYS

_PAGE_VIEW_IDENTITY_CTES = """
    WITH window_events AS (
        SELECT user_id, visitor_hash, session_hash, path, analytics_date,
               created_at
        FROM page_view_events
        WHERE analytics_date >= ? AND analytics_date <= ?
    ),
    visitor_users AS (
        SELECT visitor_hash,
               CASE WHEN COUNT(DISTINCT user_id) = 1 THEN MIN(user_id) END
                   AS inferred_user_id
        FROM window_events
        WHERE user_id IS NOT NULL
        GROUP BY visitor_hash
    ),
    identified AS (
        SELECT e.*,
               COALESCE(e.user_id, vu.inferred_user_id) AS attributed_user_id
        FROM window_events e
        LEFT JOIN visitor_users vu ON vu.visitor_hash = e.visitor_hash
    )
"""

_PAGE_VIEW_DAILY_IDENTITY_CTES = """
    WITH window_events AS (
        SELECT user_id, visitor_hash, session_hash, path, analytics_date,
               created_at
        FROM page_view_events
        WHERE analytics_date >= ? AND analytics_date <= ?
    ),
    visitor_users AS (
        SELECT analytics_date, visitor_hash,
               CASE WHEN COUNT(DISTINCT user_id) = 1 THEN MIN(user_id) END
                   AS inferred_user_id
        FROM window_events
        WHERE user_id IS NOT NULL
        GROUP BY analytics_date, visitor_hash
    ),
    identified AS (
        SELECT e.*,
               COALESCE(e.user_id, vu.inferred_user_id) AS attributed_user_id
        FROM window_events e
        LEFT JOIN visitor_users vu
          ON vu.analytics_date = e.analytics_date
         AND vu.visitor_hash = e.visitor_hash
    )
"""

_ADMIN_USER_COLUMNS = """
    u.id, u.nickname, u.is_admin, u.created_at, u.profile_updated_at,
    u.avatar_version,
    CASE
        WHEN u.profile_text IS NOT NULL AND TRIM(u.profile_text) <> '' THEN 1
        ELSE 0
    END AS has_profile
"""


async def admin_get_user(db_path: Path, user_id: int) -> dict[str, Any] | None:
    """Return one user's non-secret columns, or None when the id is unknown."""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            f"SELECT {_ADMIN_USER_COLUMNS}, u.profile_text, u.profile_feedback_cursor"
            " FROM users u WHERE u.id = ?",
            (user_id,),
        )
        row = await cursor.fetchone()
    if row is None:
        return None
    user = dict(row)
    user["is_admin"] = bool(user["is_admin"])
    user["has_profile"] = bool(user["has_profile"])
    return user


async def admin_totals(
    db_path: Path, *, analytics_timezone: str = "Asia/Shanghai"
) -> dict[str, Any]:
    """Site-wide row counts, including per-status breakdowns."""

    interaction_cutoff = _interaction_analytics_cutoff()
    analytics_window, _, _ = _analytics_calendar_window(analytics_timezone)
    analytics_first, analytics_last = analytics_window[0], analytics_window[-1]

    async def scalar(db: aiosqlite.Connection, query: str) -> int:
        cursor = await db.execute(query)
        row = await cursor.fetchone()
        return int(row[0] if row else 0)

    async def grouped(
        db: aiosqlite.Connection,
        query: str,
        params: tuple[Any, ...] = (),
    ) -> dict[str, int]:
        cursor = await db.execute(query, params)
        return {str(row[0]): int(row[1]) for row in await cursor.fetchall()}

    async with _connect(db_path) as db:
        totals: dict[str, Any] = {
            "users": await scalar(db, "SELECT COUNT(*) FROM users"),
            "items": await scalar(db, "SELECT COUNT(*) FROM items"),
            "runs": await scalar(db, "SELECT COUNT(*) FROM runs"),
            "edition_items": await scalar(db, "SELECT COUNT(*) FROM edition_items"),
            "favorites": await scalar(db, "SELECT COUNT(*) FROM favorites"),
            "comments": await scalar(db, "SELECT COUNT(*) FROM comments"),
            "notifications": await scalar(db, "SELECT COUNT(*) FROM notifications"),
            "canonical_sources": await scalar(
                db, "SELECT COUNT(*) FROM canonical_sources"
            ),
            "user_editions": await scalar(db, "SELECT COUNT(*) FROM user_editions"),
            "topic_weights": await scalar(
                db, "SELECT COUNT(*) FROM user_topic_weights"
            ),
            "feedback_by_signal": await grouped(
                db, "SELECT signal, COUNT(*) FROM feedback GROUP BY signal"
            ),
            "interaction_events_by_type_30d": await grouped(
                db,
                "SELECT event_type, COUNT(*) FROM interaction_events"
                " WHERE created_at >= ? GROUP BY event_type",
                (interaction_cutoff,),
            ),
            "user_sources_by_status": await grouped(
                db, "SELECT status, COUNT(*) FROM user_sources GROUP BY status"
            ),
            "interests_by_status": await grouped(
                db,
                "SELECT status, COUNT(*) FROM user_interest_subscriptions"
                " GROUP BY status",
            ),
            "source_requests_by_status": await grouped(
                db, "SELECT status, COUNT(*) FROM source_requests GROUP BY status"
            ),
        }
        cursor = await db.execute(
            _PAGE_VIEW_IDENTITY_CTES
            + """
            SELECT COUNT(*) AS page_views,
                   COUNT(DISTINCT session_hash) AS sessions,
                   COUNT(DISTINCT CASE WHEN attributed_user_id IS NOT NULL
                                       THEN attributed_user_id END)
                       AS registered_visitors,
                   COUNT(DISTINCT CASE WHEN attributed_user_id IS NULL
                                       THEN visitor_hash END)
                       AS anonymous_visitors
            FROM identified
            """,
            (analytics_first, analytics_last),
        )
        page_views = await cursor.fetchone()
    totals["feedback"] = sum(totals["feedback_by_signal"].values())
    totals["interaction_events_30d"] = sum(
        totals["interaction_events_by_type_30d"].values()
    )
    registered_visitors = int(page_views["registered_visitors"] or 0)
    anonymous_visitors = int(page_views["anonymous_visitors"] or 0)
    totals.update(
        {
            "page_views_30d": int(page_views["page_views"] or 0),
            "unique_visitors_30d": registered_visitors + anonymous_visitors,
            "sessions_30d": int(page_views["sessions"] or 0),
            "registered_visitors_30d": registered_visitors,
            "anonymous_visitors_30d": anonymous_visitors,
        }
    )
    return totals


async def admin_top_pages(
    db_path: Path,
    *,
    analytics_timezone: str = "Asia/Shanghai",
    limit: int = ADMIN_TOP_PAGES_LIMIT,
) -> list[dict[str, Any]]:
    """Most-viewed frontend paths in the current local 30-day window."""

    window, _, _ = _analytics_calendar_window(analytics_timezone)
    async with _connect(db_path) as db:
        cursor = await db.execute(
            _PAGE_VIEW_IDENTITY_CTES
            + """
            SELECT path, COUNT(*) AS page_views,
                   COUNT(DISTINCT session_hash) AS sessions,
                   COUNT(DISTINCT CASE WHEN attributed_user_id IS NOT NULL
                                       THEN attributed_user_id END)
                       AS registered_visitors,
                   COUNT(DISTINCT CASE WHEN attributed_user_id IS NULL
                                       THEN visitor_hash END)
                       AS anonymous_visitors
            FROM identified
            GROUP BY path
            ORDER BY page_views DESC, path ASC
            LIMIT ?
            """,
            (window[0], window[-1], limit),
        )
        rows = await cursor.fetchall()
    pages = []
    for row in rows:
        entry = dict(row)
        entry["unique_visitors"] = int(entry.pop("registered_visitors")) + int(
            entry.pop("anonymous_visitors")
        )
        pages.append(entry)
    return pages


async def admin_list_users(
    db_path: Path, *, analytics_timezone: str = "Asia/Shanghai"
) -> list[dict[str, Any]]:
    """Per-user activity aggregates in one pass (no N+1 over ``user_stats``).

    ``last_active_at`` is the newest of that user's feedback, recent raw
    interaction, favorite, and comment timestamps; SQLite's multi-argument
    ``MAX`` is scalar, and the ``''`` fallbacks sort below any ISO timestamp,
    so an entirely inactive user yields ``''`` which is normalised to ``None``.
    """

    interaction_cutoff = _interaction_analytics_cutoff()
    analytics_window, _, _ = _analytics_calendar_window(analytics_timezone)
    analytics_first, analytics_last = analytics_window[0], analytics_window[-1]
    async with _connect(db_path) as db:
        cursor = await db.execute(
            f"""
            SELECT {_ADMIN_USER_COLUMNS},
                   COALESCE(fb.like_count, 0) AS like_count,
                   COALESCE(fb.dislike_count, 0) AS dislike_count,
                   COALESCE(fb.click_count, 0) AS click_count,
                   COALESCE(ev.original_open_count, 0)
                       AS original_open_count_30d,
                   COALESCE(ev.expand_count, 0) AS expand_count_30d,
                   COALESCE(fav.n, 0) AS favorite_count,
                   COALESCE(cm.n, 0) AS comment_count,
                   COALESCE(src.n, 0) AS source_count,
                   COALESCE(isub.n, 0) AS interest_count,
                   COALESCE(sr.n, 0) AS source_request_count,
                   COALESCE(sr.pending, 0) AS pending_source_request_count,
                   COALESCE(tw.n, 0) AS topic_weight_count,
                   ed.report_date AS latest_edition_date,
                   ed.item_count AS latest_edition_item_count,
                   ed.is_complete AS latest_edition_complete,
                   COALESCE(pv.page_view_count, 0) AS page_view_count_30d,
                   COALESCE(pv.session_count, 0) AS session_count_30d,
                   COALESCE(pv.active_days, 0) AS visit_active_days_30d,
                   pv.last_visited_at,
                   MAX(
                       COALESCE(fb.last_at, ''),
                       COALESCE(ev.last_at, ''),
                       COALESCE(fav.last_at, ''),
                       COALESCE(cm.last_at, '')
                   ) AS last_active_at
            FROM users u
            LEFT JOIN (
                SELECT user_id,
                       SUM(CASE WHEN signal = 'like' THEN 1 ELSE 0 END) AS like_count,
                       SUM(CASE WHEN signal = 'dislike' THEN 1 ELSE 0 END)
                           AS dislike_count,
                       SUM(CASE WHEN signal = 'click' THEN 1 ELSE 0 END)
                           AS click_count,
                       MAX(created_at) AS last_at
                FROM feedback GROUP BY user_id
            ) fb ON fb.user_id = u.id
            LEFT JOIN (
                SELECT user_id,
                       SUM(CASE WHEN event_type = 'original_open' THEN 1 ELSE 0 END)
                           AS original_open_count,
                       SUM(CASE WHEN event_type = 'expand' THEN 1 ELSE 0 END)
                           AS expand_count,
                       MAX(created_at) AS last_at
                FROM interaction_events
                WHERE created_at >= ?
                GROUP BY user_id
            ) ev ON ev.user_id = u.id
            LEFT JOIN (
                SELECT user_id, COUNT(*) AS n, MAX(created_at) AS last_at
                FROM favorites GROUP BY user_id
            ) fav ON fav.user_id = u.id
            LEFT JOIN (
                SELECT user_id, COUNT(*) AS n, MAX(created_at) AS last_at
                FROM comments GROUP BY user_id
            ) cm ON cm.user_id = u.id
            LEFT JOIN (
                SELECT user_id, COUNT(*) AS n FROM user_sources
                WHERE status = 'active' GROUP BY user_id
            ) src ON src.user_id = u.id
            LEFT JOIN (
                SELECT user_id, COUNT(*) AS n FROM user_interest_subscriptions
                WHERE status = 'active' GROUP BY user_id
            ) isub ON isub.user_id = u.id
            LEFT JOIN (
                SELECT user_id, COUNT(*) AS n,
                       SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END) AS pending
                FROM source_requests GROUP BY user_id
            ) sr ON sr.user_id = u.id
            LEFT JOIN (
                SELECT user_id, COUNT(*) AS n FROM user_topic_weights
                GROUP BY user_id
            ) tw ON tw.user_id = u.id
            LEFT JOIN user_editions ed
                ON ed.user_id = u.id
               AND ed.report_date = (
                    SELECT MAX(report_date) FROM user_editions e2
                    WHERE e2.user_id = u.id
                )
            LEFT JOIN (
                SELECT user_id,
                       SUM(CASE WHEN analytics_date >= ? AND analytics_date <= ?
                                THEN 1 ELSE 0 END) AS page_view_count,
                       COUNT(DISTINCT CASE
                           WHEN analytics_date >= ? AND analytics_date <= ?
                           THEN session_hash END) AS session_count,
                       COUNT(DISTINCT CASE
                           WHEN analytics_date >= ? AND analytics_date <= ?
                           THEN analytics_date END) AS active_days,
                       MAX(created_at) AS last_visited_at
                FROM page_view_events
                WHERE user_id IS NOT NULL
                GROUP BY user_id
            ) pv ON pv.user_id = u.id
            ORDER BY u.id ASC
            """,
            (
                interaction_cutoff,
                analytics_first,
                analytics_last,
                analytics_first,
                analytics_last,
                analytics_first,
                analytics_last,
            ),
        )
        rows = await cursor.fetchall()
        cursor = await db.execute(
            """
            SELECT user_id, path, COUNT(*) AS page_views
            FROM page_view_events
            WHERE user_id IS NOT NULL
              AND analytics_date >= ? AND analytics_date <= ?
            GROUP BY user_id, path
            ORDER BY user_id ASC, page_views DESC, path ASC
            """,
            (analytics_first, analytics_last),
        )
        path_rows = await cursor.fetchall()
    top_paths: dict[int, list[dict[str, Any]]] = {}
    for path_row in path_rows:
        paths = top_paths.setdefault(int(path_row["user_id"]), [])
        if len(paths) < ADMIN_USER_TOP_PATHS_LIMIT:
            paths.append(
                {
                    "path": str(path_row["path"]),
                    "page_views": int(path_row["page_views"]),
                }
            )
    users = []
    for row in rows:
        user = dict(row)
        user["is_admin"] = bool(user["is_admin"])
        user["has_profile"] = bool(user["has_profile"])
        user["last_active_at"] = user["last_active_at"] or None
        if user["latest_edition_complete"] is not None:
            user["latest_edition_complete"] = bool(user["latest_edition_complete"])
        user["feedback_count"] = (
            user["like_count"] + user["dislike_count"] + user["click_count"]
        )
        user["top_paths_30d"] = top_paths.get(int(user["id"]), [])
        users.append(user)
    return users


async def admin_daily_activity(
    db_path: Path,
    *,
    days: int = ADMIN_ACTIVITY_DAYS,
    analytics_timezone: str = "Asia/Shanghai",
) -> list[dict[str, Any]]:
    """Per-day editions, engagement, and visits on one local-day axis.

    The returned list always covers the full calendar window in ascending
    date order, so days without a run appear with ``has_run=False`` instead of
    being silently skipped.
    """

    window, since_at, until_at = _analytics_calendar_window(
        analytics_timezone, days=days
    )
    since = window[0]
    window_dates = set(window)

    async def by_date(
        db: aiosqlite.Connection,
        query: str,
        params: tuple[Any, ...] | None = None,
    ) -> dict[str, Any]:
        cursor = await db.execute(query, params or (since,))
        return {str(row[0]): row for row in await cursor.fetchall()}

    async with _connect(db_path) as db:
        editions = await by_date(
            db,
            "SELECT report_date, COUNT(*) FROM edition_items"
            " WHERE report_date >= ? GROUP BY report_date",
        )
        runs = await by_date(
            db,
            "SELECT report_date, run_id, generated_at FROM runs"
            " WHERE report_date >= ?",
        )
        cursor = await db.execute(
            "SELECT created_at, user_id FROM feedback"
            " WHERE created_at >= ? AND created_at < ?",
            (since_at, until_at),
        )
        feedback_rows = await cursor.fetchall()
        cursor = await db.execute(
            "SELECT created_at, user_id, event_type FROM interaction_events"
            " WHERE created_at >= ? AND created_at < ?",
            (since_at, until_at),
        )
        interaction_rows = await cursor.fetchall()
        cursor = await db.execute(
            "SELECT created_at, user_id FROM comments"
            " WHERE created_at >= ? AND created_at < ?",
            (since_at, until_at),
        )
        comment_rows = await cursor.fetchall()
        cursor = await db.execute(
            "SELECT created_at, user_id FROM favorites"
            " WHERE created_at >= ? AND created_at < ?",
            (since_at, until_at),
        )
        favorite_rows = await cursor.fetchall()
        personal = await by_date(
            db,
            "SELECT report_date, COUNT(*),"
            " SUM(CASE WHEN is_complete = 1 THEN 1 ELSE 0 END)"
            " FROM user_editions WHERE report_date >= ? GROUP BY report_date",
        )
        cursor = await db.execute(
            _PAGE_VIEW_DAILY_IDENTITY_CTES
            + """
            SELECT analytics_date, COUNT(*) AS page_views,
                   COUNT(DISTINCT session_hash) AS sessions,
                   COUNT(DISTINCT CASE WHEN attributed_user_id IS NOT NULL
                                       THEN attributed_user_id END)
                       AS registered_visitors,
                   COUNT(DISTINCT CASE WHEN attributed_user_id IS NULL
                                       THEN visitor_hash END)
                       AS anonymous_visitors
            FROM identified
            GROUP BY analytics_date
            """,
            (window[0], window[-1]),
        )
        page_view_rows = await cursor.fetchall()

    feedback_counts: dict[str, int] = {}
    interaction_counts: dict[str, list[int]] = {}
    active_user_ids: dict[str, set[int]] = {}
    comment_counts: dict[str, int] = {}

    def local_day(created_at: str) -> str:
        return _analytics_date(created_at, analytics_timezone)

    for row in feedback_rows:
        day = local_day(str(row["created_at"]))
        if day in window_dates:
            feedback_counts[day] = feedback_counts.get(day, 0) + 1
            active_user_ids.setdefault(day, set()).add(int(row["user_id"]))
    for row in interaction_rows:
        day = local_day(str(row["created_at"]))
        if day not in window_dates:
            continue
        counts = interaction_counts.setdefault(day, [0, 0])
        if row["event_type"] == "original_open":
            counts[0] += 1
        elif row["event_type"] == "expand":
            counts[1] += 1
        active_user_ids.setdefault(day, set()).add(int(row["user_id"]))
    for row in comment_rows:
        day = local_day(str(row["created_at"]))
        if day in window_dates:
            comment_counts[day] = comment_counts.get(day, 0) + 1
            active_user_ids.setdefault(day, set()).add(int(row["user_id"]))
    for row in favorite_rows:
        day = local_day(str(row["created_at"]))
        if day in window_dates:
            active_user_ids.setdefault(day, set()).add(int(row["user_id"]))

    page_views = {str(row["analytics_date"]): dict(row) for row in page_view_rows}

    activity = []
    for date in window:
        run_row = runs.get(date)
        interaction_row = interaction_counts.get(date, [0, 0])
        page_view_row = page_views.get(date)
        personal_row = personal.get(date)
        registered_visitors = (
            int(page_view_row["registered_visitors"] or 0) if page_view_row else 0
        )
        anonymous_visitors = (
            int(page_view_row["anonymous_visitors"] or 0) if page_view_row else 0
        )
        activity.append(
            {
                "date": date,
                "has_run": run_row is not None,
                "run_id": run_row[1] if run_row else None,
                "generated_at": run_row[2] if run_row else None,
                "edition_items": int(editions[date][1]) if date in editions else 0,
                "feedback": feedback_counts.get(date, 0),
                "active_users": len(active_user_ids.get(date, set())),
                "original_opens": interaction_row[0],
                "expands": interaction_row[1],
                "comments": comment_counts.get(date, 0),
                "page_views": (
                    int(page_view_row["page_views"] or 0) if page_view_row else 0
                ),
                "unique_visitors": registered_visitors + anonymous_visitors,
                "sessions": (
                    int(page_view_row["sessions"] or 0) if page_view_row else 0
                ),
                "registered_visitors": registered_visitors,
                "anonymous_visitors": anonymous_visitors,
                "personal_editions": int(personal_row[1]) if personal_row else 0,
                "complete_personal_editions": (
                    int(personal_row[2] or 0) if personal_row else 0
                ),
            }
        )
    return activity


async def admin_list_runs(
    db_path: Path, *, limit: int = ADMIN_RUNS_LIMIT
) -> list[dict[str, Any]]:
    """Recent pipeline runs with decoded metadata and their edition size.

    ``summary_markdown`` is deliberately not selected (it is the whole daily
    report); only its length is reported so the panel can flag empty output.
    """

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT r.report_date, r.run_id, r.generated_at, r.metadata_json,
                   LENGTH(COALESCE(r.summary_markdown, '')) AS markdown_length,
                   LENGTH(COALESCE(r.brief_zh, '')) AS brief_length,
                   (
                       SELECT COUNT(*) FROM edition_items e
                       WHERE e.report_date = r.report_date
                   ) AS edition_items
            FROM runs r
            ORDER BY r.report_date DESC
            LIMIT ?
            """,
            (limit,),
        )
        rows = await cursor.fetchall()
    return [decode_run_row(row) for row in rows]


async def admin_recent_comments(
    db_path: Path, *, limit: int = ADMIN_COMMENTS_LIMIT
) -> list[dict[str, Any]]:
    """Newest comments across the whole site, with author and item titles."""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT c.id, c.user_id, c.item_id, c.parent_id, c.body, c.created_at,
                   u.nickname, i.title, i.title_zh
            FROM comments c
            LEFT JOIN users u ON u.id = c.user_id
            LEFT JOIN items i ON i.id = c.item_id
            ORDER BY c.id DESC
            LIMIT ?
            """,
            (limit,),
        )
        rows = await cursor.fetchall()
    return [dict(row) for row in rows]


async def admin_top_items(
    db_path: Path, *, limit: int = ADMIN_TOP_ITEMS_LIMIT
) -> list[dict[str, Any]]:
    """Items with the most crowd engagement, ignoring items nobody touched."""

    interaction_cutoff = _interaction_analytics_cutoff()
    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT i.id, i.title, i.title_zh, i.source, i.url, i.total_score,
                   COALESCE(fb.likes, 0) AS likes,
                   COALESCE(fb.dislikes, 0) AS dislikes,
                   COALESCE(fb.clicks, 0) AS clicks,
                   COALESCE(ev.original_opens, 0) AS original_opens_30d,
                   COALESCE(ev.expands, 0) AS expands_30d,
                   COALESCE(fav.n, 0) AS favorites,
                   COALESCE(cm.n, 0) AS comments,
                   (
                       SELECT MAX(report_date) FROM edition_items e
                       WHERE e.item_id = i.id
                   ) AS report_date
            FROM items i
            LEFT JOIN (
                SELECT item_id,
                       SUM(CASE WHEN signal = 'like' THEN 1 ELSE 0 END) AS likes,
                       SUM(CASE WHEN signal = 'dislike' THEN 1 ELSE 0 END) AS dislikes,
                       SUM(CASE WHEN signal = 'click' THEN 1 ELSE 0 END) AS clicks
                FROM feedback GROUP BY item_id
            ) fb ON fb.item_id = i.id
            LEFT JOIN (
                SELECT item_id,
                       SUM(CASE WHEN event_type = 'original_open' THEN 1 ELSE 0 END)
                           AS original_opens,
                       SUM(CASE WHEN event_type = 'expand' THEN 1 ELSE 0 END)
                           AS expands
                FROM interaction_events
                WHERE created_at >= ?
                GROUP BY item_id
            ) ev ON ev.item_id = i.id
            LEFT JOIN (
                SELECT item_id, COUNT(*) AS n FROM favorites GROUP BY item_id
            ) fav ON fav.item_id = i.id
            LEFT JOIN (
                SELECT item_id, COUNT(*) AS n FROM comments GROUP BY item_id
            ) cm ON cm.item_id = i.id
            WHERE COALESCE(fb.likes, 0) + COALESCE(fb.dislikes, 0)
                + COALESCE(fb.clicks, 0) + COALESCE(fav.n, 0)
                + COALESCE(cm.n, 0) + COALESCE(ev.original_opens, 0)
                + COALESCE(ev.expands, 0) > 0
            ORDER BY (
                         likes * 3 + favorites * 3 + comments * 2
                         + original_opens_30d + expands_30d
                     ) DESC,
                     dislikes ASC, i.total_score DESC
            LIMIT ?
            """,
            (interaction_cutoff, limit),
        )
        rows = await cursor.fetchall()
    return [dict(row) for row in rows]


async def admin_list_source_requests(
    db_path: Path, *, status: str | None = None, limit: int = 50
) -> list[dict[str, Any]]:
    """Source requests across all users, newest first, with author nicknames."""

    query = """
        SELECT s.*, u.nickname
        FROM source_requests s
        LEFT JOIN users u ON u.id = s.user_id
    """
    params: list[Any] = []
    if status is not None:
        query += " WHERE s.status = ?"
        params.append(status)
    query += " ORDER BY s.id DESC LIMIT ?"
    params.append(limit)
    async with _connect(db_path) as db:
        cursor = await db.execute(query, params)
        rows = await cursor.fetchall()
    return [_decode_source_request_row(row) for row in rows]


async def admin_user_comments(
    db_path: Path, user_id: int, *, limit: int = 50
) -> list[dict[str, Any]]:
    """One user's newest comments joined with the commented item's titles."""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT c.id, c.item_id, c.parent_id, c.body, c.created_at,
                   i.title, i.title_zh
            FROM comments c
            LEFT JOIN items i ON i.id = c.item_id
            WHERE c.user_id = ?
            ORDER BY c.id DESC
            LIMIT ?
            """,
            (user_id, limit),
        )
        rows = await cursor.fetchall()
    return [dict(row) for row in rows]


async def admin_user_visit_detail(
    db_path: Path,
    user_id: int,
    *,
    analytics_timezone: str = "Asia/Shanghai",
) -> dict[str, Any]:
    """Retained visit bounds plus non-empty daily history for one user."""

    window, _, _ = _analytics_calendar_window(analytics_timezone)
    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT MIN(created_at) AS first_visited_at,
                   MAX(created_at) AS last_visited_at
            FROM page_view_events
            WHERE user_id = ?
            """,
            (user_id,),
        )
        bounds = await cursor.fetchone()
        cursor = await db.execute(
            """
            SELECT analytics_date, COUNT(*) AS page_views,
                   COUNT(DISTINCT session_hash) AS sessions
            FROM page_view_events
            WHERE user_id = ?
              AND analytics_date >= ? AND analytics_date <= ?
            GROUP BY analytics_date
            ORDER BY analytics_date DESC
            """,
            (user_id, window[0], window[-1]),
        )
        history_rows = await cursor.fetchall()
        cursor = await db.execute(
            """
            SELECT path, COUNT(*) AS page_views
            FROM page_view_events
            WHERE user_id = ?
              AND analytics_date >= ? AND analytics_date <= ?
            GROUP BY path
            ORDER BY page_views DESC, path ASC
            LIMIT 1
            """,
            (user_id, window[0], window[-1]),
        )
        top_path_row = await cursor.fetchone()
    return {
        "first_visited_at": bounds["first_visited_at"] if bounds else None,
        "last_visited_at": bounds["last_visited_at"] if bounds else None,
        "top_path": dict(top_path_row) if top_path_row else None,
        "visit_history": [dict(row) for row in history_rows],
    }


async def admin_user_edition_history(
    db_path: Path, user_id: int, *, limit: int = ADMIN_ACTIVITY_DAYS
) -> list[dict[str, Any]]:
    """Per-day materialized personal editions with their origin breakdown."""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT e.report_date, e.is_complete, e.item_count, e.generated_at,
                   e.base_run_id,
                   SUM(CASE WHEN x.origin = 'core' THEN 1 ELSE 0 END) AS core_count,
                   SUM(CASE WHEN x.origin = 'profile' THEN 1 ELSE 0 END)
                       AS profile_count,
                   SUM(CASE WHEN x.origin = 'source' THEN 1 ELSE 0 END)
                       AS source_count,
                   SUM(CASE WHEN x.origin = 'interest' THEN 1 ELSE 0 END)
                       AS interest_count,
                   SUM(CASE WHEN x.origin = 'explore' THEN 1 ELSE 0 END)
                       AS explore_count
            FROM user_editions e
            LEFT JOIN user_edition_items x
                ON x.user_id = e.user_id AND x.report_date = e.report_date
            WHERE e.user_id = ?
            GROUP BY e.report_date
            ORDER BY e.report_date DESC
            LIMIT ?
            """,
            (user_id, limit),
        )
        rows = await cursor.fetchall()
    history = []
    for row in rows:
        entry = dict(row)
        entry["is_complete"] = bool(entry["is_complete"])
        history.append(entry)
    return history
