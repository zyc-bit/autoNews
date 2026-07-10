"""Command-line interface."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import httpx
import typer
from rich.console import Console
from rich.table import Table

from autonews.exceptions import AutoNewsError, SupabaseError
from autonews.settings import load_project_settings
from autonews.sources import load_sources, validate_sources_config, validate_sources_live
from autonews.storage import load_run_json, save_run_supabase
from autonews.topics import load_topics
from autonews.workflow import rerender_report_for_date, run_news_workflow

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
    if run_result.metadata.get("supabase") == "synced":
        console.print("[green]Supabase: synced.[/green]")
    elif "supabase_error" in run_result.metadata:
        console.print(
            f"[yellow]Supabase sync failed:[/yellow] {run_result.metadata['supabase_error']}"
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


@app.command("sync")
def sync(
    date: str = typer.Option(..., help="Report date YYYY-MM-DD to re-sync from local history."),
    project_root: Path | None = typer.Option(None, help="Project root override."),
) -> None:
    """Re-sync a locally saved run to Supabase (no fetch / no AI / no regeneration)."""

    try:
        settings = load_project_settings(project_root, require_openai_key=False)
        if not settings.supabase_enabled:
            console.print(
                "[red]error:[/red] SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY 未在 .env 配置。"
            )
            raise typer.Exit(1)
        run = load_run_json(settings.output_dir, date)
        asyncio.run(
            save_run_supabase(
                run,
                base_url=settings.supabase_url,
                service_role_key=settings.supabase_service_role_key,
                extended=settings.supabase_extended_schema,
            )
        )
    except (SupabaseError, httpx.HTTPError) as exc:
        console.print(f"[red]Supabase sync failed:[/red] {exc}")
        raise typer.Exit(1) from exc
    except (AutoNewsError, FileNotFoundError) as exc:
        console.print(f"[red]error:[/red] {exc}")
        raise typer.Exit(1) from exc

    console.print(f"[green]Supabase synced from local {date}.[/green]")
    console.print(f"Items: {len(run.items)}")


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
