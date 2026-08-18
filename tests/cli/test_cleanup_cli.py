from __future__ import annotations

import asyncio
import sqlite3
from datetime import UTC, datetime, timedelta

from typer.testing import CliRunner

from autonews.db import localdb
from autonews.pipeline import storage
from autonews.cli import app
from autonews.core.models import CandidateItem, NewsRun


def test_cleanup_rejects_shared_sqlite_path_before_creating_or_migrating_it(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / ".env").write_text(
        "AUTO_NEWS_DATABASE_PATH=shared.sqlite3\n"
        "AUTO_NEWS_LOCAL_WEB_DB=shared.sqlite3\n",
        encoding="utf-8",
    )

    result = CliRunner().invoke(
        app,
        ["cleanup", "--project-root", str(tmp_path)],
    )

    assert result.exit_code == 1
    assert "must use different" in result.output
    assert "SQLite files" in result.output
    assert not (tmp_path / "shared.sqlite3").exists()


def test_cleanup_rejects_external_report_root_before_touching_databases(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / ".git").mkdir()
    outside = tmp_path / "outside-reports"
    outside.mkdir()
    old_report = outside / "2026-01-01.md"
    old_report.write_text("keep", encoding="utf-8")
    (project / ".env").write_text(
        f"AUTO_NEWS_OUTPUT_DIR={outside}\n",
        encoding="utf-8",
    )

    result = CliRunner().invoke(
        app,
        ["cleanup", "--project-root", str(project)],
    )

    assert result.exit_code == 1
    assert "child of the project root" in result.output
    assert old_report.exists()
    assert not (project / ".runtime").exists()


def test_cleanup_command_purges_old_unengaged_content_across_local_stores(tmp_path):
    (tmp_path / ".git").mkdir()
    old_day = datetime.now(UTC).date() - timedelta(days=31)
    generated_at = datetime.combine(old_day, datetime.min.time(), tzinfo=UTC)
    item = CandidateItem(
        id="old-unengaged",
        title="Old unengaged item",
        url="https://example.org/old-unengaged",
        source="example",
        published_at=generated_at,
    )
    run = NewsRun(
        id="old-run",
        generated_at=generated_at,
        since="24h",
        limit=1,
        items=[item],
        markdown="# Old report",
    )
    web_db = tmp_path / ".runtime" / "autonews_web.sqlite3"
    pipeline_db = tmp_path / ".runtime" / "autonews.sqlite3"
    asyncio.run(localdb.save_run_localdb(web_db, old_day.isoformat(), run))
    asyncio.run(storage.save_items(pipeline_db, [item]))
    asyncio.run(storage.save_run(pipeline_db, run))
    with sqlite3.connect(pipeline_db) as connection:
        connection.execute(
            "UPDATE items SET last_seen = ? WHERE id = ?",
            (generated_at.isoformat(), item.id),
        )
        connection.commit()
    storage.write_run_files(run, tmp_path / "reports")

    result = CliRunner().invoke(
        app,
        ["cleanup", "--project-root", str(tmp_path)],
    )

    assert result.exit_code == 0, result.output
    assert "Web items deleted: 1" in result.output
    assert asyncio.run(localdb.get_item(web_db, item.id)) is None
    with sqlite3.connect(pipeline_db) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM items WHERE id = ?", (item.id,)
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM item_keys WHERE item_id = ?", (item.id,)
        ).fetchone()[0] == 0
    assert not (tmp_path / "reports" / f"{old_day.isoformat()}.md").exists()
