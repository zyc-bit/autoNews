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
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4
from weakref import WeakKeyDictionary

import aiosqlite
import orjson

from autonews.exceptions import LocalDbError
from autonews.models import CandidateItem, NewsRun
from autonews.nickname_policy import ensure_nickname_allowed
from autonews.storage import PRIVATE_METADATA_KEYS, report_date

logger = logging.getLogger(__name__)

_FEEDBACK_SIGNAL_VALUES = {"like": 1.0, "click": 0.3, "dislike": -1.0}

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
    explore INTEGER NOT NULL DEFAULT 0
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
    profile_text TEXT,
    profile_updated_at TEXT,
    profile_feedback_cursor INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    item_id TEXT NOT NULL,
    signal TEXT NOT NULL CHECK(signal IN ('like', 'dislike', 'click')),
    created_at TEXT NOT NULL,
    UNIQUE (user_id, item_id, signal)
);
CREATE INDEX IF NOT EXISTS feedback_item_id_idx ON feedback (item_id, signal);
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
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    type TEXT NOT NULL CHECK(type IN ('comment_reply')),
    item_id TEXT NOT NULL,
    comment_id INTEGER NOT NULL,
    actor_nickname TEXT NOT NULL,
    excerpt TEXT NOT NULL,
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


def _json_dumps(value: object) -> str:
    return orjson.dumps(value).decode("utf-8")


def _json_loads_list(value: str | None) -> list[Any]:
    if not value:
        return []
    parsed = orjson.loads(value)
    return parsed if isinstance(parsed, list) else []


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


async def _init_web_db_locked(db_path: Path) -> None:
    """Initialize/migrate one database while its per-path lock is held."""

    async with _connect(db_path) as db:
        await db.execute("PRAGMA journal_mode=WAL")
        await db.executescript(SCHEMA_DDL)
        # 平滑迁移：CREATE TABLE IF NOT EXISTS 不会给老表加列，缺列时 ALTER TABLE 补齐
        cursor = await db.execute("PRAGMA table_info(items)")
        item_columns = {row["name"] for row in await cursor.fetchall()}
        for column in ("image_url", "image_alt", "image_source"):
            if column not in item_columns:
                await db.execute(f"ALTER TABLE items ADD COLUMN {column} TEXT")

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


def run_row_from_newsrun(run: NewsRun, date: str) -> dict[str, Any]:
    """Map a NewsRun to a ``runs`` row; private sync metadata stays out of the web DB."""

    public_metadata = {
        key: value
        for key, value in run.metadata.items()
        if key not in PRIVATE_METADATA_KEYS
    }
    return {
        "report_date": date,
        "run_id": run.id,
        "generated_at": run.generated_at.isoformat(),
        "summary_markdown": run.markdown,
        "brief_zh": run.brief_zh,
        "metadata_json": _json_dumps(public_metadata),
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
                INSERT INTO items ({", ".join(item_columns)})
                VALUES ({placeholders})
                ON CONFLICT(id) DO UPDATE SET {update_clause}
                """,
                values,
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
    """Per-item like/dislike/favorite counts plus the requesting user's state."""

    stats = {
        item_id: {
            "like_count": 0,
            "dislike_count": 0,
            "favorite_count": 0,
            "comment_count": 0,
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
        cursor = await db.execute(
            f"""
            SELECT item_id, COUNT(*) AS n FROM comments
            WHERE item_id IN ({placeholders})
            GROUP BY item_id
            """,
            item_ids,
        )
        for row in await cursor.fetchall():
            stats[row["item_id"]]["comment_count"] = row["n"]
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


async def create_user(db_path: Path, nickname: str, *, token: str) -> dict[str, Any]:
    """Insert an allowed user; reject reserved or duplicate nicknames."""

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
        "created_at": created_at,
    }


def _decode_user_row(row: aiosqlite.Row) -> dict[str, Any]:
    return dict(row)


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


async def user_stats(db_path: Path, user_id: int) -> dict[str, int]:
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
    like_count = counts.get("like", 0)
    dislike_count = counts.get("dislike", 0)
    click_count = counts.get("click", 0)
    return {
        "feedback_count": like_count + dislike_count + click_count,
        "like_count": like_count,
        "dislike_count": dislike_count,
        "click_count": click_count,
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


async def add_feedback(
    db_path: Path, user_id: int, item_id: str, signal: str
) -> bool:
    """Insert one feedback row; False when it already existed (idempotent)."""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            INSERT OR IGNORE INTO feedback (user_id, item_id, signal, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (user_id, item_id, signal, _utc_now()),
        )
        await db.commit()
        return cursor.rowcount > 0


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
        await db.commit()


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
    db_path: Path, user_id: int, item_id: str, *, on: bool
) -> bool:
    """Set or clear a favorite; returns the resulting is_favorite state."""

    async with _connect(db_path) as db:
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
) -> dict[str, Any]:
    created_at = _utc_now()
    async with _connect(db_path) as db:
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
            SELECT c.id, c.body, c.created_at, c.parent_id, u.nickname,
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
# Notifications（回复提醒等站内通知）
# ---------------------------------------------------------------------------


async def add_notification(
    db_path: Path,
    user_id: int,
    *,
    type: str,
    item_id: str,
    comment_id: int,
    actor_nickname: str,
    excerpt: str,
) -> dict[str, Any]:
    """给 user_id 写入一条通知并返回该行。"""

    created_at = _utc_now()
    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            INSERT INTO notifications
                (user_id, type, item_id, comment_id, actor_nickname, excerpt, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (user_id, type, item_id, comment_id, actor_nickname, excerpt, created_at),
        )
        await db.commit()
        notification_id = cursor.lastrowid
    return {
        "id": notification_id,
        "user_id": user_id,
        "type": type,
        "item_id": item_id,
        "comment_id": comment_id,
        "actor_nickname": actor_nickname,
        "excerpt": excerpt,
        "created_at": created_at,
        "read_at": None,
    }


async def list_notifications(
    db_path: Path, user_id: int, *, limit: int = 50
) -> tuple[list[dict[str, Any]], int]:
    """某用户的通知（最新在前，附条目标题）与未读数。"""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT n.*, i.title AS item_title
            FROM notifications n LEFT JOIN items i ON i.id = n.item_id
            WHERE n.user_id = ?
            ORDER BY n.id DESC
            LIMIT ?
            """,
            (user_id, limit),
        )
        rows = await cursor.fetchall()
        cursor = await db.execute(
            """
            SELECT COUNT(*) AS n FROM notifications
            WHERE user_id = ? AND read_at IS NULL
            """,
            (user_id,),
        )
        unread_row = await cursor.fetchone()
    unread = unread_row["n"] if unread_row else 0
    return [dict(row) for row in rows], unread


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
                INSERT INTO items ({", ".join(item_columns)})
                VALUES ({placeholders})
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
                    END
                """,
                values,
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
# Admin dashboard (read-only aggregates)
# ---------------------------------------------------------------------------
#
# 这些查询只服务于 /admin 监控面板，全部只读。它们从不 SELECT
# ``users.token``：那是用户的登录凭据，不能出现在任何面板响应里。
# ``feedback``/``comments``/``favorites`` 的 ``created_at`` 与 ``report_date``
# 同为 UTC 日历日（见 ``storage.report_date``），所以按 ``substr(created_at,1,10)``
# 切片可以和日报日期直接对齐。

# 面板列表类查询的默认上限，避免库变大后一次性拉全表。
ADMIN_RUNS_LIMIT = 30
ADMIN_COMMENTS_LIMIT = 30
ADMIN_TOP_ITEMS_LIMIT = 15
ADMIN_ACTIVITY_DAYS = 14

_ADMIN_USER_COLUMNS = """
    u.id, u.nickname, u.created_at, u.profile_updated_at,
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
    user["has_profile"] = bool(user["has_profile"])
    return user


async def admin_totals(db_path: Path) -> dict[str, Any]:
    """Site-wide row counts, including per-status breakdowns."""

    async def scalar(db: aiosqlite.Connection, query: str) -> int:
        cursor = await db.execute(query)
        row = await cursor.fetchone()
        return int(row[0] if row else 0)

    async def grouped(db: aiosqlite.Connection, query: str) -> dict[str, int]:
        cursor = await db.execute(query)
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
    totals["feedback"] = sum(totals["feedback_by_signal"].values())
    return totals


async def admin_list_users(db_path: Path) -> list[dict[str, Any]]:
    """Per-user activity aggregates in one pass (no N+1 over ``user_stats``).

    ``last_active_at`` is the newest of that user's feedback, favorite, and
    comment timestamps; SQLite's multi-argument ``MAX`` is scalar, and the
    ``''`` fallbacks sort below any ISO timestamp, so an entirely inactive
    user yields ``''`` which is normalised to ``None`` here.
    """

    async with _connect(db_path) as db:
        cursor = await db.execute(
            f"""
            SELECT {_ADMIN_USER_COLUMNS},
                   COALESCE(fb.like_count, 0) AS like_count,
                   COALESCE(fb.dislike_count, 0) AS dislike_count,
                   COALESCE(fb.click_count, 0) AS click_count,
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
                   MAX(
                       COALESCE(fb.last_at, ''),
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
            ORDER BY u.id ASC
            """
        )
        rows = await cursor.fetchall()
    users = []
    for row in rows:
        user = dict(row)
        user["has_profile"] = bool(user["has_profile"])
        user["last_active_at"] = user["last_active_at"] or None
        if user["latest_edition_complete"] is not None:
            user["latest_edition_complete"] = bool(user["latest_edition_complete"])
        user["feedback_count"] = (
            user["like_count"] + user["dislike_count"] + user["click_count"]
        )
        users.append(user)
    return users


async def admin_daily_activity(
    db_path: Path, *, days: int = ADMIN_ACTIVITY_DAYS
) -> list[dict[str, Any]]:
    """Per-day edition size and engagement over the last ``days`` UTC days.

    The returned list always covers the full calendar window in ascending
    date order, so days without a run appear with ``has_run=False`` instead of
    being silently skipped.
    """

    today = datetime.now(UTC).date()
    window = [
        (today - timedelta(days=offset)).isoformat()
        for offset in range(days - 1, -1, -1)
    ]
    since = window[0]

    async def by_date(db: aiosqlite.Connection, query: str) -> dict[str, Any]:
        cursor = await db.execute(query, (since,))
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
        feedback = await by_date(
            db,
            "SELECT substr(created_at, 1, 10) AS day, COUNT(*),"
            " COUNT(DISTINCT user_id) FROM feedback"
            " WHERE substr(created_at, 1, 10) >= ? GROUP BY day",
        )
        comments = await by_date(
            db,
            "SELECT substr(created_at, 1, 10) AS day, COUNT(*) FROM comments"
            " WHERE substr(created_at, 1, 10) >= ? GROUP BY day",
        )
        personal = await by_date(
            db,
            "SELECT report_date, COUNT(*),"
            " SUM(CASE WHEN is_complete = 1 THEN 1 ELSE 0 END)"
            " FROM user_editions WHERE report_date >= ? GROUP BY report_date",
        )

    activity = []
    for date in window:
        run_row = runs.get(date)
        feedback_row = feedback.get(date)
        personal_row = personal.get(date)
        activity.append(
            {
                "date": date,
                "has_run": run_row is not None,
                "run_id": run_row[1] if run_row else None,
                "generated_at": run_row[2] if run_row else None,
                "edition_items": int(editions[date][1]) if date in editions else 0,
                "feedback": int(feedback_row[1]) if feedback_row else 0,
                "active_users": int(feedback_row[2]) if feedback_row else 0,
                "comments": int(comments[date][1]) if date in comments else 0,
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

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT i.id, i.title, i.title_zh, i.source, i.url, i.total_score,
                   COALESCE(fb.likes, 0) AS likes,
                   COALESCE(fb.dislikes, 0) AS dislikes,
                   COALESCE(fb.clicks, 0) AS clicks,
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
                SELECT item_id, COUNT(*) AS n FROM favorites GROUP BY item_id
            ) fav ON fav.item_id = i.id
            LEFT JOIN (
                SELECT item_id, COUNT(*) AS n FROM comments GROUP BY item_id
            ) cm ON cm.item_id = i.id
            WHERE COALESCE(fb.likes, 0) + COALESCE(fb.dislikes, 0)
                + COALESCE(fb.clicks, 0) + COALESCE(fav.n, 0)
                + COALESCE(cm.n, 0) > 0
            ORDER BY (likes * 3 + favorites * 3 + comments * 2 + clicks) DESC,
                     dislikes ASC, i.total_score DESC
            LIMIT ?
            """,
            (limit,),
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
