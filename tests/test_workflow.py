from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from autonews import localdb, workflow
from autonews.exceptions import (
    LarkBaseError,
    LarkWikiError,
    PublicationGateError,
)
from autonews.fetchers import FetchResult, SourceStat
from autonews.models import SourceRecord
from autonews.scoring import score_and_dedupe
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
        assert list(kwargs["topic_names"]) == [
            "ai4s",
            "agi",
            "earth_system_model",
            "ai_hpc_convergence",
        ]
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
    assert run.metadata["topic_names"]["ai4s"] == "AI for Science"
    assert call_order == ["wiki", "base"]
    saved = load_run_json(settings.output_dir, run.generated_at.date().isoformat())
    assert saved.metadata["lark_base_record_id"] == "rec-daily"
    assert saved.metadata["topic_names"] == run.metadata["topic_names"]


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
async def test_lark_wiki_failure_skips_base(project_root, monkeypatch):
    (project_root / ".env").write_text(
        "AUTO_NEWS_LARK_WIKI_PARENT_URL="
        "https://tenant.feishu.cn/wiki/wik_parent\n"
        "AUTO_NEWS_LARK_BASE_TOKEN=base-token\n"
        "AUTO_NEWS_LARK_TABLE_ID=tbl_daily\n",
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

    monkeypatch.setattr(workflow, "fetch_all_sources", successful_fetch)
    monkeypatch.setattr(workflow, "save_run_lark_wiki", failed_wiki_sync)
    monkeypatch.setattr(workflow, "save_run_lark", successful_base_sync)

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
    date = datetime.now(UTC).date().isoformat()
    saved = load_run_json(settings.output_dir, date)
    assert saved.metadata["lark_wiki"] == "failed"
    assert saved.metadata["lark_wiki_error"] == "offline"
    assert saved.metadata["lark_base"] == "skipped"


@pytest.mark.asyncio
async def test_lark_failure_is_persisted(project_root, monkeypatch):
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

    monkeypatch.setattr(workflow, "fetch_all_sources", successful_fetch)
    monkeypatch.setattr(workflow, "save_run_lark_wiki", successful_wiki_sync)
    monkeypatch.setattr(workflow, "save_run_lark", failed_lark_sync)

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

    date = datetime.now(UTC).date().isoformat()
    saved = load_run_json(settings.output_dir, date)
    assert saved.metadata["lark_base"] == "failed"
    assert saved.metadata["lark_base_error"] == "offline"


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


# ---------------------------------------------------------------------------
# 个人订阅源通道（_run_personal_sources）
# ---------------------------------------------------------------------------


def _personal_record(url: str, title: str) -> SourceRecord:
    return SourceRecord(
        id=f"personal-{url}",
        title=title,
        summary="AI for science and protein design discovery.",
        url=url,
        source="Personal",
        source_type="rss",
        published_at=datetime.now(UTC),
    )


_PERSONAL_RECORDS = {
    "https://u1.example/feed": _personal_record(
        "https://u1.example/post-1", "AI for science improves protein design"
    ),
    "https://u2.example/feed": _personal_record(
        "https://u2.example/post-1", "AI-HPC workflows couple foundation models"
    ),
}


async def _upsert_personal_source(
    db_path, user_id: int, url: str, *, expires_at: str | None = None
) -> None:
    await localdb.upsert_user_source(
        db_path,
        user_id,
        request_id=None,
        name=f"Blog {url}",
        url=url,
        source_type="rss",
        language="en",
        weight=None,
        expires_at=expires_at,
    )


def _fetch_ok(urls: list[str]) -> FetchResult:
    records = [_PERSONAL_RECORDS[url] for url in urls]
    return FetchResult(
        records=records,
        stats=[
            SourceStat(name=url, source_type="rss", status="ok", count=len(records))
            for url in urls
        ],
    )


async def _passthrough_analyze(self, items, *, on_progress=None):
    return items


@pytest.mark.asyncio
async def test_personal_sources_writes_user_edition_items(
    project_root, monkeypatch, tmp_path
):
    settings = load_project_settings(project_root, require_openai_key=False)
    topics = load_topics(settings.topics_path)
    db_path = tmp_path / "personal.sqlite3"
    settings.local_web_db_path = db_path
    await _upsert_personal_source(db_path, 1, "https://u1.example/feed")
    await _upsert_personal_source(
        db_path,
        1,
        "https://expired.example/feed",
        expires_at="2000-01-01T00:00:00+00:00",
    )
    await _upsert_personal_source(db_path, 2, "https://u2.example/feed")

    fetched_urls: list[list[str]] = []

    async def fake_fetch(_topics, rss_sources, **_kwargs):
        fetched_urls.append([source.url for source in rss_sources])
        return _fetch_ok([source.url for source in rss_sources])

    analyzed: list[list[str]] = []

    async def fake_analyze(self, items, *, on_progress=None):
        analyzed.append([item.id for item in items])
        for item in items:
            item.title_zh = "中文标题"
            item.summary_zh = "中文摘要"
        return items

    monkeypatch.setattr(workflow, "fetch_all_sources", fake_fetch)
    monkeypatch.setattr(workflow.OpenAINewsOrchestrator, "analyze_items", fake_analyze)

    await workflow._run_personal_sources(
        settings,
        topics,
        seen_keys=set(),
        global_item_ids=set(),
        since_delta=timedelta(hours=24),
        report_date_str="2026-07-24",
    )

    # 过期源未被抓取；两位 active 用户各抓取一次、各分析一次。
    assert sorted(tuple(urls) for urls in fetched_urls) == [
        ("https://u1.example/feed",),
        ("https://u2.example/feed",),
    ]
    assert len(analyzed) == 2

    user1_items = await localdb.list_user_edition_items(db_path, "2026-07-24", 1)
    user2_items = await localdb.list_user_edition_items(db_path, "2026-07-24", 2)
    assert [item["url"] for item in user1_items] == ["https://u1.example/post-1"]
    assert [item["url"] for item in user2_items] == ["https://u2.example/post-1"]
    assert [item["rank"] for item in user1_items] == [0]
    assert user1_items[0]["title_zh"] == "中文标题"
    assert user1_items[0]["summary_zh"] == "中文摘要"


@pytest.mark.asyncio
async def test_personal_sources_skips_items_already_in_global(
    project_root, monkeypatch, tmp_path
):
    settings = load_project_settings(project_root, require_openai_key=False)
    topics = load_topics(settings.topics_path)
    db_path = tmp_path / "personal.sqlite3"
    settings.local_web_db_path = db_path
    await _upsert_personal_source(db_path, 1, "https://u1.example/feed")

    records = [
        _personal_record(
            "https://u1.example/post-1", "AI for science improves protein design"
        ),
        _personal_record(
            "https://u1.example/post-2", "Scientific discovery agents design proteins"
        ),
    ]

    async def fake_fetch(_topics, rss_sources, **_kwargs):
        return FetchResult(
            records=records,
            stats=[SourceStat(name="u1", source_type="rss", status="ok", count=2)],
        )

    monkeypatch.setattr(workflow, "fetch_all_sources", fake_fetch)
    monkeypatch.setattr(
        workflow.OpenAINewsOrchestrator, "analyze_items", _passthrough_analyze
    )

    candidates = score_and_dedupe(
        records,
        topics.topics,
        set(),
        limit=10,
        soft=True,
        max_arxiv_ratio=1.0,
        source_adjustments={},
    )
    assert len(candidates) == 2

    await workflow._run_personal_sources(
        settings,
        topics,
        seen_keys=set(),
        global_item_ids={candidates[0].id},
        since_delta=timedelta(hours=24),
        report_date_str="2026-07-24",
    )

    user1_items = await localdb.list_user_edition_items(db_path, "2026-07-24", 1)
    assert [item["id"] for item in user1_items] == [candidates[1].id]


@pytest.mark.asyncio
async def test_personal_sources_user_failure_does_not_block_others(
    project_root, monkeypatch, tmp_path
):
    settings = load_project_settings(project_root, require_openai_key=False)
    topics = load_topics(settings.topics_path)
    db_path = tmp_path / "personal.sqlite3"
    settings.local_web_db_path = db_path
    await _upsert_personal_source(db_path, 1, "https://u1.example/feed")
    await _upsert_personal_source(db_path, 2, "https://u2.example/feed")

    async def flaky_fetch(_topics, rss_sources, **_kwargs):
        urls = [source.url for source in rss_sources]
        if any("u1.example" in url for url in urls):
            raise RuntimeError("network down")
        return _fetch_ok(urls)

    monkeypatch.setattr(workflow, "fetch_all_sources", flaky_fetch)
    monkeypatch.setattr(
        workflow.OpenAINewsOrchestrator, "analyze_items", _passthrough_analyze
    )

    # 单用户抓取异常被吞掉，不外抛。
    await workflow._run_personal_sources(
        settings,
        topics,
        seen_keys=set(),
        global_item_ids=set(),
        since_delta=timedelta(hours=24),
        report_date_str="2026-07-24",
    )

    assert await localdb.list_user_edition_items(db_path, "2026-07-24", 1) == []
    user2_items = await localdb.list_user_edition_items(db_path, "2026-07-24", 2)
    assert [item["url"] for item in user2_items] == ["https://u2.example/post-1"]


@pytest.mark.asyncio
async def test_personal_sources_analyze_failure_keeps_unanalyzed_items(
    project_root, monkeypatch, tmp_path
):
    settings = load_project_settings(project_root, require_openai_key=False)
    topics = load_topics(settings.topics_path)
    db_path = tmp_path / "personal.sqlite3"
    settings.local_web_db_path = db_path
    await _upsert_personal_source(db_path, 1, "https://u1.example/feed")

    async def fake_fetch(_topics, rss_sources, **_kwargs):
        return _fetch_ok([source.url for source in rss_sources])

    async def failing_analyze(self, items, *, on_progress=None):
        raise RuntimeError("llm down")

    monkeypatch.setattr(workflow, "fetch_all_sources", fake_fetch)
    monkeypatch.setattr(
        workflow.OpenAINewsOrchestrator, "analyze_items", failing_analyze
    )

    await workflow._run_personal_sources(
        settings,
        topics,
        seen_keys=set(),
        global_item_ids=set(),
        since_delta=timedelta(hours=24),
        report_date_str="2026-07-24",
    )

    # 分析失败仍落库未分析条目（无中文标题）。
    user1_items = await localdb.list_user_edition_items(db_path, "2026-07-24", 1)
    assert [item["url"] for item in user1_items] == ["https://u1.example/post-1"]
    assert not user1_items[0]["title_zh"]
