"""SQLite and report-file persistence."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import aiosqlite
import orjson

from autonews.models import CandidateItem, NewsRun, ReportPaths
from autonews.scoring import item_keys_from_candidate


def _json_dumps(value: object) -> str:
    return orjson.dumps(value, option=orjson.OPT_INDENT_2 | orjson.OPT_APPEND_NEWLINE).decode(
        "utf-8"
    )


async def init_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    async with aiosqlite.connect(db_path) as db:
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS items (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                url TEXT NOT NULL,
                published_at TEXT NOT NULL,
                source TEXT NOT NULL,
                total_score REAL NOT NULL,
                payload_json TEXT NOT NULL,
                first_seen TEXT NOT NULL,
                last_seen TEXT NOT NULL
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS item_keys (
                key TEXT PRIMARY KEY,
                item_id TEXT NOT NULL
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY,
                generated_at TEXT NOT NULL,
                report_date TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                markdown_path TEXT,
                json_path TEXT
            )
            """
        )
        await db.commit()


async def load_seen_keys(db_path: Path, *, limit: int = 10_000) -> set[str]:
    if not db_path.exists():
        return set()
    async with aiosqlite.connect(db_path) as db:
        rows = await db.execute_fetchall(
            "SELECT key FROM item_keys ORDER BY rowid DESC LIMIT ?", (limit,)
        )
    return {row[0] for row in rows}


async def save_items(db_path: Path, items: list[CandidateItem]) -> None:
    await init_db(db_path)
    now = datetime.now(UTC).isoformat()
    async with aiosqlite.connect(db_path) as db:
        for item in items:
            payload = _json_dumps(item.model_dump(mode="json"))
            existing = await db.execute_fetchall("SELECT first_seen FROM items WHERE id = ?", (item.id,))
            first_seen = existing[0][0] if existing else now
            await db.execute(
                """
                INSERT INTO items (
                    id, title, url, published_at, source, total_score,
                    payload_json, first_seen, last_seen
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    title = excluded.title,
                    url = excluded.url,
                    published_at = excluded.published_at,
                    source = excluded.source,
                    total_score = excluded.total_score,
                    payload_json = excluded.payload_json,
                    last_seen = excluded.last_seen
                """,
                (
                    item.id,
                    item.title,
                    item.url,
                    item.published_at.isoformat(),
                    item.source,
                    item.score.total,
                    payload,
                    first_seen,
                    now,
                ),
            )
            for key in item_keys_from_candidate(item):
                await db.execute(
                    """
                    INSERT INTO item_keys (key, item_id)
                    VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE SET item_id = excluded.item_id
                    """,
                    (key, item.id),
                )
        await db.commit()


def report_date(run: NewsRun) -> str:
    return run.generated_at.astimezone(UTC).date().isoformat()


def write_run_files(run: NewsRun, output_dir: Path) -> NewsRun:
    output_dir.mkdir(parents=True, exist_ok=True)
    data_dir = output_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    date = report_date(run)
    markdown_path = output_dir / f"{date}.md"
    json_path = data_dir / f"{date}.json"
    run.paths = ReportPaths(markdown=str(markdown_path), json=str(json_path))
    markdown_path.write_text(run.markdown, encoding="utf-8")
    json_path.write_text(_json_dumps(run.model_dump(mode="json")), encoding="utf-8")
    return run


async def save_run(db_path: Path, run: NewsRun) -> None:
    await init_db(db_path)
    payload = _json_dumps(run.model_dump(mode="json"))
    async with aiosqlite.connect(db_path) as db:
        await db.execute(
            """
            INSERT INTO runs (
                id, generated_at, report_date, payload_json, markdown_path, json_path
            )
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                payload_json = excluded.payload_json,
                markdown_path = excluded.markdown_path,
                json_path = excluded.json_path
            """,
            (
                run.id,
                run.generated_at.isoformat(),
                report_date(run),
                payload,
                run.paths.markdown if run.paths else None,
                run.paths.json if run.paths else None,
            ),
        )
        await db.commit()


def load_run_json(output_dir: Path, date: str) -> NewsRun:
    path = output_dir / "data" / f"{date}.json"
    payload = orjson.loads(path.read_bytes())
    return NewsRun.model_validate(payload)
