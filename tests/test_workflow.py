from __future__ import annotations

import pytest

from autonews.settings import load_project_settings
from autonews.sources import load_sources
from autonews.storage import load_run_json
from autonews.topics import load_topics
from autonews.workflow import rerender_report_for_date, run_news_workflow


@pytest.mark.asyncio
async def test_dry_run_workflow_writes_report_without_key(project_root):
    settings = load_project_settings(project_root, require_anthropic_key=False)
    topics = load_topics(settings.topics_path)
    sources = load_sources(settings.sources_path)

    run = await run_news_workflow(
        settings=settings,
        topics=topics,
        sources=sources,
        since="24h",
        limit=5,
        dry_run=True,
        use_claude=False,
    )

    assert run.paths is not None
    assert run.items
    assert "dry-run sample" in run.markdown
    assert settings.database_path.exists()
    assert load_run_json(settings.output_dir, run.generated_at.date().isoformat()).id == run.id


def test_rerender_report_for_date(project_root):
    settings = load_project_settings(project_root, require_anthropic_key=False)
    topics = load_topics(settings.topics_path)
    sources = load_sources(settings.sources_path)

    import asyncio

    run = asyncio.run(
        run_news_workflow(
            settings=settings,
            topics=topics,
            sources=sources,
            since="24h",
            limit=5,
            dry_run=True,
            use_claude=False,
        )
    )
    rerendered = rerender_report_for_date(
        settings=settings,
        topics=topics,
        date=run.generated_at.date().isoformat(),
    )

    assert rerendered.paths is not None
    assert rerendered.paths.markdown == run.paths.markdown
