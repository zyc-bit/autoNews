from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest

from autonews import workflow
from autonews.exceptions import (
    LarkBaseError,
    LarkWikiError,
    PublicationGateError,
    SupabaseError,
)
from autonews.fetchers import FetchResult, SourceStat
from autonews.models import SourceRecord
from autonews.settings import load_project_settings
from autonews.sources import load_sources
from autonews.storage import load_run_json
from autonews.topics import load_topics
from autonews.workflow import rerender_report_for_date, run_news_workflow


@pytest.mark.asyncio
async def test_dry_run_workflow_writes_report_without_key(project_root):
    settings = load_project_settings(project_root, require_openai_key=False)
    topics = load_topics(settings.topics_path)
    sources = load_sources(settings.sources_path)

    run = await run_news_workflow(
        settings=settings,
        topics=topics,
        sources=sources,
        since="24h",
        limit=5,
        dry_run=True,
        use_ai=False,
    )

    assert run.paths is not None
    assert run.items
    assert any("earth_system_model" in item.topic_ids for item in run.items)
    assert any("ai_hpc_convergence" in item.topic_ids for item in run.items)
    assert "dry-run 样例" in run.markdown
    assert settings.database_path.exists()
    assert load_run_json(settings.output_dir, run.generated_at.date().isoformat()).id == run.id


def test_rerender_report_for_date(project_root):
    settings = load_project_settings(project_root, require_openai_key=False)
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
            use_ai=False,
        )
    )
    rerendered = rerender_report_for_date(
        settings=settings,
        topics=topics,
        date=run.generated_at.date().isoformat(),
    )

    assert rerendered.paths is not None
    assert rerendered.paths.markdown == run.paths.markdown


@pytest.mark.asyncio
async def test_catastrophic_fetch_failure_does_not_publish(project_root, monkeypatch):
    settings = load_project_settings(project_root, require_openai_key=False)
    topics = load_topics(settings.topics_path)
    sources = load_sources(settings.sources_path)

    async def failed_fetch(*_args, **_kwargs):
        return FetchResult(
            stats=[
                SourceStat(
                    name="all-sources",
                    source_type="rss",
                    status="error",
                    error="network unavailable",
                )
            ]
        )

    monkeypatch.setattr(workflow, "fetch_all_sources", failed_fetch)

    with pytest.raises(PublicationGateError, match="发布质量门槛未通过"):
        await run_news_workflow(
            settings=settings,
            topics=topics,
            sources=sources,
            since="24h",
            limit=5,
            dry_run=False,
            use_ai=False,
        )

    assert not settings.output_dir.exists()


@pytest.mark.asyncio
async def test_supabase_failure_is_persisted_and_fails_the_run(project_root, monkeypatch):
    (project_root / ".env").write_text(
        "SUPABASE_URL=https://demo.supabase.co\n"
        "SUPABASE_SERVICE_ROLE_KEY=service-key\n",
        encoding="utf-8",
    )
    settings = load_project_settings(project_root, require_openai_key=False)
    topics = load_topics(settings.topics_path)
    sources = load_sources(settings.sources_path)
    record = SourceRecord(
        id="record-1",
        title="AI for science improves protein design",
        summary="A scientific discovery system for protein design.",
        url="https://example.org/paper",
        source="Example",
        published_at=datetime.now(UTC),
    )

    async def successful_fetch(*_args, **_kwargs):
        return FetchResult(
            records=[record],
            stats=[SourceStat(name="example", source_type="rss", status="ok", count=1)],
        )

    async def failed_sync(*_args, **_kwargs):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(workflow, "fetch_all_sources", successful_fetch)
    monkeypatch.setattr(workflow, "save_run_supabase", failed_sync)

    with pytest.raises(SupabaseError, match="after local save"):
        await run_news_workflow(
            settings=settings,
            topics=topics,
            sources=sources,
            since="24h",
            limit=5,
            dry_run=False,
            use_ai=False,
        )

    date = datetime.now(UTC).date().isoformat()
    saved = load_run_json(settings.output_dir, date)
    assert saved.metadata["supabase"] == "failed"
    assert saved.metadata["supabase_error"] == "offline"


@pytest.mark.asyncio
async def test_lark_sync_success_is_persisted(project_root, monkeypatch):
    (project_root / ".env").write_text(
        "AUTO_NEWS_LARK_BASE_TOKEN=base-token\n"
        "AUTO_NEWS_LARK_TABLE_ID=tbl_daily\n"
        "AUTO_NEWS_LARK_WIKI_PARENT_URL="
        "https://tenant.feishu.cn/wiki/wik_parent\n",
        encoding="utf-8",
    )
    settings = load_project_settings(project_root, require_openai_key=False)
    topics = load_topics(settings.topics_path)
    sources = load_sources(settings.sources_path)
    record = SourceRecord(
        id="record-1",
        title="AI for science improves protein design",
        summary="A scientific discovery system for protein design.",
        url="https://example.org/paper",
        source="Example",
        published_at=datetime.now(UTC),
    )

    async def successful_fetch(*_args, **_kwargs):
        return FetchResult(
            records=[record],
            stats=[SourceStat(name="example", source_type="rss", status="ok", count=1)],
        )

    call_order: list[str] = []

    def successful_wiki_sync(*_args, **_kwargs):
        call_order.append("wiki")
        return SimpleNamespace(
            action="created",
            navigation_action="created",
            node_token="wik-daily",
            document_token="doc-daily",
            url="https://tenant.feishu.cn/wiki/wik-daily",
        )

    def successful_lark_sync(*_args, **kwargs):
        call_order.append("base")
        assert kwargs["document_url"] == "https://tenant.feishu.cn/wiki/wik-daily"
        return SimpleNamespace(action="created", record_id="rec-daily")

    monkeypatch.setattr(workflow, "fetch_all_sources", successful_fetch)
    monkeypatch.setattr(workflow, "save_run_lark_wiki", successful_wiki_sync)
    monkeypatch.setattr(workflow, "save_run_lark", successful_lark_sync)

    run = await run_news_workflow(
        settings=settings,
        topics=topics,
        sources=sources,
        since="24h",
        limit=5,
        dry_run=False,
        use_ai=False,
    )

    assert run.metadata["lark_base"] == "synced"
    assert run.metadata["lark_base_action"] == "created"
    assert run.metadata["lark_base_record_id"] == "rec-daily"
    assert call_order == ["wiki", "base"]
    saved = load_run_json(settings.output_dir, run.generated_at.date().isoformat())
    assert saved.metadata["lark_base_record_id"] == "rec-daily"


@pytest.mark.asyncio
async def test_lark_wiki_publication_success_is_persisted(project_root, monkeypatch):
    (project_root / ".env").write_text(
        "AUTO_NEWS_LARK_WIKI_PARENT_URL="
        "https://tenant.feishu.cn/wiki/wik_parent\n",
        encoding="utf-8",
    )
    settings = load_project_settings(project_root, require_openai_key=False)
    topics = load_topics(settings.topics_path)
    sources = load_sources(settings.sources_path)
    record = SourceRecord(
        id="record-1",
        title="AI for science improves protein design",
        summary="A scientific discovery system for protein design.",
        url="https://example.org/paper",
        source="Example",
        published_at=datetime.now(UTC),
    )

    async def successful_fetch(*_args, **_kwargs):
        return FetchResult(
            records=[record],
            stats=[SourceStat(name="example", source_type="rss", status="ok", count=1)],
        )

    def successful_wiki_sync(*_args, **_kwargs):
        return SimpleNamespace(
            action="created",
            navigation_action="created",
            node_token="wik-daily",
            document_token="doc-daily",
            url="https://tenant.feishu.cn/wiki/wik-daily",
        )

    monkeypatch.setattr(workflow, "fetch_all_sources", successful_fetch)
    monkeypatch.setattr(workflow, "save_run_lark_wiki", successful_wiki_sync)

    run = await run_news_workflow(
        settings=settings,
        topics=topics,
        sources=sources,
        since="24h",
        limit=5,
        dry_run=False,
        use_ai=False,
    )

    assert run.metadata["lark_wiki"] == "synced"
    assert run.metadata["lark_wiki_action"] == "created"
    assert run.metadata["lark_wiki_navigation_action"] == "created"
    assert run.metadata["lark_wiki_node_token"] == "wik-daily"
    assert run.metadata["lark_wiki_document_token"] == "doc-daily"
    saved = load_run_json(settings.output_dir, run.generated_at.date().isoformat())
    assert saved.metadata["lark_wiki_url"].endswith("/wiki/wik-daily")


@pytest.mark.asyncio
async def test_lark_wiki_failure_skips_base_but_not_supabase(project_root, monkeypatch):
    (project_root / ".env").write_text(
        "AUTO_NEWS_LARK_WIKI_PARENT_URL="
        "https://tenant.feishu.cn/wiki/wik_parent\n"
        "AUTO_NEWS_LARK_BASE_TOKEN=base-token\n"
        "AUTO_NEWS_LARK_TABLE_ID=tbl_daily\n"
        "SUPABASE_URL=https://demo.supabase.co\n"
        "SUPABASE_SERVICE_ROLE_KEY=service-key\n",
        encoding="utf-8",
    )
    settings = load_project_settings(project_root, require_openai_key=False)
    topics = load_topics(settings.topics_path)
    sources = load_sources(settings.sources_path)
    record = SourceRecord(
        id="record-1",
        title="AI for science improves protein design",
        summary="A scientific discovery system for protein design.",
        url="https://example.org/paper",
        source="Example",
        published_at=datetime.now(UTC),
    )
    base_called = False
    supabase_called = False

    async def successful_fetch(*_args, **_kwargs):
        return FetchResult(
            records=[record],
            stats=[SourceStat(name="example", source_type="rss", status="ok", count=1)],
        )

    def failed_wiki_sync(*_args, **_kwargs):
        raise LarkWikiError("offline")

    def successful_base_sync(*_args, **_kwargs):
        nonlocal base_called
        base_called = True
        return SimpleNamespace(action="updated", record_id="rec-daily")

    async def successful_supabase_sync(*_args, **_kwargs):
        nonlocal supabase_called
        supabase_called = True

    monkeypatch.setattr(workflow, "fetch_all_sources", successful_fetch)
    monkeypatch.setattr(workflow, "save_run_lark_wiki", failed_wiki_sync)
    monkeypatch.setattr(workflow, "save_run_lark", successful_base_sync)
    monkeypatch.setattr(workflow, "save_run_supabase", successful_supabase_sync)

    with pytest.raises(LarkWikiError, match="after local save"):
        await run_news_workflow(
            settings=settings,
            topics=topics,
            sources=sources,
            since="24h",
            limit=5,
            dry_run=False,
            use_ai=False,
        )

    assert base_called is False
    assert supabase_called is True
    date = datetime.now(UTC).date().isoformat()
    saved = load_run_json(settings.output_dir, date)
    assert saved.metadata["lark_wiki"] == "failed"
    assert saved.metadata["lark_wiki_error"] == "offline"
    assert saved.metadata["lark_base"] == "skipped"
    assert saved.metadata["supabase"] == "synced"


@pytest.mark.asyncio
async def test_lark_failure_is_persisted_and_does_not_block_supabase(
    project_root, monkeypatch
):
    (project_root / ".env").write_text(
        "AUTO_NEWS_LARK_BASE_TOKEN=base-token\n"
        "AUTO_NEWS_LARK_TABLE_ID=tbl_daily\n"
        "AUTO_NEWS_LARK_WIKI_PARENT_URL="
        "https://tenant.feishu.cn/wiki/wik_parent\n"
        "SUPABASE_URL=https://demo.supabase.co\n"
        "SUPABASE_SERVICE_ROLE_KEY=service-key\n",
        encoding="utf-8",
    )
    settings = load_project_settings(project_root, require_openai_key=False)
    topics = load_topics(settings.topics_path)
    sources = load_sources(settings.sources_path)
    record = SourceRecord(
        id="record-1",
        title="AI for science improves protein design",
        summary="A scientific discovery system for protein design.",
        url="https://example.org/paper",
        source="Example",
        published_at=datetime.now(UTC),
    )
    supabase_called = False

    async def successful_fetch(*_args, **_kwargs):
        return FetchResult(
            records=[record],
            stats=[SourceStat(name="example", source_type="rss", status="ok", count=1)],
        )

    def failed_lark_sync(*_args, **_kwargs):
        raise LarkBaseError("offline")

    def successful_wiki_sync(*_args, **_kwargs):
        return SimpleNamespace(
            action="updated",
            navigation_action="existing",
            node_token="wik-daily",
            document_token="doc-daily",
            url="https://tenant.feishu.cn/wiki/wik-daily",
        )

    async def successful_supabase_sync(*_args, **_kwargs):
        nonlocal supabase_called
        supabase_called = True

    monkeypatch.setattr(workflow, "fetch_all_sources", successful_fetch)
    monkeypatch.setattr(workflow, "save_run_lark_wiki", successful_wiki_sync)
    monkeypatch.setattr(workflow, "save_run_lark", failed_lark_sync)
    monkeypatch.setattr(workflow, "save_run_supabase", successful_supabase_sync)

    with pytest.raises(LarkBaseError, match="after local save"):
        await run_news_workflow(
            settings=settings,
            topics=topics,
            sources=sources,
            since="24h",
            limit=5,
            dry_run=False,
            use_ai=False,
        )

    assert supabase_called is True
    date = datetime.now(UTC).date().isoformat()
    saved = load_run_json(settings.output_dir, date)
    assert saved.metadata["lark_base"] == "failed"
    assert saved.metadata["lark_base_error"] == "offline"
    assert saved.metadata["supabase"] == "synced"


@pytest.mark.asyncio
async def test_no_ai_workflow_applies_arxiv_soft_cap(project_root, monkeypatch):
    settings = load_project_settings(project_root, require_openai_key=False)
    topics = load_topics(settings.topics_path)
    sources = load_sources(settings.sources_path)
    titles = ["Alpha", "Beta", "Gamma", "Delta", "Epsilon", "Zeta", "Eta"]
    records = [
        SourceRecord(
            id=f"record-{index}",
            title=titles[index],
            summary="AI for science improves protein design.",
            url=(
                f"https://arxiv.org/abs/2607.{index}"
                if index < 4
                else f"https://news.example/{index}"
            ),
            source="arXiv" if index < 4 else "News",
            source_type="arxiv" if index < 4 else "rss",
            arxiv_id=f"2607.{index}" if index < 4 else None,
        )
        for index in range(7)
    ]

    async def successful_fetch(*_args, **_kwargs):
        return FetchResult(
            records=records,
            stats=[SourceStat(name="mixed", source_type="rss", status="ok", count=7)],
        )

    monkeypatch.setattr(workflow, "fetch_all_sources", successful_fetch)

    run = await run_news_workflow(
        settings=settings,
        topics=topics,
        sources=sources,
        since="24h",
        limit=5,
        dry_run=False,
        use_ai=False,
    )

    assert len(run.items) == 5
    assert sum(item.source_type == "arxiv" for item in run.items) == 2
    assert run.metadata["arxiv_items_selected"] == 2
    assert run.metadata["arxiv_items_backfilled"] == 0
    assert run.metadata["max_arxiv_ratio_target"] == 0.4
