"""Local web business database (users, feedback, editions) backed by SQLite.

This is the single data store for the intranet web stack: daily editions are
mirrored here by the pipeline, and the FastAPI backend plus the personalization
engine read/write users, feedback, favorites, comments, and topic weights.
All tables live in one WAL-mode database file (default
``.runtime/autonews_web.sqlite3``), kept separate from the dedupe database in
``storage.py``.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import aiosqlite
import orjson

from autonews.exceptions import LocalDbError
from autonews.models import CandidateItem, NewsRun
from autonews.storage import PRIVATE_METADATA_KEYS, report_date

logger = logging.getLogger(__name__)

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
CREATE TABLE IF NOT EXISTS user_sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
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
CREATE TABLE IF NOT EXISTS user_edition_items (
    report_date TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    item_id TEXT NOT NULL,
    rank INTEGER NOT NULL,
    PRIMARY KEY (report_date, user_id, item_id)
);
"""

_ITEM_COLUMNS = [
    "id",
    "title",
    "url",
    "source",
    "source_type",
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


@asynccontextmanager
async def _connect(db_path: Path) -> AsyncIterator[aiosqlite.Connection]:
    connection = await aiosqlite.connect(db_path)
    connection.row_factory = aiosqlite.Row
    try:
        yield connection
    finally:
        await connection.close()


async def init_web_db(db_path: Path) -> None:
    """Create the web business tables (idempotent) and enable WAL mode."""

    db_path.parent.mkdir(parents=True, exist_ok=True)
    async with _connect(db_path) as db:
        await db.execute("PRAGMA journal_mode=WAL")
        await db.executescript(SCHEMA_DDL)
        # 平滑迁移：CREATE TABLE IF NOT EXISTS 不会给老表加列，缺列时 ALTER TABLE 补齐
        cursor = await db.execute("PRAGMA table_info(comments)")
        columns = {row["name"] for row in await cursor.fetchall()}
        if "parent_id" not in columns:
            await db.execute("ALTER TABLE comments ADD COLUMN parent_id INTEGER")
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
    """Insert a new user; raises sqlite3.IntegrityError on duplicate nickname."""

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
# User sources (个人「为我推荐」的专属信息源，不影响全局日报)
# ---------------------------------------------------------------------------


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
) -> dict[str, Any]:
    """按 (user_id, url) 幂等写入个人信息源；冲突时更新并复活为 active。"""

    await init_web_db(db_path)
    async with _connect(db_path) as db:
        await db.execute(
            """
            INSERT INTO user_sources
                (user_id, request_id, name, url, source_type, language, weight, status, expires_at, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
            ON CONFLICT(user_id, url) DO UPDATE SET
                name = excluded.name,
                source_type = excluded.source_type,
                language = excluded.language,
                weight = excluded.weight,
                request_id = excluded.request_id,
                expires_at = excluded.expires_at,
                status = 'active'
            """,
            (
                user_id,
                request_id,
                name,
                url,
                source_type,
                language,
                weight,
                expires_at,
                _utc_now(),
            ),
        )
        await db.commit()
        cursor = await db.execute(
            "SELECT * FROM user_sources WHERE user_id = ? AND url = ?",
            (user_id, url),
        )
        row = await cursor.fetchone()
    return dict(row)


async def list_active_user_sources(db_path: Path, *, now_iso: str) -> list[dict[str, Any]]:
    """全部用户当前生效（未过期）的个人信息源，按 user_id, id 排序。"""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT * FROM user_sources
            WHERE status = 'active' AND (expires_at IS NULL OR expires_at > ?)
            ORDER BY user_id, id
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
            SELECT * FROM user_sources
            WHERE user_id = ? AND status != 'removed'
            ORDER BY id DESC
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
# User edition items (「为我推荐」个人版条目)
# ---------------------------------------------------------------------------


async def replace_user_edition_items(
    db_path: Path,
    report_date: str,
    user_id: int,
    item_rows: list[dict[str, Any]],
) -> None:
    """原子替换某用户某天的个人版条目。

    ``item_rows`` 是 item_row_from_candidate() 的输出再附加 ``rank`` 键；
    条目本体 upsert 进全局 items 表，归属关系写入 user_edition_items。
    """

    await init_web_db(db_path)
    item_columns = _ITEM_COLUMNS
    placeholders = ", ".join("?" for _ in item_columns)
    update_clause = ", ".join(f"{column} = excluded.{column}" for column in item_columns)
    async with _connect(db_path) as db:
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
                ON CONFLICT(id) DO UPDATE SET {update_clause}
                """,
                values,
            )
            await db.execute(
                """
                INSERT INTO user_edition_items (report_date, user_id, item_id, rank)
                VALUES (?, ?, ?, ?)
                """,
                (report_date, user_id, item_row["id"], item_row["rank"]),
            )
        await db.commit()


async def list_user_edition_items(
    db_path: Path, report_date: str, user_id: int
) -> list[dict[str, Any]]:
    """某用户某天个人版条目，按 rank 升序返回。"""

    async with _connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT e.report_date, e.rank, i.*
            FROM user_edition_items e JOIN items i ON i.id = e.item_id
            WHERE e.report_date = ? AND e.user_id = ?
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
        items.append(item)
    return items
