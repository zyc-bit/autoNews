"""SQLite and report-file persistence."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import aiosqlite
import httpx
import orjson

from autonews.exceptions import SupabaseError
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


def _supabase_run_row(run: NewsRun, *, extended: bool = False) -> dict[str, object]:
    row = {
        "report_date": report_date(run),
        "run_id": run.id,
        "generated_at": run.generated_at.isoformat(),
        "since": run.since,
        "item_limit": run.limit,
        "dry_run": run.dry_run,
        "topics": run.topics,
        "summary_markdown": run.markdown,
        "metadata": run.metadata,
    }
    if extended:
        # 仅在已应用 schema.sql 新增列时写入专用列（否则 brief 走 metadata jsonb）。
        row["brief_zh"] = run.brief_zh
    return row


def _supabase_item_row(
    item: CandidateItem, date: str, rank: int, *, extended: bool = False
) -> dict[str, object]:
    row = {
        "id": item.id,
        "report_date": date,
        "rank": rank,
        "title": item.title,
        "summary": item.summary,
        "url": item.url,
        "source": item.source,
        "source_type": item.source_type,
        "published_at": item.published_at.isoformat(),
        "authors": item.authors,
        "doi": item.doi,
        "arxiv_id": item.arxiv_id,
        "topic_ids": item.topic_ids,
        "evidence_urls": item.evidence_urls,
        "reasons": item.reasons,
        "risk_flags": item.risk_flags,
        "title_zh": item.title_zh,
        "summary_zh": item.summary_zh,
        "category": item.category,
        "body_zh": item.body_zh,
        "score": item.score.model_dump(),
        "total_score": item.score.total,
    }
    if extended:
        row["key_points"] = item.key_points
        row["analysis_confidence"] = item.analysis_confidence
    return row


async def _post_rows(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    rows: list[dict[str, object]],
) -> None:
    response = await client.post(url, headers=headers, json=rows)
    if response.is_error:
        raise SupabaseError(
            f"upsert failed ({response.status_code}) at {url}: {response.text[:500]}"
        )


async def save_run_supabase(
    run: NewsRun,
    *,
    base_url: str,
    service_role_key: str,
    client: httpx.AsyncClient | None = None,
    timeout: float = 30.0,
    extended: bool = False,
) -> None:
    """Mirror a run into Supabase via PostgREST upsert (runs first, then items).

    Uses the service_role key, which bypasses RLS — call this server-side only,
    never from the browser. Best-effort: the caller is expected to catch errors
    so a Supabase outage never fails the local run.

    `extended=True` also writes the columns added by the latest schema.sql
    (runs.brief_zh, items.key_points/analysis_confidence); keep it False until
    that migration has been applied, or the upsert will 400 on unknown columns.
    """

    rest_url = base_url.rstrip("/") + "/rest/v1"
    headers = {
        "apikey": service_role_key,
        "Authorization": f"Bearer {service_role_key}",
        "Content-Type": "application/json",
        # merge-duplicates = upsert on primary key; return=minimal skips the body.
        "Prefer": "resolution=merge-duplicates,return=minimal",
    }
    date = report_date(run)
    run_row = _supabase_run_row(run, extended=extended)
    item_rows = [
        _supabase_item_row(item, date, rank, extended=extended)
        for rank, item in enumerate(run.items)
    ]

    owns_client = client is None
    client = client or httpx.AsyncClient(timeout=timeout, trust_env=False)
    try:
        # runs must be upserted before items (items.report_date references runs).
        await _post_rows(client, f"{rest_url}/runs", headers, [run_row])
        if item_rows:
            await _post_rows(client, f"{rest_url}/items", headers, item_rows)
    finally:
        if owns_client:
            await client.aclose()
