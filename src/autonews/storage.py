"""SQLite and report-file persistence."""

from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import uuid4

import aiosqlite
import orjson

from autonews.exceptions import LocalDbError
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


@dataclass(frozen=True)
class StorageCleanupResult:
    cutoff_date: date
    deleted_item_ids: tuple[str, ...] = ()
    items_deleted: int = 0
    item_keys_deleted: int = 0
    runs_deleted: int = 0


@dataclass(frozen=True)
class ReportCleanupResult:
    cutoff_date: date
    deleted_report_dates: tuple[str, ...] = ()
    files_deleted: int = 0


def _storage_cutoff_date(value: date | datetime) -> date:
    if isinstance(value, datetime):
        aware = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return aware.astimezone(UTC).date()
    return value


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


async def load_item_last_seen_dates(db_path: Path) -> dict[str, str]:
    """Return valid UTC-calendar dates from the pipeline retention clock."""

    if not db_path.exists():
        return {}
    try:
        async with aiosqlite.connect(db_path, timeout=5.0) as db:
            cursor = await db.execute("SELECT id, last_seen FROM items")
            rows = await cursor.fetchall()
    except sqlite3.Error as exc:
        raise LocalDbError(f"pipeline retention clock read failed: {exc}") from exc
    result: dict[str, str] = {}
    for item_id, last_seen in rows:
        seen_date = str(last_seen or "")[:10]
        try:
            parsed = date.fromisoformat(seen_date)
        except ValueError:
            continue
        if parsed.isoformat() == seen_date:
            result[str(item_id)] = seen_date
    return result


async def cleanup_expired_storage(
    db_path: Path,
    *,
    cutoff_date: date | datetime,
    protected_item_ids: set[str] | None = None,
    retained_item_ids: set[str] | None = None,
    forced_item_ids: tuple[str, ...] | list[str] = (),
) -> StorageCleanupResult:
    """Purge expired content payloads from the pipeline/deduplication DB.

    ``forced_item_ids`` are rows already deleted by the business-database
    cleanup. The independent ``last_seen`` predicate also catches pipeline
    rows that never made it into the web database. Liked/favorited orphan ids
    and every item still retained by the web store are excluded, so an
    interaction change between the two SQLite transactions cannot purge the
    pipeline copy of otherwise live content. Identity keys are removed with
    their payloads so no title, DOI, or URL remains in this content store.
    """

    cutoff_date = _storage_cutoff_date(cutoff_date)
    protected = sorted((protected_item_ids or set()) | (retained_item_ids or set()))
    try:
        await init_db(db_path)
        async with aiosqlite.connect(db_path, timeout=5.0) as db:
            db.row_factory = aiosqlite.Row
            await db.execute("PRAGMA busy_timeout=5000")
            await db.execute("PRAGMA secure_delete=ON")
            await db.execute("BEGIN IMMEDIATE")
            try:
                await db.execute(
                    """
                    CREATE TEMP TABLE retention_protected_items (
                        item_id TEXT PRIMARY KEY
                    ) WITHOUT ROWID
                    """
                )
                if protected:
                    await db.executemany(
                        """
                        INSERT INTO retention_protected_items (item_id)
                        VALUES (?)
                        """,
                        ((item_id,) for item_id in protected),
                    )
                await db.execute(
                    """
                    CREATE TEMP TABLE retention_storage_candidates (
                        item_id TEXT PRIMARY KEY
                    ) WITHOUT ROWID
                    """
                )
                await db.execute(
                    """
                    INSERT INTO retention_storage_candidates (item_id)
                    SELECT i.id
                    FROM items i
                    WHERE substr(i.last_seen, 1, 10) < ?
                      AND NOT EXISTS (
                          SELECT 1 FROM retention_protected_items protected
                          WHERE protected.item_id = i.id
                      )
                    """,
                    (cutoff_date.isoformat(),),
                )
                if forced_item_ids:
                    await db.executemany(
                        """
                        INSERT OR IGNORE INTO retention_storage_candidates (item_id)
                        SELECT ?
                        WHERE NOT EXISTS (
                            SELECT 1 FROM retention_protected_items protected
                            WHERE protected.item_id = ?
                        )
                        """,
                        ((item_id, item_id) for item_id in forced_item_ids),
                    )
                cursor = await db.execute(
                    """
                    SELECT item_id FROM retention_storage_candidates
                    ORDER BY item_id
                    """
                )
                deleted_item_ids = tuple(
                    str(row["item_id"]) for row in await cursor.fetchall()
                )

                cursor = await db.execute(
                    """
                    DELETE FROM item_keys
                    WHERE item_id IN (
                        SELECT item_id FROM retention_storage_candidates
                    )
                    """
                )
                item_keys_deleted = max(0, cursor.rowcount)
                cursor = await db.execute(
                    """
                    DELETE FROM items
                    WHERE id IN (
                        SELECT item_id FROM retention_storage_candidates
                    )
                    """
                )
                items_deleted = max(0, cursor.rowcount)
                cursor = await db.execute(
                    "DELETE FROM runs WHERE report_date < ?",
                    (cutoff_date.isoformat(),),
                )
                runs_deleted = max(0, cursor.rowcount)
                await db.commit()
            except BaseException:
                await db.rollback()
                raise
    except (sqlite3.Error, OSError) as exc:
        raise LocalDbError(f"pipeline storage cleanup failed: {exc}") from exc

    return StorageCleanupResult(
        cutoff_date=cutoff_date,
        deleted_item_ids=deleted_item_ids,
        items_deleted=items_deleted,
        item_keys_deleted=item_keys_deleted,
        runs_deleted=runs_deleted,
    )


def _dated_report_snapshot_paths(output_dir: Path, report_date_str: str) -> list[Path]:
    """Return only exact, project-owned paths for one validated report date."""

    parsed = date.fromisoformat(report_date_str)
    if parsed.isoformat() != report_date_str:
        raise ValueError(f"invalid report snapshot date: {report_date_str}")
    return [
        output_dir / "current" / f"{report_date_str}.json",
        output_dir / f"{report_date_str}.md",
        output_dir / "data" / f"{report_date_str}.json",
        output_dir / "artifacts" / report_date_str,
    ]


def _discover_report_snapshot_dates(output_dir: Path) -> set[str]:
    candidates: set[str] = set()
    patterns = (
        (output_dir / "data", "*.json"),
        (output_dir / "current", "*.json"),
    )
    for directory, pattern in patterns:
        if directory.is_symlink():
            raise OSError(f"refusing to clean symlinked report directory: {directory}")
        if not directory.is_dir():
            continue
        for path in directory.glob(pattern):
            candidates.add(path.stem)
    artifact_root = output_dir / "artifacts"
    if artifact_root.is_symlink():
        raise OSError(f"refusing to clean symlinked report directory: {artifact_root}")
    if artifact_root.is_dir():
        candidates.update(path.name for path in artifact_root.iterdir())

    valid: set[str] = set()
    for candidate in candidates:
        try:
            parsed = date.fromisoformat(candidate)
        except ValueError:
            continue
        if parsed.isoformat() == candidate:
            valid.add(candidate)
    return valid


def validate_report_cleanup_root(
    output_dir: Path,
    *,
    project_root: Path | None = None,
) -> Path | None:
    """Resolve a narrowly scoped report root, or return None when absent."""

    if not output_dir.exists():
        return None
    if output_dir.is_symlink():
        raise OSError(f"refusing to clean symlinked report root: {output_dir}")
    root = output_dir.resolve()
    if root == Path(root.anchor) or root == Path.home().resolve():
        raise OSError(f"refusing to clean broad report directory: {root}")
    if project_root is not None:
        allowed_root = project_root.resolve()
        if root == allowed_root or not root.is_relative_to(allowed_root):
            raise OSError(
                "report cleanup directory must be a child of the project root: "
                f"{root}"
            )
    for child_name in ("data", "current", "artifacts"):
        child = root / child_name
        if child.is_symlink():
            raise OSError(f"refusing to clean symlinked report directory: {child}")
    return root


def cleanup_expired_report_files(
    output_dir: Path,
    *,
    cutoff_date: date | datetime,
    project_root: Path | None = None,
) -> ReportCleanupResult:
    """Delete every local representation of report snapshots before cutoff."""

    cutoff_date = _storage_cutoff_date(cutoff_date)
    root = validate_report_cleanup_root(output_dir, project_root=project_root)
    if root is None:
        return ReportCleanupResult(cutoff_date=cutoff_date)
    report_dates = sorted(
        report_date_str
        for report_date_str in _discover_report_snapshot_dates(root)
        if date.fromisoformat(report_date_str) < cutoff_date
    )
    deleted_dates: list[str] = []
    files_deleted = 0
    for report_date_str in report_dates:
        removed_any = False
        for path in _dated_report_snapshot_paths(root, report_date_str):
            if path.is_symlink() or path.is_file():
                path.unlink(missing_ok=True)
                files_deleted += 1
                removed_any = True
            elif path.is_dir():
                files_deleted += sum(
                    1
                    for child in path.rglob("*")
                    if child.is_file() or child.is_symlink()
                )
                shutil.rmtree(path)
                removed_any = True
        if removed_any:
            deleted_dates.append(report_date_str)
    return ReportCleanupResult(
        cutoff_date=cutoff_date,
        deleted_report_dates=tuple(deleted_dates),
        files_deleted=files_deleted,
    )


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
