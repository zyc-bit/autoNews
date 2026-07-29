"""SQLite and report-file persistence."""

from __future__ import annotations

import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import aiosqlite
import orjson

from autonews.models import CandidateItem, NewsRun, ReportPaths
from autonews.scoring import item_keys_from_candidate

PRIVATE_METADATA_KEYS = {
    "lark_base",
    "lark_base_action",
    "lark_base_error",
    "lark_base_record_id",
    "lark_wiki",
    "lark_wiki_action",
    "lark_wiki_document_token",
    "lark_wiki_error",
    "lark_wiki_navigation_action",
    "lark_wiki_node_token",
    "lark_wiki_url",
}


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


def _atomic_write(path: Path, content: str) -> None:
    """Replace a file atomically after its complete contents reach disk."""

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, path)
    except BaseException:
        temporary_path.unlink(missing_ok=True)
        raise


def _artifact_name(run: NewsRun) -> str:
    safe_run_id = "".join(
        character
        if character.isascii() and (character.isalnum() or character in "-_")
        else "_"
        for character in run.id
    )[:80]
    timestamp = run.generated_at.astimezone(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    return f"{timestamp}-{safe_run_id or 'run'}-{uuid4().hex[:8]}"


def write_run_files(run: NewsRun, output_dir: Path) -> NewsRun:
    output_dir.mkdir(parents=True, exist_ok=True)
    data_dir = output_dir / "data"
    date = report_date(run)
    markdown_path = output_dir / f"{date}.md"
    json_path = data_dir / f"{date}.json"
    run.paths = ReportPaths(markdown=str(markdown_path), json_path=str(json_path))

    # Every write gets an immutable artifact. The per-date pointer is committed
    # last, so readers keep seeing the prior complete version if a write fails.
    artifact_dir = output_dir / "artifacts" / date
    artifact_stem = _artifact_name(run)
    artifact_markdown = artifact_dir / f"{artifact_stem}.md"
    artifact_json = artifact_dir / f"{artifact_stem}.json"
    current_pointer = output_dir / "current" / f"{date}.json"
    serialized_run = _json_dumps(run.model_dump(mode="json"))
    pointer = {
        "report_date": date,
        "run_id": run.id,
        "generated_at": run.generated_at.isoformat(),
        "markdown": artifact_markdown.relative_to(output_dir).as_posix(),
        "json": artifact_json.relative_to(output_dir).as_posix(),
    }

    _atomic_write(artifact_markdown, run.markdown)
    _atomic_write(artifact_json, serialized_run)
    # Keep the original paths for the website/export tooling during migration.
    _atomic_write(markdown_path, run.markdown)
    _atomic_write(json_path, serialized_run)
    _atomic_write(current_pointer, _json_dumps(pointer))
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
                run.paths.json_path if run.paths else None,
            ),
        )
        await db.commit()


def resolve_run_json_path(output_dir: Path, date: str) -> Path:
    """Resolve one day's report JSON, following the ``current/`` pointer.

    ``current/<date>.json`` points at the immutable artifact for that day;
    ``data/<date>.json`` is the fallback for reports written before pointers
    existed. The pointer target is confined to ``output_dir``.
    """

    current_pointer = output_dir / "current" / f"{date}.json"
    if not current_pointer.exists():
        return output_dir / "data" / f"{date}.json"
    pointer = orjson.loads(current_pointer.read_bytes())
    relative_path = pointer.get("json") if isinstance(pointer, dict) else None
    if not isinstance(relative_path, str):
        raise ValueError(f"invalid report pointer: {current_pointer}")
    candidate = (output_dir / relative_path).resolve()
    if not candidate.is_relative_to(output_dir.resolve()):
        raise ValueError(f"report pointer escapes output directory: {current_pointer}")
    return candidate


def load_run_json(output_dir: Path, date: str) -> NewsRun:
    path = resolve_run_json_path(output_dir, date)
    payload = orjson.loads(path.read_bytes())
    return NewsRun.model_validate(payload)

