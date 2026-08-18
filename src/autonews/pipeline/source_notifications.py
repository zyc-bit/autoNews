"""Daily inbox notices for explicitly subscribed URL sources.

This module deliberately consumes fetch evidence from the current run.  An
absence of records in the database is not enough to claim that a source had no
updates: it may have failed, been skipped by the global source budget, or have
been fetched through an incomplete time window.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from autonews.db import localdb
from autonews.pipeline.fetchers import FetchResult, canonicalize_source_url
from autonews.core.models import SourceRecord

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class LocalDayWindow:
    """One complete local calendar day represented by UTC boundaries."""

    date: date
    start: datetime
    end: datetime


@dataclass(frozen=True, slots=True)
class SourceNoticeResult:
    """Summary of one notification pass, useful for progress and tests."""

    created: int = 0
    existing: int = 0
    updated_sources: int = 0
    skipped_unverified: int = 0


@dataclass(frozen=True, slots=True)
class SourceFetchEvidence:
    """Health and exact time coverage for one configured source attempt."""

    status: str
    coverage_started_at: datetime | None
    coverage_ended_at: datetime | None
    # Earliest valid entry observed before the fetcher's ``since`` filter.
    # This distinguishes a feed whose visible history crosses yesterday from
    # one that only exposes today's entries.
    oldest_observed_at: datetime | None = None
    # Raw YYYY-MM-DD values cannot safely be converted to an instant for every
    # user's timezone. Preserve them separately before ``since`` filtering.
    observed_date_only_dates: tuple[str, ...] = ()


def previous_local_day_window(
    now: datetime,
    *,
    timezone_name: str,
) -> LocalDayWindow:
    """Return yesterday's complete calendar window in ``timezone_name``.

    UTC boundaries make comparisons with normalized ``SourceRecord`` timestamps
    unambiguous while retaining the local date users see in the message.
    """

    aware_now = now if now.tzinfo is not None else now.replace(tzinfo=UTC)
    timezone = ZoneInfo(timezone_name)
    local_today = aware_now.astimezone(timezone).date()
    local_yesterday = date.fromordinal(local_today.toordinal() - 1)
    local_start = datetime.combine(local_yesterday, datetime.min.time(), timezone)
    local_end = datetime.combine(local_today, datetime.min.time(), timezone)
    return LocalDayWindow(
        date=local_yesterday,
        start=local_start.astimezone(UTC),
        end=local_end.astimezone(UTC),
    )


def configured_source_evidence(
    fetch_result: FetchResult,
) -> dict[str, SourceFetchEvidence]:
    """Index attempted configured-source outcomes by canonical URL.

    API and saved-search stats have no canonical URL and are intentionally
    ignored. Capped results are explicitly unverifiable: a busy source can fill
    the result limit with today's records and hide all of yesterday's records.
    If defensive duplicate evidence appears, a complete successful attempt wins.
    """

    evidence_by_source: dict[str, SourceFetchEvidence] = {}
    for stat in fetch_result.stats:
        if not stat.canonical_url:
            continue
        key = canonicalize_source_url(stat.canonical_url)
        status = "truncated" if stat.possibly_truncated else stat.status
        evidence = SourceFetchEvidence(
            status=status,
            coverage_started_at=stat.coverage_started_at,
            coverage_ended_at=stat.coverage_ended_at,
            oldest_observed_at=getattr(stat, "oldest_observed_at", None),
            observed_date_only_dates=tuple(
                getattr(stat, "observed_date_only_dates", ()) or ()
            ),
        )
        previous = evidence_by_source.get(key)
        if previous is not None and previous.status in {"ok", "empty"}:
            continue
        evidence_by_source[key] = evidence
    return evidence_by_source


def configured_source_statuses(fetch_result: FetchResult) -> dict[str, str]:
    """Compatibility view of :func:`configured_source_evidence` statuses."""

    return {
        key: evidence.status
        for key, evidence in configured_source_evidence(fetch_result).items()
    }


def _records_by_source(
    records: Iterable[SourceRecord],
) -> dict[str, list[SourceRecord]]:
    indexed: dict[str, list[SourceRecord]] = {}
    for record in records:
        raw_key = record.metadata.get("canonical_source_url")
        if not isinstance(raw_key, str) or not raw_key:
            continue
        key = canonicalize_source_url(raw_key)
        indexed.setdefault(key, []).append(record)
    return indexed


def _source_created_at(row: Mapping[str, Any]) -> datetime | None:
    """Parse a persisted subscription creation instant conservatively."""

    raw = row.get("created_at")
    if not isinstance(raw, str) or not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(UTC)


async def notify_sources_without_updates(
    db_path: Path,
    source_rows: Iterable[Mapping[str, Any]],
    *,
    records: Iterable[SourceRecord],
    attempted_sources: Mapping[str, SourceFetchEvidence],
    now: datetime,
    timezone_name: str,
) -> SourceNoticeResult:
    """Notify subscribers whose successfully fetched source was quiet yesterday.

    The pass is conservative by design:

    * only active rows supplied by ``list_active_user_sources`` participate;
    * subscriptions created today (or with an invalid timestamp) are skipped;
    * the source must have an ``ok``/``empty`` stat in this run;
    * the fetch window must cover all of yesterday;
    * an ``ok`` source's pre-filter history must cross yesterday's start;
    * one dated record is enough to suppress the notice; and
    * ``localdb`` enforces one message per user/source/day via ``dedupe_key``.
    """

    window = previous_local_day_window(now, timezone_name=timezone_name)
    rows = list(source_rows)
    records_by_source = _records_by_source(records)
    created = existing = updated = skipped = 0
    drafts: list[localdb.SystemNotificationDraft] = []
    for row in rows:
        subscription_created_at = _source_created_at(row)
        if (
            subscription_created_at is None
            or subscription_created_at >= window.end
        ):
            # Do not retroactively report yesterday to someone who subscribed
            # today. Missing/legacy timestamps are unverifiable and therefore
            # skipped rather than guessed.
            skipped += 1
            continue
        key = canonicalize_source_url(
            str(row.get("canonical_url") or row.get("url") or "")
        )
        evidence = attempted_sources.get(key)
        if evidence is None or evidence.status not in {"ok", "empty"}:
            skipped += 1
            continue
        if (
            evidence.coverage_started_at is None
            or evidence.coverage_ended_at is None
        ):
            skipped += 1
            continue
        coverage_start = (
            evidence.coverage_started_at
            if evidence.coverage_started_at.tzinfo is not None
            else evidence.coverage_started_at.replace(tzinfo=UTC)
        ).astimezone(UTC)
        coverage_end = (
            evidence.coverage_ended_at
            if evidence.coverage_ended_at.tzinfo is not None
            else evidence.coverage_ended_at.replace(tzinfo=UTC)
        ).astimezone(UTC)
        if coverage_start > window.start or coverage_end < window.end:
            # The request must cover both boundaries. In particular, a source
            # fetched before local midnight cannot establish that the newly
            # completed day stayed quiet through its end.
            skipped += 1
            continue
        if window.date.isoformat() in evidence.observed_date_only_dates:
            # A raw date-only value represents the publisher's calendar date,
            # not UTC midnight. Comparing that synthetic instant would shift
            # it to the prior day in negative-offset timezones, and the record
            # may already have been removed by the ``since`` filter.
            updated += 1
            continue
        source_records = records_by_source.get(key, [])
        if any(
            "published_calendar_date" not in record.metadata
            and window.start <= record.published_at.astimezone(UTC) < window.end
            for record in source_records
        ):
            updated += 1
            continue
        oldest_observed_at = evidence.oldest_observed_at
        if evidence.status == "ok" and (
            oldest_observed_at is None
            or (
                oldest_observed_at
                if oldest_observed_at.tzinfo is not None
                else oldest_observed_at.replace(tzinfo=UTC)
            ).astimezone(UTC)
            >= window.start
        ):
            # ``ok`` means the parser returned at least one visible record, but
            # a feed containing only today's records cannot prove that older
            # entries (including yesterday) were not omitted by its own
            # bounded history. The fetcher's pre-filter oldest timestamp must
            # cross the start of yesterday. ``empty`` is different: it is the
            # fetcher's positive result that a valid parse had no rows.
            skipped += 1
            continue

        user_id = int(row["user_id"])
        canonical_source_id = int(row.get("source_id") or row["id"])
        source_name = str(row.get("name") or key)
        day = window.date.isoformat()
        drafts.append(
            localdb.SystemNotificationDraft(
                user_id=user_id,
                type="source_no_update",
                title="订阅源昨日无更新",
                content=f"你关注的订阅源「{source_name}」在 {day} 没有发现新内容。",
                dedupe_key=f"source_no_update:{day}:{canonical_source_id}",
                metadata={
                    "reportDate": day,
                    "sourceId": canonical_source_id,
                    "sourceName": source_name,
                    "sourceUrl": key,
                    "timezone": timezone_name,
                },
            )
        )

    try:
        write_results = await localdb.add_system_notifications(db_path, drafts)
    except Exception as exc:  # noqa: BLE001 - inbox delivery must not block a run
        if drafts:
            logger.warning(
                "source no-update notification batch failed for %s recipients: %s",
                len(drafts),
                type(exc).__name__,
            )
            skipped += len(drafts)
    else:
        for draft, write_result in zip(drafts, write_results, strict=True):
            if write_result.row is None:
                logger.info(
                    "source no-update recipient disappeared before delivery: %s",
                    draft.user_id,
                )
                skipped += 1
            elif write_result.created:
                created += 1
            else:
                existing += 1

    return SourceNoticeResult(
        created=created,
        existing=existing,
        updated_sources=updated,
        skipped_unverified=skipped,
    )
