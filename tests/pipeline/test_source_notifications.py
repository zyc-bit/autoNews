from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from autonews.pipeline import fetchers, workflow
from autonews.db import localdb
from autonews.pipeline.fetchers import FetchResult, SourceStat, canonicalize_source_url
from autonews.core.models import SourceRecord
from autonews.pipeline.source_notifications import (
    SourceFetchEvidence,
    configured_source_evidence,
    configured_source_statuses,
    notify_sources_without_updates,
    previous_local_day_window,
)
from autonews.core.settings import load_project_settings
from autonews.pipeline.sources import RssSource
from autonews.pipeline.topics import load_topics


NOW = datetime(2026, 7, 30, 16, 30, tzinfo=UTC)


def _record(source_url: str, published_at: datetime) -> SourceRecord:
    return SourceRecord(
        id=f"record-{published_at.timestamp()}",
        title="Source update",
        url="https://publisher.example/update",
        source="Subscribed source",
        source_type="rss",
        published_at=published_at,
        metadata={"canonical_source_url": source_url},
    )


async def _source(
    db_path,
    user_id: int,
    *,
    name: str,
    url: str,
    created_at: datetime = datetime(2026, 7, 29, 12, tzinfo=UTC),
) -> dict:
    return await localdb.upsert_user_source(
        db_path,
        user_id,
        request_id=None,
        name=name,
        url=url,
        source_type="rss",
        language="zh",
        weight=None,
        expires_at=None,
        now_iso=created_at.isoformat(),
    )


def test_previous_day_uses_complete_shanghai_calendar_day():
    # 2026-07-30 16:30 UTC is 2026-07-31 00:30 in Shanghai.
    window = previous_local_day_window(NOW, timezone_name="Asia/Shanghai")

    assert window.date.isoformat() == "2026-07-30"
    assert window.start == datetime(2026, 7, 29, 16, tzinfo=UTC)
    assert window.end == datetime(2026, 7, 30, 16, tzinfo=UTC)


@pytest.mark.parametrize(
    ("now", "expected_start", "expected_end", "expected_hours"),
    [
        (
            datetime(2026, 3, 9, 12, tzinfo=UTC),
            datetime(2026, 3, 8, 5, tzinfo=UTC),
            datetime(2026, 3, 9, 4, tzinfo=UTC),
            23,
        ),
        (
            datetime(2026, 11, 2, 12, tzinfo=UTC),
            datetime(2026, 11, 1, 4, tzinfo=UTC),
            datetime(2026, 11, 2, 5, tzinfo=UTC),
            25,
        ),
    ],
)
def test_previous_day_respects_new_york_dst_boundaries(
    now, expected_start, expected_end, expected_hours
):
    window = previous_local_day_window(now, timezone_name="America/New_York")

    assert window.start == expected_start
    assert window.end == expected_end
    assert (window.end - window.start) == timedelta(hours=expected_hours)


def test_configured_statuses_only_include_url_sources_and_success_wins():
    key = "https://feeds.example/news"
    result = FetchResult(
        stats=[
            SourceStat(name="API", source_type="arxiv", status="empty"),
            SourceStat(
                name="Feed failed attempt",
                source_type="rss",
                status="error",
                canonical_url=key,
            ),
            SourceStat(
                name="Feed successful retry",
                source_type="rss",
                status="empty",
                canonical_url=key,
            ),
        ]
    )

    assert configured_source_statuses(result) == {key: "empty"}


def test_capped_configured_source_is_unverifiable():
    key = "https://busy.example/feed"
    result = FetchResult(
        stats=[
            SourceStat(
                name="Busy feed",
                source_type="rss",
                status="ok",
                count=30,
                canonical_url=key,
                possibly_truncated=True,
                coverage_started_at=datetime(2026, 7, 29, 15, tzinfo=UTC),
                coverage_ended_at=NOW,
            )
        ]
    )

    assert configured_source_statuses(result) == {key: "truncated"}
    assert configured_source_evidence(result)[key].status == "truncated"


@pytest.mark.asyncio
async def test_quiet_source_notice_is_dated_named_and_idempotent(tmp_path):
    db = tmp_path / "quiet-source.sqlite3"
    user = await localdb.create_user(db, "quiet-user", token="quiet-token")
    source = await _source(
        db,
        user["id"],
        name="安静的实验室博客",
        url="https://quiet.example/feed",
    )
    rows = await localdb.list_active_user_sources(db, now_iso=NOW.isoformat())
    key = canonicalize_source_url(source["url"])
    kwargs = {
        "records": [],
        "attempted_sources": {
            key: SourceFetchEvidence(
                status="empty",
                coverage_started_at=datetime(2026, 7, 29, 15, tzinfo=UTC),
                coverage_ended_at=NOW,
            )
        },
        "now": NOW,
        "timezone_name": "Asia/Shanghai",
    }

    first = await notify_sources_without_updates(db, rows, **kwargs)
    second = await notify_sources_without_updates(db, rows, **kwargs)

    assert first.created == 1
    assert first.existing == 0
    assert second.created == 0
    assert second.existing == 1
    notifications, unread = await localdb.list_notifications(db, user["id"])
    assert unread == 1
    assert len(notifications) == 1
    notice = notifications[0]
    assert notice["type"] == "source_no_update"
    assert "安静的实验室博客" in notice["content"]
    assert "2026-07-30" in notice["content"]
    assert notice["dedupe_key"] == (
        f"source_no_update:2026-07-30:{source['source_id']}"
    )
    assert notice["metadata"] == {
        "reportDate": "2026-07-30",
        "sourceId": source["source_id"],
        "sourceName": "安静的实验室博客",
        "sourceUrl": key,
        "timezone": "Asia/Shanghai",
    }


@pytest.mark.parametrize(
    "created_at",
    [
        NOW.isoformat(),  # subscribed today, after yesterday ended
        None,
        "not-an-instant",
        "2026-07-29T12:00:00",  # timezone-naive legacy value
    ],
)
@pytest.mark.asyncio
async def test_new_or_unverifiable_subscription_is_not_backfilled(
    tmp_path, created_at
):
    db = tmp_path / "subscription-age.sqlite3"
    user = await localdb.create_user(db, "new-source-user", token="new-source-token")
    source = await _source(
        db,
        user["id"],
        name="New source",
        url="https://new-source.example/feed",
    )
    rows = await localdb.list_active_user_sources(db, now_iso=NOW.isoformat())
    rows[0]["created_at"] = created_at
    key = canonicalize_source_url(source["url"])

    result = await notify_sources_without_updates(
        db,
        rows,
        records=[],
        attempted_sources={
            key: SourceFetchEvidence(
                status="empty",
                coverage_started_at=datetime(2026, 7, 29, 15, tzinfo=UTC),
                coverage_ended_at=NOW,
            )
        },
        now=NOW,
        timezone_name="Asia/Shanghai",
    )

    assert result.created == 0
    assert result.skipped_unverified == 1
    assert (await localdb.list_notifications(db, user["id"]))[0] == []


@pytest.mark.asyncio
async def test_ok_source_requires_pre_filter_history_crossing_yesterday(tmp_path):
    db = tmp_path / "history-anchor.sqlite3"
    user = await localdb.create_user(db, "anchor-user", token="anchor-token")
    source = await _source(
        db,
        user["id"],
        name="仅展示今日的源",
        url="https://anchor.example/feed",
    )
    rows = await localdb.list_active_user_sources(db, now_iso=NOW.isoformat())
    key = canonicalize_source_url(source["url"])
    today_record = _record(key, datetime(2026, 7, 30, 16, 15, tzinfo=UTC))

    unverifiable = await notify_sources_without_updates(
        db,
        rows,
        records=[today_record],
        attempted_sources={
            key: SourceFetchEvidence(
                status="ok",
                coverage_started_at=datetime(2026, 7, 29, 15, tzinfo=UTC),
                coverage_ended_at=NOW,
                oldest_observed_at=today_record.published_at,
            )
        },
        now=NOW,
        timezone_name="Asia/Shanghai",
    )
    assert unverifiable.created == 0
    assert unverifiable.skipped_unverified == 1

    # The fetcher computes this timestamp before applying the ``since`` filter,
    # so an old entry proves the feed's visible history crossed all of yesterday.
    verified = await notify_sources_without_updates(
        db,
        rows,
        records=[today_record],
        attempted_sources={
            key: SourceFetchEvidence(
                status="ok",
                coverage_started_at=datetime(2026, 7, 29, 15, tzinfo=UTC),
                coverage_ended_at=NOW,
                oldest_observed_at=datetime(2026, 7, 29, 14, tzinfo=UTC),
            )
        },
        now=NOW,
        timezone_name="Asia/Shanghai",
    )
    assert verified.created == 1
    assert verified.skipped_unverified == 0


@pytest.mark.asyncio
async def test_date_only_yesterday_suppresses_notice_in_negative_offset_timezone(
    tmp_path,
):
    db = tmp_path / "date-only.sqlite3"
    user = await localdb.create_user(db, "date-only-user", token="date-only-token")
    source = await _source(
        db,
        user["id"],
        name="Date-only feed",
        url="https://date-only.example/feed",
    )
    rows = await localdb.list_active_user_sources(
        db, now_iso="2026-07-31T08:00:00+00:00"
    )
    key = canonicalize_source_url(source["url"])
    now = datetime(2026, 7, 31, 8, tzinfo=UTC)  # 01:00 July 31 in Los Angeles

    result = await notify_sources_without_updates(
        db,
        rows,
        # The synthetic UTC-midnight record may have been filtered before this
        # stage; the raw calendar-date evidence must still suppress the notice.
        records=[],
        attempted_sources={
            key: SourceFetchEvidence(
                status="ok",
                coverage_started_at=datetime(2026, 7, 30, 6, tzinfo=UTC),
                coverage_ended_at=now,
                oldest_observed_at=datetime(2026, 7, 29, tzinfo=UTC),
                observed_date_only_dates=("2026-07-30",),
            )
        },
        now=now,
        timezone_name="America/Los_Angeles",
    )

    assert result.updated_sources == 1
    assert result.created == 0
    assert (await localdb.list_notifications(db, user["id"]))[0] == []


@pytest.mark.asyncio
async def test_date_only_today_is_not_shifted_into_yesterday_in_negative_timezone(
    tmp_path,
):
    db = tmp_path / "date-only-reverse.sqlite3"
    user = await localdb.create_user(
        db, "date-only-reverse-user", token="date-only-reverse-token"
    )
    source = await _source(
        db,
        user["id"],
        name="Date-only reverse feed",
        url="https://date-only-reverse.example/feed",
    )
    rows = await localdb.list_active_user_sources(
        db, now_iso="2026-07-30T12:00:00+00:00"
    )
    key = canonicalize_source_url(source["url"])
    now = datetime(2026, 7, 30, 12, tzinfo=UTC)  # 05:00 July 30 in Los Angeles
    synthetic_midnight = _record(key, datetime(2026, 7, 30, tzinfo=UTC))
    synthetic_midnight.metadata["published_calendar_date"] = "2026-07-30"

    result = await notify_sources_without_updates(
        db,
        rows,
        records=[synthetic_midnight],
        attempted_sources={
            key: SourceFetchEvidence(
                status="ok",
                coverage_started_at=datetime(2026, 7, 29, 6, tzinfo=UTC),
                coverage_ended_at=now,
                oldest_observed_at=datetime(2026, 7, 28, tzinfo=UTC),
                observed_date_only_dates=("2026-07-30",),
            )
        },
        now=now,
        timezone_name="America/Los_Angeles",
    )

    # UTC midnight appears as 17:00 July 29 in Los Angeles, but the publisher
    # only asserted the July 30 calendar date. It must not suppress July 29's
    # quiet notice through a synthetic timezone shift.
    assert result.updated_sources == 0
    assert result.created == 1


@pytest.mark.asyncio
async def test_quiet_sources_use_one_bulk_write_call(tmp_path, monkeypatch):
    db = tmp_path / "bulk-source-notices.sqlite3"
    user = await localdb.create_user(db, "bulk-user", token="bulk-token")
    first = await _source(
        db, user["id"], name="Quiet A", url="https://quiet-a.example/feed"
    )
    second = await _source(
        db, user["id"], name="Quiet B", url="https://quiet-b.example/feed"
    )
    rows = await localdb.list_active_user_sources(db, now_iso=NOW.isoformat())
    keys = [
        canonicalize_source_url(first["url"]),
        canonicalize_source_url(second["url"]),
    ]
    original_bulk = localdb.add_system_notifications
    batch_sizes: list[int] = []

    async def tracked_bulk(db_path, drafts):
        batch_sizes.append(len(drafts))
        return await original_bulk(db_path, drafts)

    async def forbidden_single(*_args, **_kwargs):
        raise AssertionError("source notifications must not write one message at a time")

    monkeypatch.setattr(localdb, "add_system_notifications", tracked_bulk)
    monkeypatch.setattr(localdb, "add_system_notification", forbidden_single)
    result = await notify_sources_without_updates(
        db,
        rows,
        records=[],
        attempted_sources={
            key: SourceFetchEvidence(
                status="empty",
                coverage_started_at=datetime(2026, 7, 29, 15, tzinfo=UTC),
                coverage_ended_at=NOW,
            )
            for key in keys
        },
        now=NOW,
        timezone_name="Asia/Shanghai",
    )

    assert batch_sizes == [2]
    assert result.created == 2
    assert result.existing == 0


@pytest.mark.asyncio
async def test_notice_requires_success_full_coverage_and_no_yesterday_record(tmp_path):
    db = tmp_path / "verified-empty.sqlite3"
    user = await localdb.create_user(db, "verified-user", token="verified-token")
    sources = {
        label: await _source(
            db,
            user["id"],
            name=label,
            url=f"https://{label}.example/feed",
        )
        for label in ("updated", "failed", "unbudgeted", "short-window")
    }
    rows = await localdb.list_active_user_sources(db, now_iso=NOW.isoformat())
    keys = {
        label: canonicalize_source_url(source["url"])
        for label, source in sources.items()
    }

    result = await notify_sources_without_updates(
        db,
        rows,
        records=[
            # Inside 2026-07-30 in Shanghai, so this source did update.
            _record(keys["updated"], datetime(2026, 7, 30, 10, tzinfo=UTC))
        ],
        attempted_sources={
            keys["updated"]: SourceFetchEvidence(
                "ok", datetime(2026, 7, 29, 15, tzinfo=UTC), NOW
            ),
            keys["failed"]: SourceFetchEvidence(
                "error", datetime(2026, 7, 29, 15, tzinfo=UTC), NOW
            ),
            keys["short-window"]: SourceFetchEvidence(
                "empty", datetime(2026, 7, 30, 8, tzinfo=UTC), NOW
            ),
            # The unbudgeted source has no stat at all.
        },
        now=NOW,
        timezone_name="Asia/Shanghai",
    )

    assert result.created == 0
    assert result.updated_sources == 1
    assert result.skipped_unverified == 3
    notifications, unread = await localdb.list_notifications(db, user["id"])
    assert notifications == []
    assert unread == 0


@pytest.mark.asyncio
async def test_personal_daily_chain_covers_private_and_public_sources_with_short_lookback(
    project_root, tmp_path, monkeypatch
):
    settings = load_project_settings(project_root, require_openai_key=False)
    settings.local_web_db_path = tmp_path / "daily-chain.sqlite3"
    topics = load_topics(settings.topics_path)
    user = await localdb.create_user(
        settings.local_web_db_path,
        "daily-chain-user",
        token="daily-chain-token",
    )
    private = await _source(
        settings.local_web_db_path,
        user["id"],
        name="私有 RSS",
        url="https://private.example/feed",
    )
    public = await _source(
        settings.local_web_db_path,
        user["id"],
        name="公共实验室博客",
        url="https://public.example/feed",
    )
    private_key = canonicalize_source_url(private["url"])
    public_key = canonicalize_source_url(public["url"])
    fetched_windows: list[timedelta] = []

    async def fake_fetch(sources, **kwargs):
        assert [source.url for source in sources] == [private["url"]]
        fetched_windows.append(kwargs["since_delta"])
        return FetchResult(
            stats=[
                SourceStat(
                    name="Personal source",
                    source_type="rss",
                    status="empty",
                    canonical_url=private_key,
                    coverage_started_at=datetime(2026, 7, 29, 15, tzinfo=UTC),
                    coverage_ended_at=NOW,
                )
            ]
        )

    workflow_times = iter(
        (NOW, NOW + timedelta(seconds=2), NOW + timedelta(seconds=3))
    )
    monkeypatch.setattr(workflow, "utc_now", lambda: next(workflow_times))
    monkeypatch.setattr(workflow, "fetch_configured_sources", fake_fetch)

    await workflow._run_personal_editions(
        settings,
        topics,
        seen_keys=set(),
        public_records=[],
        public_candidates=[],
        global_items=[],
        public_source_urls={public_key},
        since_delta=timedelta(hours=1),
        report_date_str="2026-07-30",
        public_source_evidence={
            public_key: SourceFetchEvidence(
                "empty", datetime(2026, 7, 29, 15, tzinfo=UTC), NOW
            )
        },
        run_ai=False,
    )

    # The one-hour candidate setting is widened for the private source so its
    # result covers all of yesterday; the public source reuses verified main-pass
    # evidence and is not fetched a second time.
    assert fetched_windows == [timedelta(hours=24, minutes=30, seconds=7)]
    notifications, unread = await localdb.list_notifications(
        settings.local_web_db_path, user["id"]
    )
    assert unread == 2
    assert {notice["metadata"]["sourceId"] for notice in notifications} == {
        private["source_id"],
        public["source_id"],
    }


@pytest.mark.asyncio
async def test_request_started_before_midnight_is_skipped_even_if_parsing_finishes_after(
    tmp_path, monkeypatch
):
    db = tmp_path / "midnight.sqlite3"
    user = await localdb.create_user(db, "midnight-user", token="midnight-token")
    source = await _source(
        db,
        user["id"],
        name="午夜前抓取的源",
        url="https://midnight.example/feed",
    )
    rows = await localdb.list_active_user_sources(db, now_iso=NOW.isoformat())
    key = canonicalize_source_url(source["url"])

    ticks = iter(
        (
            datetime(2026, 7, 30, 15, 58, tzinfo=UTC),  # cutoff reference
            datetime(2026, 7, 30, 15, 59, tzinfo=UTC),  # before request
            datetime(2026, 7, 30, 16, 1, tzinfo=UTC),  # fake parse completion
        )
    )

    async def finishes_after_midnight(
        _client, _source, *, since, limit, diagnostics=None
    ):
        assert fetchers.utc_now() == datetime(2026, 7, 30, 16, 1, tzinfo=UTC)
        return []

    monkeypatch.setattr(fetchers, "utc_now", lambda: next(ticks))
    monkeypatch.setattr(
        fetchers, "_rss_fetcher_for", lambda _source: finishes_after_midnight
    )
    fetch_result = await fetchers.fetch_configured_sources(
        [RssSource(name="午夜源", url=source["url"])],
        since_delta=timedelta(hours=48),
    )
    evidence = configured_source_evidence(fetch_result)
    assert evidence[key].coverage_ended_at == datetime(
        2026, 7, 30, 15, 59, tzinfo=UTC
    )

    # At NOW Shanghai has just crossed into July 31, so July 30 is yesterday.
    # The request began at 23:59 local and parsing finished at 00:01. Recording
    # task completion as coverage would be unsafe, so the pre-request timestamp
    # correctly leaves the final minute unverifiable.
    result = await notify_sources_without_updates(
        db,
        rows,
        records=[],
        attempted_sources=evidence,
        now=NOW,
        timezone_name="Asia/Shanghai",
    )

    assert result.created == 0
    assert result.skipped_unverified == 1
