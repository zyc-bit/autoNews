"""Command-line interface."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from autonews.db import localdb
from autonews.core.exceptions import AutoNewsError
from autonews.core.settings import load_project_settings
from autonews.pipeline.sources import load_sources, validate_sources_config, validate_sources_live
from autonews.pipeline.storage import (
    cleanup_expired_report_files,
    cleanup_expired_storage,
    load_item_last_seen_dates,
    validate_report_cleanup_root,
)
from autonews.pipeline.topics import load_topics
from autonews.pipeline.workflow import rerender_report_for_date, run_news_workflow

app = typer.Typer(help="Build academic-first frontier news briefs.")
sources_app = typer.Typer(help="Validate and inspect source configuration.")
app.add_typer(sources_app, name="sources")
console = Console()


@app.command("run")
def run(
    since: str = typer.Option("24h", help="Lookback window, e.g. 24h, 7d, 2w."),
    limit: int = typer.Option(30, min=1, max=100, help="Maximum selected items."),
    dry_run: bool = typer.Option(False, help="Use sample records and skip HTTP/synthesis."),
    no_ai: bool = typer.Option(
        False,
        "--no-ai",
        help="Fetch and score, but skip synthesis.",
    ),
    project_root: Path | None = typer.Option(None, help="Project root override."),
) -> None:
    """Fetch, score, verify, and render a frontier brief."""

    try:
        settings = load_project_settings(
            project_root,
            require_openai_key=not (dry_run or no_ai),
        )
        topics = load_topics(settings.topics_path)
        sources = load_sources(settings.sources_path)

        start = time.monotonic()

        def progress(message: str) -> None:
            console.print(f"[dim]{time.monotonic() - start:5.1f}s[/dim] {message}")

        run_result = asyncio.run(
            run_news_workflow(
                settings=settings,
                topics=topics,
                sources=sources,
                since=since,
                limit=limit,
                dry_run=dry_run,
                use_ai=not no_ai,
                on_progress=progress,
            )
        )
    except AutoNewsError as exc:
        console.print(f"[red]error:[/red] {exc}")
        raise typer.Exit(1) from exc
    except ValueError as exc:
        console.print(f"[red]error:[/red] {exc}")
        raise typer.Exit(1) from exc

    console.print("[green]Report generated.[/green]")
    if run_result.paths:
        console.print(f"Markdown: {run_result.paths.markdown}")
        console.print(f"JSON: {run_result.paths.json_path}")
    console.print(f"Items: {len(run_result.items)}")


@app.command("cleanup")
def cleanup(
    retention_days: int = typer.Option(
        localdb.DEFAULT_CONTENT_RETENTION_DAYS,
        "--retention-days",
        min=1,
        help="Delete unliked and unfavorited content last seen more than this many days ago.",
    ),
    project_root: Path | None = typer.Option(None, help="Project root override."),
) -> None:
    """Remove stale, unengaged content and all of its dependent rows."""

    try:
        settings = load_project_settings(project_root, require_openai_key=False)
        storage_is_web_db = (
            settings.database_path.resolve() == settings.local_web_db_path.resolve()
            or (
                settings.database_path.exists()
                and settings.local_web_db_path.exists()
                and settings.database_path.samefile(settings.local_web_db_path)
            )
        )
        if storage_is_web_db:
            raise ValueError(
                "AUTO_NEWS_DATABASE_PATH and AUTO_NEWS_LOCAL_WEB_DB must use "
                "different SQLite files"
            )
        # Validate destructive file targets before changing either database.
        validate_report_cleanup_root(
            settings.output_dir,
            project_root=settings.project_root,
        )
        pipeline_last_seen = asyncio.run(
            load_item_last_seen_dates(settings.database_path)
        )
        asyncio.run(
            localdb.merge_item_last_seen_dates(
                settings.local_web_db_path,
                pipeline_last_seen,
            )
        )
        result = asyncio.run(
            localdb.cleanup_stale_content(
                settings.local_web_db_path,
                retention_days=retention_days,
            )
        )
        protected_item_ids = asyncio.run(
            localdb.list_retention_protected_item_ids(settings.local_web_db_path)
        )
        retained_item_ids = asyncio.run(
            localdb.list_content_item_ids(settings.local_web_db_path)
        )
        storage_result = asyncio.run(
            cleanup_expired_storage(
                settings.database_path,
                cutoff_date=result.cutoff_date,
                protected_item_ids=protected_item_ids,
                retained_item_ids=retained_item_ids,
                forced_item_ids=result.deleted_item_ids,
            )
        )
        report_result = cleanup_expired_report_files(
            settings.output_dir,
            cutoff_date=result.cutoff_date,
            project_root=settings.project_root,
        )
    except (AutoNewsError, OSError, ValueError) as exc:
        console.print(f"[red]error:[/red] {exc}")
        raise typer.Exit(1) from exc

    console.print("[green]Content cleanup complete.[/green]")
    console.print(f"Exclusive cutoff: {result.cutoff_date.isoformat()}")
    console.print(
        "Web items deleted: "
        f"{result.items_deleted}; related rows: {result.related_rows_deleted}; "
        f"run payloads scrubbed: {result.runs_scrubbed}; "
        f"empty runs deleted: {result.runs_deleted}"
    )
    console.print(
        "Pipeline items deleted: "
        f"{storage_result.items_deleted}; identity keys: "
        f"{storage_result.item_keys_deleted}; runs: {storage_result.runs_deleted}"
    )
    console.print(
        "Report snapshots deleted: "
        f"{len(report_result.deleted_report_dates)}; files: {report_result.files_deleted}"
    )


@app.command("report")
def report(
    date: str = typer.Option(..., help="Report date in YYYY-MM-DD format."),
    project_root: Path | None = typer.Option(None, help="Project root override."),
) -> None:
    """Rerender a report from local JSON history."""

    try:
        settings = load_project_settings(project_root, require_openai_key=False)
        topics = load_topics(settings.topics_path)
        run_result = rerender_report_for_date(settings=settings, topics=topics, date=date)
    except (AutoNewsError, FileNotFoundError) as exc:
        console.print(f"[red]error:[/red] {exc}")
        raise typer.Exit(1) from exc

    console.print("[green]Report rerendered.[/green]")
    if run_result.paths:
        console.print(f"Markdown: {run_result.paths.markdown}")


@sources_app.command("validate")
def validate_sources(
    live: bool = typer.Option(False, help="Perform live HTTP checks."),
    project_root: Path | None = typer.Option(None, help="Project root override."),
) -> None:
    """Validate RSS/API source configuration."""

    try:
        settings = load_project_settings(project_root, require_openai_key=False)
        config = load_sources(settings.sources_path)
        validation = (
            asyncio.run(validate_sources_live(config, proxy=settings.http_proxy))
            if live
            else validate_sources_config(config)
        )
    except AutoNewsError as exc:
        console.print(f"[red]error:[/red] {exc}")
        raise typer.Exit(1) from exc

    table = Table(title="Source validation")
    table.add_column("checked")
    table.add_column("status")
    table.add_row(str(validation.checked), "ok" if validation.ok else "failed")
    console.print(table)
    if validation.issues:
        issue_table = Table(title="Issues")
        issue_table.add_column("source")
        issue_table.add_column("severity")
        issue_table.add_column("message")
        for issue in validation.issues:
            issue_table.add_row(issue.source, issue.severity, issue.message)
        console.print(issue_table)
        raise typer.Exit(1)


if __name__ == "__main__":
    app()
