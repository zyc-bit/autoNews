from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from autonews import localdb, workflow
from autonews.exceptions import (
    LarkBaseError,
    LarkWikiError,
    PublicationGateError,
)
from autonews.fetchers import FetchResult, SourceStat
from autonews.interests import normalize_interest_payload
from autonews.models import SourceRecord
from autonews.scoring import score_and_dedupe
from autonews.settings import load_project_settings
from autonews.sources import load_sources
from autonews.storage import load_run_json
from autonews.topics import load_topics
from autonews.workflow import rerender_report_for_date, run_news_workflow


@pytest.fixture(autouse=True)
def _disable_live_image_enrichment(monkeypatch):
    """Workflow unit tests never depend on article/CDN network availability."""

    async def no_images(*_args, **_kwargs):
        return set()

    monkeypatch.setattr(workflow, "enrich_images", no_images)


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


@pytest.mark.asyncio
@pytest.mark.parametrize("use_ai", [False, True])
async def test_personal_candidates_use_48h_while_public_run_stays_24h(
    project_root, monkeypatch, tmp_path, use_ai
):
    settings = load_project_settings(project_root, require_openai_key=False)
    topics = load_topics(settings.topics_path)
    sources = load_sources(settings.sources_path)
    settings.local_web_db_path = tmp_path / "personal-window.sqlite3"
    settings.personal_daily_limit = 3
    settings.personal_core_slots = 0
    settings.personal_explicit_slots = 0
    settings.personal_explore_slots = 0

    user = await localdb.create_user(
        settings.local_web_db_path,
        "window-user",
        token="window-token",
    )
    await localdb.add_feedback(
        settings.local_web_db_path,
        user["id"],
        "profile-seed",
        "like",
    )
    await localdb.apply_topic_weight(
        settings.local_web_db_path,
        user["id"],
        "ai4s",
        1.0,
        ema_lambda=0.2,
    )

    anchor = datetime(2026, 7, 30, 8, tzinfo=UTC)
    monkeypatch.setattr(workflow, "utc_now", lambda: anchor)

    records = [
        SourceRecord(
            id="recent-12h",
            title="AI for science recent protein design",
            summary="Scientific discovery inside the public daily window.",
            url="https://example.org/recent-12h",
            source="Example",
            source_type="rss",
            published_at=anchor - timedelta(hours=12),
        ),
        SourceRecord(
            id="personal-36h",
            title="AI for science materials discovery update",
            summary="Protein design candidate inside the personal window.",
            url="https://example.org/personal-36h",
            source="Example",
            source_type="rss",
            published_at=anchor - timedelta(hours=36),
        ),
        SourceRecord(
            id="stale-49h",
            title="AI for science stale discovery update",
            summary="Protein design candidate outside the personal window.",
            url="https://example.org/stale-49h",
            source="Example",
            source_type="rss",
            published_at=anchor - timedelta(hours=49),
        ),
    ]
    fetch_windows: list[timedelta] = []

    async def fake_fetch(*_args, **kwargs):
        fetch_windows.append(kwargs["since_delta"])
        return FetchResult(
            records=records,
            stats=[SourceStat(name="example", source_type="rss", status="ok", count=3)],
        )

    pipeline_urls: list[str] = []

    async def fake_pipeline(self, *, items, since, limit, on_progress=None):
        pipeline_urls.extend(item.url for item in items)
        selected = items[:limit]
        return SimpleNamespace(
            items=selected,
            brief_zh="",
            stage_stats={},
            themes=[],
            selected_item_ids=[item.id for item in selected],
            risk_flags=[],
        )

    monkeypatch.setattr(workflow, "fetch_all_sources", fake_fetch)
    monkeypatch.setattr(
        workflow.OpenAINewsOrchestrator,
        "run_pipeline",
        fake_pipeline,
    )
    monkeypatch.setattr(
        workflow.OpenAINewsOrchestrator,
        "analyze_items",
        _passthrough_analyze,
    )

    run = await run_news_workflow(
        settings=settings,
        topics=topics,
        sources=sources,
        since="24h",
        limit=3,
        dry_run=False,
        use_ai=use_ai,
    )

    assert fetch_windows == [timedelta(hours=48)]
    assert [item.url for item in run.items] == ["https://example.org/recent-12h"]
    if use_ai:
        assert pipeline_urls == ["https://example.org/recent-12h"]
    assert run.since == "24h"
    assert run.metadata["records_collected"] == 1
    assert run.metadata["records_by_type"] == {"rss": 1}
    assert run.metadata["personal_candidate_lookback_hours"] == 48
    assert run.metadata["personal_candidate_records_collected"] == 2

    personal_items = await localdb.list_user_edition_items(
        settings.local_web_db_path,
        run.generated_at.date().isoformat(),
        user["id"],
    )
    assert {item["url"] for item in personal_items} == {
        "https://example.org/recent-12h",
        "https://example.org/personal-36h",
    }
    older_item = next(
        item
        for item in personal_items
        if item["url"] == "https://example.org/personal-36h"
    )
    assert older_item["origin"] == "profile"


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
    records = [
        _PERSONAL_RECORDS[url].model_copy(
            deep=True,
            update={"metadata": {"canonical_source_url": workflow.canonicalize_source_url(url)}},
        )
        for url in urls
    ]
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
    user1 = await localdb.create_user(db_path, "union-u1", token="union-t1")
    user2 = await localdb.create_user(db_path, "union-u2", token="union-t2")
    await _upsert_personal_source(db_path, user1["id"], "https://u1.example/feed")
    await _upsert_personal_source(
        db_path,
        user1["id"],
        "https://expired.example/feed",
        expires_at="2000-01-01T00:00:00+00:00",
    )
    await _upsert_personal_source(db_path, user2["id"], "https://u2.example/feed")

    fetched_urls: list[list[str]] = []
    fetched_windows: list[timedelta] = []

    async def fake_fetch(rss_sources, **kwargs):
        fetched_urls.append([source.url for source in rss_sources])
        fetched_windows.append(kwargs["since_delta"])
        return _fetch_ok([source.url for source in rss_sources])

    analyzed: list[list[str]] = []

    async def fake_analyze(self, items, *, on_progress=None):
        analyzed.append([item.id for item in items])
        for item in items:
            item.title_zh = "中文标题"
            item.summary_zh = "中文摘要"
        return items

    monkeypatch.setattr(workflow, "fetch_configured_sources", fake_fetch)
    monkeypatch.setattr(workflow.OpenAINewsOrchestrator, "analyze_items", fake_analyze)

    await workflow._run_personal_editions(
        settings,
        topics,
        seen_keys=set(),
        public_records=[],
        public_candidates=[],
        global_items=[],
        public_source_urls=set(),
        since_delta=timedelta(hours=48),
        report_date_str="2026-07-24",
        run_ai=True,
    )

    # 过期源未被抓取；两位用户的 URL 并集只抓一次、去重条目只分析一次。
    assert len(fetched_urls) == 1
    assert fetched_windows == [timedelta(hours=48)]
    assert set(fetched_urls[0]) == {
        "https://u1.example/feed",
        "https://u2.example/feed",
    }
    assert len(analyzed) == 1

    user1_items = await localdb.list_user_edition_items(
        db_path, "2026-07-24", user1["id"]
    )
    user2_items = await localdb.list_user_edition_items(
        db_path, "2026-07-24", user2["id"]
    )
    assert [item["url"] for item in user1_items] == ["https://u1.example/post-1"]
    assert [item["url"] for item in user2_items] == ["https://u2.example/post-1"]
    assert [item["rank"] for item in user1_items] == [0]
    assert user1_items[0]["title_zh"] == "中文标题"
    assert user1_items[0]["summary_zh"] == "中文摘要"
    assert user1_items[0]["origin"] == "source"
    assert await localdb.is_complete_user_edition(
        db_path, "2026-07-24", user1["id"]
    )


@pytest.mark.asyncio
async def test_feed_path_with_and_without_trailing_slash_never_cross_fans_out(
    project_root, monkeypatch, tmp_path
):
    settings = load_project_settings(project_root, require_openai_key=False)
    topics = load_topics(settings.topics_path)
    db_path = tmp_path / "slash-isolation.sqlite3"
    settings.local_web_db_path = db_path
    alice = await localdb.create_user(db_path, "slash-alice", token="slash-ta")
    bob = await localdb.create_user(db_path, "slash-bob", token="slash-tb")
    await _upsert_personal_source(db_path, alice["id"], "https://tenant.example/feed")
    await _upsert_personal_source(db_path, bob["id"], "https://tenant.example/feed/")

    async def fake_fetch(rss_sources, **_kwargs):
        records = []
        for source in rss_sources:
            suffix = "with-slash" if source.url.endswith("/") else "without-slash"
            records.append(
                _personal_record(
                    f"https://publisher.example/{suffix}",
                    f"AI for science update {suffix}",
                ).model_copy(
                    update={
                        "metadata": {
                            "canonical_source_url": workflow.canonicalize_source_url(
                                source.url
                            )
                        }
                    }
                )
            )
        return FetchResult(records=records)

    monkeypatch.setattr(workflow, "fetch_configured_sources", fake_fetch)
    await workflow._run_personal_editions(
        settings,
        topics,
        seen_keys=set(),
        public_records=[],
        public_candidates=[],
        global_items=[],
        public_source_urls=set(),
        since_delta=timedelta(hours=24),
        report_date_str="2026-07-24",
        run_ai=False,
    )

    alice_rows = await localdb.list_user_edition_items(
        db_path, "2026-07-24", alice["id"]
    )
    bob_rows = await localdb.list_user_edition_items(
        db_path, "2026-07-24", bob["id"]
    )
    assert [row["url"] for row in alice_rows] == [
        "https://publisher.example/without-slash"
    ]
    assert [row["url"] for row in bob_rows] == [
        "https://publisher.example/with-slash"
    ]


@pytest.mark.asyncio
async def test_personal_source_global_budget_is_fair_across_users(
    project_root, monkeypatch, tmp_path
):
    settings = load_project_settings(project_root, require_openai_key=False)
    settings.local_web_db_path = tmp_path / "fair-source-budget.sqlite3"
    settings.personal_global_source_limit = 3
    settings.personal_sources_per_user = 2
    topics = load_topics(settings.topics_path)
    users = [
        await localdb.create_user(
            settings.local_web_db_path, f"fair-source-u{index}", token=f"fst-{index}"
        )
        for index in range(3)
    ]
    for index, user in enumerate(users):
        for source_index in range(2):
            await _upsert_personal_source(
                settings.local_web_db_path,
                user["id"],
                f"https://fair-u{index}.example/feed-{source_index}",
            )

    fetched_urls: list[str] = []

    async def fake_fetch(rss_sources, **_kwargs):
        fetched_urls.extend(source.url for source in rss_sources)
        records = [
            _personal_record(
                f"https://articles.example/{source.url.split('//', 1)[1]}",
                f"AI for science update from {source.url}",
            ).model_copy(
                update={
                    "metadata": {
                        "canonical_source_url": workflow.canonicalize_source_url(
                            source.url
                        )
                    }
                }
            )
            for source in rss_sources
        ]
        return FetchResult(records=records)

    monkeypatch.setattr(workflow, "fetch_configured_sources", fake_fetch)
    await workflow._run_personal_editions(
        settings,
        topics,
        seen_keys=set(),
        public_records=[],
        public_candidates=[],
        global_items=[],
        public_source_urls=set(),
        since_delta=timedelta(hours=24),
        report_date_str="2026-07-28",
        run_ai=False,
    )

    assert len(fetched_urls) == 3
    # The per-day round-robin rotates each user's entry start as well as the
    # user start, so either subscription may receive this day's bounded slot.
    assert {url.rsplit("-", 1)[-1] for url in fetched_urls} == {"1"}
    assert {url.split("//", 1)[1].split(".", 1)[0] for url in fetched_urls} == {
        "fair-u0",
        "fair-u1",
        "fair-u2",
    }
    for user in users:
        rows = await localdb.list_user_edition_items(
            settings.local_web_db_path, "2026-07-28", user["id"]
        )
        assert len(rows) == 1


@pytest.mark.asyncio
async def test_personal_analysis_global_budget_is_fair_and_keeps_raw_items(
    project_root, monkeypatch, tmp_path
):
    settings = load_project_settings(project_root, require_openai_key=False)
    settings.local_web_db_path = tmp_path / "fair-analysis-budget.sqlite3"
    settings.personal_sources_per_user = 2
    settings.personal_global_source_limit = 6
    settings.personal_global_analysis_limit = 3
    topics = load_topics(settings.topics_path)
    users = [
        await localdb.create_user(
            settings.local_web_db_path,
            f"fair-analysis-u{index}",
            token=f"fat-{index}",
        )
        for index in range(3)
    ]
    for user_index, user in enumerate(users):
        for source_index in range(2):
            await _upsert_personal_source(
                settings.local_web_db_path,
                user["id"],
                f"https://analysis-u{user_index}.example/feed-{source_index}",
            )

    async def fake_fetch(rss_sources, **_kwargs):
        records = []
        for source in rss_sources:
            source_label = source.url.split("//", 1)[1].replace(".example/feed-", "-")
            title = (
                f"Protein design discovery from {source_label}"
                if source_label.endswith("-0")
                else f"Exascale AI-HPC climate workflow from {source_label}"
            )
            records.append(
                _personal_record(
                    f"https://articles.example/{source_label}",
                    title,
                ).model_copy(
                    update={
                        "metadata": {
                            "canonical_source_url": workflow.canonicalize_source_url(
                                source.url
                            )
                        }
                    }
                )
            )
        return FetchResult(records=records)

    analyzed_urls: list[str] = []

    async def fake_analyze(self, items, *, on_progress=None):
        analyzed_urls.extend(item.url for item in items)
        for item in items:
            item.title_zh = "已分析"
        return items

    monkeypatch.setattr(workflow, "fetch_configured_sources", fake_fetch)
    monkeypatch.setattr(workflow.OpenAINewsOrchestrator, "analyze_items", fake_analyze)
    await workflow._run_personal_editions(
        settings,
        topics,
        seen_keys=set(),
        public_records=[],
        public_candidates=[],
        global_items=[],
        public_source_urls=set(),
        since_delta=timedelta(hours=24),
        report_date_str="2026-07-28",
        run_ai=True,
    )

    assert len(analyzed_urls) == 3
    for user_index, user in enumerate(users):
        assert sum(f"analysis-u{user_index}" in url for url in analyzed_urls) == 1
        rows = await localdb.list_user_edition_items(
            settings.local_web_db_path, "2026-07-28", user["id"]
        )
        # Both selections survive even though only one per user fits the analyst budget.
        assert len(rows) == 2
        assert sum(row["title_zh"] == "已分析" for row in rows) == 1


def test_global_budget_start_rotates_without_starving_users():
    entries = {
        1: [("source-1", "one")],
        2: [("source-2", "two")],
        3: [("source-3", "three")],
    }

    selected_users = []
    for report_date in ("2026-07-28", "2026-07-29", "2026-07-30"):
        selected = workflow._fair_unique_union(
            entries,
            limit=1,
            rotation_seed=f"source:{report_date}",
        )
        selected_users.append(next(iter(selected.values())))

    assert set(selected_users) == {"one", "two", "three"}


def test_global_budget_rotates_each_users_later_entries_too():
    entries = {
        1: [("u1-a", "u1-a"), ("u1-b", "u1-b")],
        2: [("u2-a", "u2-a"), ("u2-b", "u2-b")],
        3: [("u3-a", "u3-a"), ("u3-b", "u3-b")],
    }
    seen = set()

    for day in range(6):
        report_date = (date(2026, 7, 28) + timedelta(days=day)).isoformat()
        seen.update(
            workflow._fair_unique_union(
                entries,
                limit=2,
                rotation_seed=f"source:{report_date}",
            ).values()
        )

    assert seen == {"u1-a", "u1-b", "u2-a", "u2-b", "u3-a", "u3-b"}


@pytest.mark.asyncio
async def test_shared_article_keeps_each_users_private_source_name(
    project_root, monkeypatch, tmp_path
):
    settings = load_project_settings(project_root, require_openai_key=False)
    topics = load_topics(settings.topics_path)
    db_path = tmp_path / "private-source-name.sqlite3"
    settings.local_web_db_path = db_path
    alice = await localdb.create_user(db_path, "private-a", token="private-ta")
    bob = await localdb.create_user(db_path, "private-b", token="private-tb")
    sources = [
        (alice, "Alice 私有别名", "https://alice.example/feed"),
        (bob, "Bob 私有别名", "https://bob.example/feed"),
    ]
    for user, name, url in sources:
        await localdb.upsert_user_source(
            db_path,
            user["id"],
            request_id=None,
            name=name,
            url=url,
            source_type="rss",
            language="zh",
            weight=None,
            expires_at=None,
        )

    async def fake_fetch(rss_sources, **_kwargs):
        records = []
        for source in rss_sources:
            records.append(
                _personal_record(
                    "https://shared.example/the-same-post",
                    "AI for science shared article",
                ).model_copy(
                    update={
                        "summary": f"private details from {source.url}",
                        "source": source.name,
                        "metadata": {
                            "canonical_source_url": workflow.canonicalize_source_url(
                                source.url
                            )
                        }
                    }
                )
            )
        return FetchResult(records=records)

    async def fake_analyze(self, items, *, on_progress=None):
        for item in items:
            item.title_zh = item.summary
        return items

    monkeypatch.setattr(workflow, "fetch_configured_sources", fake_fetch)
    monkeypatch.setattr(workflow.OpenAINewsOrchestrator, "analyze_items", fake_analyze)
    await workflow._run_personal_editions(
        settings,
        topics,
        seen_keys=set(),
        public_records=[],
        public_candidates=[],
        global_items=[],
        public_source_urls=set(),
        since_delta=timedelta(hours=24),
        report_date_str="2026-07-24",
        run_ai=True,
    )

    alice_rows = await localdb.list_user_edition_items(
        db_path, "2026-07-24", alice["id"]
    )
    bob_rows = await localdb.list_user_edition_items(
        db_path, "2026-07-24", bob["id"]
    )
    assert alice_rows[0]["personalization_reasons"] == [
        "来自你订阅的信息源：Alice 私有别名"
    ]
    assert bob_rows[0]["personalization_reasons"] == [
        "来自你订阅的信息源：Bob 私有别名"
    ]
    assert alice_rows[0]["source"] == "Personal source"
    assert bob_rows[0]["source"] == "Personal source"
    # Same article URL/title from two untrusted private feeds must not share the
    # persisted item row: summaries may contain feed-specific/private details.
    assert alice_rows[0]["id"] != bob_rows[0]["id"]
    assert alice_rows[0]["title_zh"] == "private details from https://alice.example/feed"
    assert bob_rows[0]["title_zh"] == "private details from https://bob.example/feed"


@pytest.mark.asyncio
async def test_personal_sources_skips_items_already_in_global(
    project_root, monkeypatch, tmp_path
):
    settings = load_project_settings(project_root, require_openai_key=False)
    topics = load_topics(settings.topics_path)
    db_path = tmp_path / "personal.sqlite3"
    settings.local_web_db_path = db_path
    user = await localdb.create_user(db_path, "merge-u1", token="merge-t1")
    await _upsert_personal_source(db_path, user["id"], "https://u1.example/feed")

    records = [
        _personal_record(
            "https://u1.example/post-1", "AI for science improves protein design"
        ),
        _personal_record(
            "https://u1.example/post-2", "Scientific discovery agents design proteins"
        ),
    ]

    async def fake_fetch(rss_sources, **_kwargs):
        for record in records:
            record.metadata["canonical_source_url"] = workflow.canonicalize_source_url(
                rss_sources[0].url
            )
        return FetchResult(
            records=records,
            stats=[SourceStat(name="u1", source_type="rss", status="ok", count=2)],
        )

    monkeypatch.setattr(workflow, "fetch_configured_sources", fake_fetch)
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

    await workflow._run_personal_editions(
        settings,
        topics,
        seen_keys=set(),
        public_records=[],
        public_candidates=candidates,
        global_items=[candidates[0]],
        public_source_urls=set(),
        since_delta=timedelta(hours=24),
        report_date_str="2026-07-24",
        run_ai=True,
    )

    user1_items = await localdb.list_user_edition_items(
        db_path, "2026-07-24", user["id"]
    )
    assert {item["id"] for item in user1_items} == {item.id for item in candidates}
    assert next(item for item in user1_items if item["id"] == candidates[0].id)[
        "origin"
    ] == "source"


@pytest.mark.asyncio
async def test_personal_sources_user_failure_does_not_block_others(
    project_root, monkeypatch, tmp_path
):
    settings = load_project_settings(project_root, require_openai_key=False)
    topics = load_topics(settings.topics_path)
    db_path = tmp_path / "personal.sqlite3"
    settings.local_web_db_path = db_path
    user1 = await localdb.create_user(db_path, "fallback-u1", token="fallback-t1")
    user2 = await localdb.create_user(db_path, "fallback-u2", token="fallback-t2")
    await _upsert_personal_source(db_path, user1["id"], "https://u1.example/feed")
    await _upsert_personal_source(db_path, user2["id"], "https://u2.example/feed")

    async def flaky_fetch(rss_sources, **_kwargs):
        raise RuntimeError("network down")

    monkeypatch.setattr(workflow, "fetch_configured_sources", flaky_fetch)
    monkeypatch.setattr(
        workflow.OpenAINewsOrchestrator, "analyze_items", _passthrough_analyze
    )

    global_record = _personal_record(
        "https://public.example/post", "AI for science public baseline"
    )
    global_item = score_and_dedupe(
        [global_record], topics.topics, set(), limit=1, soft=True
    )[0]
    # 并集抓取异常被吞掉；所有用户仍获得完整的公共降级版。
    await workflow._run_personal_editions(
        settings,
        topics,
        seen_keys=set(),
        public_records=[global_record],
        public_candidates=[global_item],
        global_items=[global_item],
        public_source_urls=set(),
        since_delta=timedelta(hours=24),
        report_date_str="2026-07-24",
        run_ai=True,
    )

    for user in (user1, user2):
        rows = await localdb.list_user_edition_items(
            db_path, "2026-07-24", user["id"]
        )
        assert [item["id"] for item in rows] == [global_item.id]
        assert await localdb.is_complete_user_edition(
            db_path, "2026-07-24", user["id"]
        )


@pytest.mark.asyncio
async def test_personal_source_removed_during_fetch_gets_no_quiet_notice(
    project_root, monkeypatch, tmp_path
):
    settings = load_project_settings(project_root, require_openai_key=False)
    topics = load_topics(settings.topics_path)
    db_path = tmp_path / "removed-during-fetch.sqlite3"
    settings.local_web_db_path = db_path
    user = await localdb.create_user(db_path, "removed-mid-fetch", token="rmf-token")
    source = await localdb.upsert_user_source(
        db_path,
        user["id"],
        request_id=None,
        name="即将退订的源",
        url="https://remove.example/feed",
        source_type="rss",
        language="zh",
        weight=None,
        expires_at=None,
    )
    key = workflow.canonicalize_source_url(source["url"])
    fixed_now = datetime(2026, 7, 30, 16, 30, tzinfo=UTC)

    async def unsubscribe_while_fetching(rss_sources, **_kwargs):
        assert [row.url for row in rss_sources] == [source["url"]]
        assert await localdb.remove_user_source(
            db_path, user["id"], source["id"]
        )
        return FetchResult(
            stats=[
                SourceStat(
                    name="Personal source",
                    source_type="rss",
                    status="empty",
                    canonical_url=key,
                    coverage_started_at=datetime(2026, 7, 29, 15, tzinfo=UTC),
                    coverage_ended_at=fixed_now,
                )
            ]
        )

    monkeypatch.setattr(workflow, "utc_now", lambda: fixed_now)
    monkeypatch.setattr(
        workflow, "fetch_configured_sources", unsubscribe_while_fetching
    )

    await workflow._run_personal_editions(
        settings,
        topics,
        seen_keys=set(),
        public_records=[],
        public_candidates=[],
        global_items=[],
        public_source_urls=set(),
        since_delta=timedelta(hours=48),
        report_date_str="2026-07-30",
        run_ai=False,
    )

    notifications, unread = await localdb.list_notifications(db_path, user["id"])
    assert notifications == []
    assert unread == 0


@pytest.mark.asyncio
async def test_personal_sources_analyze_failure_keeps_unanalyzed_items(
    project_root, monkeypatch, tmp_path
):
    settings = load_project_settings(project_root, require_openai_key=False)
    topics = load_topics(settings.topics_path)
    db_path = tmp_path / "personal.sqlite3"
    settings.local_web_db_path = db_path
    user = await localdb.create_user(db_path, "raw-u1", token="raw-t1")
    await _upsert_personal_source(db_path, user["id"], "https://u1.example/feed")

    async def fake_fetch(rss_sources, **_kwargs):
        return _fetch_ok([source.url for source in rss_sources])

    async def failing_analyze(self, items, *, on_progress=None):
        raise RuntimeError("llm down")

    monkeypatch.setattr(workflow, "fetch_configured_sources", fake_fetch)
    monkeypatch.setattr(
        workflow.OpenAINewsOrchestrator, "analyze_items", failing_analyze
    )

    await workflow._run_personal_editions(
        settings,
        topics,
        seen_keys=set(),
        public_records=[],
        public_candidates=[],
        global_items=[],
        public_source_urls=set(),
        since_delta=timedelta(hours=24),
        report_date_str="2026-07-24",
        run_ai=True,
    )

    # 分析失败仍落库未分析条目（无中文标题）。
    user1_items = await localdb.list_user_edition_items(
        db_path, "2026-07-24", user["id"]
    )
    assert [item["url"] for item in user1_items] == ["https://u1.example/post-1"]
    assert not user1_items[0]["title_zh"]


@pytest.mark.asyncio
async def test_identical_saved_query_runs_once_and_fans_out(
    project_root, monkeypatch, tmp_path
):
    settings = load_project_settings(project_root, require_openai_key=False)
    settings.local_web_db_path = tmp_path / "queries.sqlite3"
    topics = load_topics(settings.topics_path)
    users = [
        await localdb.create_user(
            settings.local_web_db_path, f"query-u{index}", token=f"query-t{index}"
        )
        for index in range(2)
    ]
    spec = normalize_interest_payload(
        {
            "query": "NeurIPS accepted papers",
            "venue": ["NeurIPS 2026"],
            "academic": True,
            "content_types": ["paper"],
        }
    )
    for user in users:
        await localdb.upsert_user_interest_subscription(
            settings.local_web_db_path,
            user["id"],
            request_id=None,
            kind="conference",
            name="NeurIPS 2026",
            raw_text="NeurIPS 2026",
            query=spec.model_dump(exclude={"query_hash"}),
            query_hash=spec.query_hash,
            topic_ids=[],
            weight=1.0,
            expires_at=None,
        )

    calls: list[str] = []
    query_windows: list[timedelta] = []
    record = SourceRecord(
        id="neurips-paper",
        title="Efficient Test-time Agents",
        summary="An accepted conference paper.",
        url="https://papers.example/neurips-2026",
        source="OpenAlex",
        source_type="openalex",
        published_at=datetime.now(UTC),
        metadata={"venue": "39th NeurIPS 2026", "content_type": "paper"},
    )

    async def fake_academic(query, **kwargs):
        calls.append(query)
        query_windows.append(kwargs["since_delta"])
        return FetchResult(
            records=[record],
            stats=[SourceStat(name="OpenAlex", source_type="openalex", status="ok", count=1)],
        )

    monkeypatch.setattr(workflow, "fetch_academic_query", fake_academic)
    await workflow._run_personal_editions(
        settings,
        topics,
        seen_keys=set(),
        public_records=[],
        public_candidates=[],
        global_items=[],
        public_source_urls=set(),
        since_delta=timedelta(hours=48),
        report_date_str="2026-07-27",
        run_ai=False,
    )

    assert len(calls) == 1
    assert query_windows == [timedelta(hours=48)]
    for user in users:
        rows = await localdb.list_user_edition_items(
            settings.local_web_db_path, "2026-07-27", user["id"]
        )
        assert [row["url"] for row in rows] == [record.url]
        assert rows[0]["origin"] == "interest"


@pytest.mark.asyncio
async def test_identical_general_direction_searches_live_web_once_and_fans_out(
    project_root, monkeypatch, tmp_path
):
    settings = load_project_settings(project_root, require_openai_key=False)
    settings.local_web_db_path = tmp_path / "general-queries.sqlite3"
    topics = load_topics(settings.topics_path)
    users = [
        await localdb.create_user(
            settings.local_web_db_path, f"general-u{index}", token=f"general-t{index}"
        )
        for index in range(2)
    ]
    spec = normalize_interest_payload(
        {
            "query": "具身智能创业公司产品发布",
            "external_query": "embodied AI startup product launch",
            "include_terms": ["具身智能", "embodied AI"],
            "academic": False,
        }
    )
    for user in users:
        await localdb.upsert_user_interest_subscription(
            settings.local_web_db_path,
            user["id"],
            request_id=None,
            kind="other",
            name="具身智能创业产品",
            raw_text="具身智能创业公司产品发布",
            query=spec.model_dump(exclude={"query_hash"}),
            query_hash=spec.query_hash,
            topic_ids=[],
            weight=1.0,
            expires_at=None,
        )

    calls: list[str] = []
    query_windows: list[timedelta] = []
    record = SourceRecord(
        id="general-live-result",
        title="Atlas unveils R1",
        summary="",
        url="https://news.example/robot-launch",
        source="News",
        source_type="brave_news_search",
        published_at=datetime.now(UTC),
    )

    async def fake_general(query, **kwargs):
        calls.append(query)
        query_windows.append(kwargs["since_delta"])
        return FetchResult(records=[record])

    monkeypatch.setattr(workflow, "fetch_general_query", fake_general)
    await workflow._run_personal_editions(
        settings,
        topics,
        seen_keys=set(),
        public_records=[],
        public_candidates=[],
        global_items=[],
        public_source_urls=set(),
        since_delta=timedelta(hours=48),
        report_date_str="2026-07-27",
        run_ai=False,
    )

    assert len(calls) == 1
    assert query_windows == [timedelta(hours=48)]
    assert '"embodied AI startup product launch"' in calls[0]
    for user in users:
        rows = await localdb.list_user_edition_items(
            settings.local_web_db_path, "2026-07-27", user["id"]
        )
        assert [row["url"] for row in rows] == [record.url]
        assert rows[0]["origin"] == "interest"


@pytest.mark.asyncio
async def test_saved_search_concurrency_is_bounded_and_failures_are_isolated(
    project_root, monkeypatch, tmp_path
):
    settings = load_project_settings(project_root, require_openai_key=False)
    settings.local_web_db_path = tmp_path / "concurrent-queries.sqlite3"
    settings.personal_query_concurrency = 2
    topics = load_topics(settings.topics_path)
    user = await localdb.create_user(
        settings.local_web_db_path, "concurrent-query-u", token="concurrent-query-t"
    )
    terms = ["parallel-alpha", "parallel-beta", "parallel-failure", "parallel-delta"]
    for term in terms:
        spec = normalize_interest_payload(
            {
                "query": term,
                "external_query": term,
                "include_terms": [term],
                "academic": False,
            }
        )
        await localdb.upsert_user_interest_subscription(
            settings.local_web_db_path,
            user["id"],
            request_id=None,
            kind="other",
            name=term,
            raw_text=term,
            query=spec.model_dump(exclude={"query_hash"}),
            query_hash=spec.query_hash,
            topic_ids=[],
            weight=1.0,
            expires_at=None,
        )

    active = 0
    max_active = 0
    calls: list[str] = []

    async def fake_general(query, **_kwargs):
        nonlocal active, max_active
        calls.append(query)
        active += 1
        max_active = max(max_active, active)
        try:
            await asyncio.sleep(0.02)
            if "parallel-failure" in query:
                raise RuntimeError("isolated provider failure")
            term = next(term for term in terms if term in query)
            return FetchResult(
                records=[
                    SourceRecord(
                        id=f"result-{term}",
                        # Keep the synthetic titles intentionally dissimilar so
                        # this test exercises query fan-out rather than fuzzy
                        # cross-provider article de-duplication.
                        title=term,
                        summary=f"Independent result tagged {term}.",
                        url=f"https://news.example/{term}",
                        source="News",
                        source_type="brave_news_search",
                        published_at=datetime.now(UTC),
                    )
                ]
            )
        finally:
            active -= 1

    monkeypatch.setattr(workflow, "fetch_general_query", fake_general)
    await workflow._run_personal_editions(
        settings,
        topics,
        seen_keys=set(),
        public_records=[],
        public_candidates=[],
        global_items=[],
        public_source_urls=set(),
        since_delta=timedelta(hours=24),
        report_date_str="2026-07-27",
        run_ai=False,
    )

    assert len(calls) == len(terms)
    assert max_active == settings.personal_query_concurrency
    rows = await localdb.list_user_edition_items(
        settings.local_web_db_path, "2026-07-27", user["id"]
    )
    assert {row["url"] for row in rows} == {
        f"https://news.example/{term}"
        for term in terms
        if term != "parallel-failure"
    }


@pytest.mark.asyncio
async def test_general_query_global_budget_is_fair_across_users(
    project_root, monkeypatch, tmp_path
):
    settings = load_project_settings(project_root, require_openai_key=False)
    settings.local_web_db_path = tmp_path / "fair-query-budget.sqlite3"
    settings.personal_global_query_limit = 3
    settings.personal_queries_per_user = 2
    topics = load_topics(settings.topics_path)
    users = [
        await localdb.create_user(
            settings.local_web_db_path, f"fair-query-u{index}", token=f"fqt-{index}"
        )
        for index in range(3)
    ]
    for user_index, user in enumerate(users):
        for query_index in range(2):
            term = f"unique-focus-{user_index}-{query_index}"
            spec = normalize_interest_payload(
                {
                    "query": term,
                    "external_query": term,
                    "include_terms": [term],
                    "academic": False,
                }
            )
            await localdb.upsert_user_interest_subscription(
                settings.local_web_db_path,
                user["id"],
                request_id=None,
                kind="other",
                name=term,
                raw_text=term,
                query=spec.model_dump(exclude={"query_hash"}),
                query_hash=spec.query_hash,
                topic_ids=[],
                weight=1.0,
                expires_at=None,
            )

    calls: list[str] = []

    async def fake_general(query, **_kwargs):
        calls.append(query)
        term = next(
            f"unique-focus-{user_index}-{query_index}"
            for user_index in range(3)
            for query_index in range(2)
            if f"unique-focus-{user_index}-{query_index}" in query
        )
        return FetchResult(
            records=[
                SourceRecord(
                    id=f"result-{term}",
                    title=f"Research update for {term}",
                    summary=f"Latest product and research news about {term}.",
                    url=f"https://news.example/{term}",
                    source="News",
                    source_type="brave_news_search",
                    published_at=datetime.now(UTC),
                )
            ]
        )

    monkeypatch.setattr(workflow, "fetch_general_query", fake_general)
    await workflow._run_personal_editions(
        settings,
        topics,
        seen_keys=set(),
        public_records=[],
        public_candidates=[],
        global_items=[],
        public_source_urls=set(),
        since_delta=timedelta(hours=24),
        report_date_str="2026-07-28",
        run_ai=False,
    )

    assert len(calls) == 3
    for user_index, user in enumerate(users):
        assert any(
            f"unique-focus-{user_index}-{query_index}" in query
            for query_index in range(2)
            for query in calls
        )
        rows = await localdb.list_user_edition_items(
            settings.local_web_db_path, "2026-07-28", user["id"]
        )
        assert len(rows) == 1
        assert rows[0]["url"].startswith(
            f"https://news.example/unique-focus-{user_index}-"
        )


@pytest.mark.asyncio
async def test_saved_query_still_matches_public_pool_when_external_budget_is_zero(
    project_root, monkeypatch, tmp_path
):
    settings = load_project_settings(project_root, require_openai_key=False)
    settings.local_web_db_path = tmp_path / "zero-query-budget.sqlite3"
    settings.personal_global_query_limit = 0
    topics = load_topics(settings.topics_path)
    user = await localdb.create_user(
        settings.local_web_db_path, "zero-query-u", token="zero-query-t"
    )
    spec = normalize_interest_payload(
        {
            "query": "具身智能产品发布",
            "include_terms": ["具身智能"],
            "academic": False,
        }
    )
    await localdb.upsert_user_interest_subscription(
        settings.local_web_db_path,
        user["id"],
        request_id=None,
        kind="other",
        name="具身智能产品",
        raw_text="具身智能产品发布",
        query=spec.model_dump(exclude={"query_hash"}),
        query_hash=spec.query_hash,
        topic_ids=[],
        weight=1.0,
        expires_at=None,
    )
    record = SourceRecord(
        id="public-embodied-ai",
        title="具身智能产品发布新版本",
        summary="机器人具身智能平台发布了新产品。",
        url="https://public.example/embodied-ai",
        source="Public",
        source_type="rss",
        published_at=datetime.now(UTC),
    )
    candidate = workflow.score_explicit_record(record, topics.topics, set())

    async def should_not_search(*_args, **_kwargs):
        raise AssertionError("external query budget is zero")

    monkeypatch.setattr(workflow, "fetch_general_query", should_not_search)
    await workflow._run_personal_editions(
        settings,
        topics,
        seen_keys=set(),
        public_records=[record],
        public_candidates=[candidate],
        global_items=[candidate],
        public_source_urls=set(),
        since_delta=timedelta(hours=24),
        report_date_str="2026-07-28",
        run_ai=False,
    )

    rows = await localdb.list_user_edition_items(
        settings.local_web_db_path, "2026-07-28", user["id"]
    )
    assert [row["url"] for row in rows] == [record.url]
    assert rows[0]["origin"] == "interest"


@pytest.mark.asyncio
async def test_saved_query_negative_terms_filter_entire_personal_edition(
    project_root, monkeypatch, tmp_path
):
    settings = load_project_settings(project_root, require_openai_key=False)
    settings.local_web_db_path = tmp_path / "negative.sqlite3"
    topics = load_topics(settings.topics_path)
    user = await localdb.create_user(
        settings.local_web_db_path, "negative-u", token="negative-t"
    )
    spec = normalize_interest_payload(
        {
            "query": "AI Agent 产品动态",
            "include_terms": ["AI Agent"],
            "exclude_terms": ["融资"],
            "academic": False,
        }
    )
    await localdb.upsert_user_interest_subscription(
        settings.local_web_db_path,
        user["id"],
        request_id=None,
        kind="other",
        name="AI Agent 产品",
        raw_text="AI Agent 产品动态，但不要融资",
        query=spec.model_dump(exclude={"query_hash"}),
        query_hash=spec.query_hash,
        topic_ids=[],
        weight=1.0,
        expires_at=None,
    )
    records = [
        SourceRecord(
            id="funding",
            title="AI Agent 创业公司完成融资",
            summary="大模型智能体创业公司的新一轮融资。",
            url="https://example.com/funding",
            source="Public",
            source_type="rss",
            published_at=datetime.now(UTC),
        ),
        SourceRecord(
            id="release",
            title="AI Agent 产品发布新版工具调用",
            summary="智能体产品推出新版本。",
            url="https://example.com/release",
            source="Public",
            source_type="rss",
            published_at=datetime.now(UTC),
        ),
    ]
    candidates = workflow.score_explicit_records(records, topics.topics, set())
    assert len(candidates) == 2

    async def no_external_results(*_args, **_kwargs):
        return FetchResult()

    monkeypatch.setattr(workflow, "fetch_general_query", no_external_results)

    await workflow._run_personal_editions(
        settings,
        topics,
        seen_keys=set(),
        public_records=records,
        public_candidates=candidates,
        global_items=candidates,
        public_source_urls=set(),
        since_delta=timedelta(hours=24),
        report_date_str="2026-07-27",
        run_ai=False,
    )
    rows = await localdb.list_user_edition_items(
        settings.local_web_db_path, "2026-07-27", user["id"]
    )
    assert {row["url"] for row in rows} == {"https://example.com/release"}
