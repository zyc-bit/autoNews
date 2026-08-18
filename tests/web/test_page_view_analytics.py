from __future__ import annotations

import asyncio
import sqlite3
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest

from autonews.db import localdb
from autonews.core.settings import load_project_settings
from autonews.web.webapi import (
    ANALYTICS_SESSION_COOKIE_NAME,
    ANALYTICS_VISITOR_COOKIE_NAME,
    create_app,
)


ADMIN_TOKEN = "analytics-admin-token-0123456789"
USER_PASSWORD = "analytics-user-password"


@pytest.fixture()
def settings(project_root):
    base = load_project_settings(project_root, require_openai_key=False)
    return base.model_copy(
        update={
            "admin_token": ADMIN_TOKEN,
            "analytics_timezone": "Asia/Shanghai",
        }
    )


@pytest.fixture()
def app(settings):
    return create_app(settings)


@pytest.fixture()
async def make_client(app):
    clients: list[httpx.AsyncClient] = []

    async def factory() -> httpx.AsyncClient:
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        )
        clients.append(client)
        return client

    yield factory
    for client in clients:
        await client.aclose()


async def _login(client: httpx.AsyncClient, nickname: str) -> None:
    response = await client.post(
        "/api/users",
        json={
            "nickname": nickname,
            "password": USER_PASSWORD,
            "passwordConfirmation": USER_PASSWORD,
        },
    )
    assert response.status_code == 200


async def _page_view(
    client: httpx.AsyncClient, event_id: str, path: str
) -> httpx.Response:
    return await client.post(
        "/api/analytics/page-view",
        json={"eventId": event_id, "path": path},
    )


async def test_page_view_endpoint_is_anonymous_idempotent_and_path_safe(
    make_client, settings
):
    client = await make_client()
    response = await _page_view(client, "anon-event-0001", "/profile?tab=visits#today")
    assert response.status_code == 200
    assert response.json() == {"ok": True, "recorded": True}

    visitor_token = client.cookies.get(ANALYTICS_VISITOR_COOKIE_NAME)
    session_token = client.cookies.get(ANALYTICS_SESSION_COOKIE_NAME)
    assert visitor_token and session_token
    set_cookies = response.headers.get_list("set-cookie")
    assert all("HttpOnly" in header and "SameSite=lax" in header for header in set_cookies)
    assert any("Max-Age=31536000" in header for header in set_cookies)
    assert any("Max-Age=1800" in header for header in set_cookies)

    # Simulate a response/Set-Cookie getting lost: retrying from an empty jar
    # derives the same identity from eventId and cannot split one person into
    # two UVs, move the row, or inflate PV.
    retry_client = await make_client()
    duplicate = await _page_view(retry_client, "anon-event-0001", "/board")
    assert duplicate.json() == {"ok": True, "recorded": False}
    assert retry_client.cookies.get(ANALYTICS_VISITOR_COOKIE_NAME) == visitor_token
    assert retry_client.cookies.get(ANALYTICS_SESSION_COOKIE_NAME) == session_token
    ignored_admin = await _page_view(client, "anon-event-0002", "/ADMIN/users")
    assert ignored_admin.json() == {"ok": True, "recorded": False}
    invalid = await _page_view(client, "anon-event-0003", "https://evil.example/")
    assert invalid.status_code == 422

    with sqlite3.connect(settings.local_web_db_path) as db:
        row = db.execute(
            """
            SELECT event_id, user_id, visitor_hash, session_hash, path,
                   created_at, analytics_date
            FROM page_view_events
            """
        ).fetchone()
        count = db.execute("SELECT COUNT(*) FROM page_view_events").fetchone()[0]
    assert count == 1
    assert row[0:2] == ("anon-event-0001", None)
    assert len(row[2]) == len(row[3]) == 64
    assert visitor_token not in row and session_token not in row
    assert row[4] == "/profile"
    assert row[5].endswith("+00:00")
    assert row[6] == datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()


async def test_login_attributes_current_session_and_admin_aggregates_visits(
    make_client, settings
):
    registered = await make_client()
    anonymous = await make_client()

    assert (await _page_view(registered, "reg-before-0001", "/")).is_success
    assert (await _page_view(registered, "reg-before-0002", "/profile")).is_success
    await _login(registered, "贺泽宇")
    assert (await _page_view(registered, "reg-after-0003", "/profile")).is_success

    assert (await _page_view(anonymous, "anon-view-0001", "/")).is_success
    # Expiring only the session cookie retains one visitor but begins a new session.
    anonymous.cookies.delete(ANALYTICS_SESSION_COOKIE_NAME)
    assert (await _page_view(anonymous, "anon-view-0002", "/board")).is_success

    admin_login = await registered.post(
        "/api/admin/session", json={"token": ADMIN_TOKEN}
    )
    assert admin_login.status_code == 200
    overview = (await registered.get("/api/admin/overview")).json()
    assert overview["site"]["analyticsTimezone"] == "Asia/Shanghai"
    expected_totals = {
        "pageViews30d": 5,
        "uniqueVisitors30d": 2,
        "sessions30d": 3,
        "registeredVisitors30d": 1,
        "anonymousVisitors30d": 1,
    }
    assert {
        key: overview["totals"][key] for key in expected_totals
    } == expected_totals
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
    activity = {row["date"]: row for row in overview["activity"]}
    expected_activity = {
        "pageViews": 5,
        "uniqueVisitors": 2,
        "sessions": 3,
        "registeredVisitors": 1,
        "anonymousVisitors": 1,
    }
    assert {key: activity[today][key] for key in expected_activity} == expected_activity
    top_pages = {row["path"]: row for row in overview["topPages30d"]}
    assert top_pages["/profile"]["pageViews"] == 2
    assert top_pages["/"]["pageViews"] == 2
    assert top_pages["/board"]["sessions"] == 1

    users = (await registered.get("/api/admin/users")).json()["users"]
    user = next(row for row in users if row["nickname"] == "贺泽宇")
    assert user["pageViewCount30d"] == 3
    assert user["sessionCount30d"] == 1
    assert user["visitActiveDays30d"] == 1
    assert user["lastVisitedAt"] is not None
    assert user["lastVisitAgeHours"] is not None
    assert user["topPaths30d"][0] == {"path": "/profile", "pageViews": 2}
    # Access and interaction are intentionally independent contracts.
    assert user["lastActiveAt"] is None

    detail = (await registered.get(f"/api/admin/users/{user['id']}")).json()
    assert detail["firstVisitedAt"] is not None
    assert detail["lastVisitedAt"] == user["lastVisitedAt"]
    assert detail["topPath"] == {"path": "/profile", "pageViews": 2}
    assert detail["visitHistory"] == [
        {"date": today, "pageViews": 3, "sessions": 1}
    ]

    with sqlite3.connect(settings.local_web_db_path) as db:
        attributed = db.execute(
            """
            SELECT COUNT(*) FROM page_view_events
            WHERE user_id = ?
            """,
            (user["id"],),
        ).fetchone()[0]
    assert attributed == 3


async def test_local_calendar_boundary_applies_to_visits_and_engagement(settings):
    db_path = settings.local_web_db_path
    await localdb.init_web_db(db_path)
    user = await localdb.create_user(db_path, "边界用户", token="boundary-token")
    zone = ZoneInfo(settings.analytics_timezone)
    local_midnight = datetime.now(zone).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    before = (local_midnight - timedelta(microseconds=1)).astimezone(UTC).isoformat()
    after = local_midnight.astimezone(UTC).isoformat()
    previous_day = (local_midnight.date() - timedelta(days=1)).isoformat()
    current_day = local_midnight.date().isoformat()

    await localdb.record_page_view(
        db_path,
        event_id="boundary-page-previous",
        user_id=user["id"],
        visitor_hash="v" * 64,
        session_hash="s" * 64,
        path="/",
        analytics_timezone=settings.analytics_timezone,
        created_at=before,
    )
    await localdb.record_page_view(
        db_path,
        event_id="boundary-page-current",
        user_id=user["id"],
        visitor_hash="v" * 64,
        session_hash="s" * 64,
        path="/",
        analytics_timezone=settings.analytics_timezone,
        created_at=after,
    )
    with sqlite3.connect(db_path) as db:
        for timestamp, suffix in ((before, "previous"), (after, "current")):
            db.execute(
                "INSERT INTO feedback (user_id,item_id,signal,created_at)"
                " VALUES (?,?,?,?)",
                (user["id"], f"feedback-{suffix}", "like", timestamp),
            )
            db.execute(
                "INSERT INTO interaction_events"
                " (user_id,item_id,event_type,created_at) VALUES (?,?,?,?)",
                (user["id"], f"event-{suffix}", "expand", timestamp),
            )
            db.execute(
                "INSERT INTO comments (user_id,item_id,body,created_at)"
                " VALUES (?,?,?,?)",
                (user["id"], f"comment-{suffix}", suffix, timestamp),
            )
        db.commit()

    activity = await localdb.admin_daily_activity(
        db_path, days=2, analytics_timezone=settings.analytics_timezone
    )
    by_day = {row["date"]: row for row in activity}
    for day in (previous_day, current_day):
        assert by_day[day]["page_views"] == 1
        assert by_day[day]["feedback"] == 1
        assert by_day[day]["expands"] == 1
        assert by_day[day]["comments"] == 1
        assert by_day[day]["active_users"] == 1


async def test_daily_interaction_users_include_comment_and_favorite_only(settings):
    db_path = settings.local_web_db_path
    await localdb.init_web_db(db_path)
    commenter = await localdb.create_user(db_path, "评论用户", token="comment-token")
    collector = await localdb.create_user(db_path, "收藏用户", token="favorite-token")
    now = datetime.now(UTC).isoformat()
    with sqlite3.connect(db_path) as db:
        db.execute(
            "INSERT INTO comments (user_id,item_id,body,created_at) VALUES (?,?,?,?)",
            (commenter["id"], "comment-only", "comment", now),
        )
        db.execute(
            "INSERT INTO favorites (user_id,item_id,created_at) VALUES (?,?,?)",
            (collector["id"], "favorite-only", now),
        )
        db.commit()

    activity = await localdb.admin_daily_activity(
        db_path, days=1, analytics_timezone=settings.analytics_timezone
    )
    assert activity[0]["comments"] == 1
    assert activity[0]["active_users"] == 2


async def test_page_view_retention_and_user_deletion(settings):
    db_path = settings.local_web_db_path
    await localdb.init_web_db(db_path)
    user = await localdb.create_user(db_path, "保留用户", token="retention-token")
    reference = datetime.now(UTC).replace(microsecond=0)
    await localdb.record_page_view(
        db_path,
        event_id="retention-expired",
        user_id=user["id"],
        visitor_hash="a" * 64,
        session_hash="b" * 64,
        path="/old",
        analytics_timezone=settings.analytics_timezone,
        created_at=(reference - timedelta(days=91)).isoformat(),
    )
    await localdb.record_page_view(
        db_path,
        event_id="retention-boundary",
        user_id=user["id"],
        visitor_hash="a" * 64,
        session_hash="b" * 64,
        path="/kept",
        analytics_timezone=settings.analytics_timezone,
        created_at=(reference - timedelta(days=90)).isoformat(),
    )
    await localdb.record_page_view(
        db_path,
        event_id="retention-anonymous",
        user_id=None,
        visitor_hash="c" * 64,
        session_hash="d" * 64,
        path="/anonymous",
        analytics_timezone=settings.analytics_timezone,
        created_at=reference.isoformat(),
    )

    cleanup = await localdb.cleanup_stale_content(db_path, as_of=reference)
    assert cleanup.page_view_events_deleted == 1
    assert await localdb.delete_user(db_path, user["id"]) is True
    with sqlite3.connect(db_path) as db:
        rows = db.execute(
            "SELECT event_id,user_id FROM page_view_events ORDER BY event_id"
        ).fetchall()
    assert rows == [("retention-anonymous", None)]


async def test_timezone_change_rebuckets_existing_events_once(settings):
    db_path = settings.local_web_db_path
    await localdb.init_web_db(db_path)
    assert (
        await localdb.ensure_page_view_analytics_timezone(db_path, "Asia/Shanghai")
        is True
    )
    await localdb.record_page_view(
        db_path,
        event_id="timezone-rebucket-event",
        user_id=None,
        visitor_hash="e" * 64,
        session_hash="f" * 64,
        path="/",
        analytics_timezone="Asia/Shanghai",
        created_at="2026-08-11T02:00:00+00:00",
    )
    with sqlite3.connect(db_path) as db:
        # A sentinel makes the unchanged fast path observable: it must not scan
        # or rewrite page_view_events when the metadata timezone already matches.
        db.execute(
            "UPDATE page_view_events SET analytics_date = 'sentinel'"
            " WHERE event_id = 'timezone-rebucket-event'"
        )
        db.commit()
        metadata_before = db.execute(
            "SELECT value,updated_at FROM app_metadata WHERE key = ?",
            (localdb.PAGE_VIEW_ANALYTICS_TIMEZONE_META_KEY,),
        ).fetchone()

    assert (
        await localdb.ensure_page_view_analytics_timezone(db_path, "Asia/Shanghai")
        is False
    )
    with sqlite3.connect(db_path) as db:
        assert db.execute(
            "SELECT analytics_date FROM page_view_events"
            " WHERE event_id = 'timezone-rebucket-event'"
        ).fetchone()[0] == "sentinel"
        assert db.execute(
            "SELECT value,updated_at FROM app_metadata WHERE key = ?",
            (localdb.PAGE_VIEW_ANALYTICS_TIMEZONE_META_KEY,),
        ).fetchone() == metadata_before

    # Competing workers serialize on BEGIN IMMEDIATE: exactly one re-buckets,
    # then the waiter observes the new metadata and takes the fast path.
    results = await asyncio.gather(
        localdb.ensure_page_view_analytics_timezone(db_path, "America/New_York"),
        localdb.ensure_page_view_analytics_timezone(db_path, "America/New_York"),
    )
    assert sorted(results) == [False, True]
    with sqlite3.connect(db_path) as db:
        assert db.execute(
            "SELECT analytics_date FROM page_view_events"
            " WHERE event_id = 'timezone-rebucket-event'"
        ).fetchone()[0] == "2026-08-10"
        assert db.execute(
            "SELECT value FROM app_metadata WHERE key = ?",
            (localdb.PAGE_VIEW_ANALYTICS_TIMEZONE_META_KEY,),
        ).fetchone()[0] == "America/New_York"
