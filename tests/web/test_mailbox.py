from __future__ import annotations

import asyncio
import sqlite3
import threading

import httpx
import pytest

from autonews.web import admin
from autonews.db import localdb
from autonews.core.settings import load_project_settings
from autonews.web.webapi import COOKIE_NAME, create_app


ADMIN_TOKEN = "mailbox-admin-secret-0123456789abcdef"


async def test_notification_schema_migration_preserves_comment_replies(tmp_path):
    db_path = tmp_path / "web.sqlite3"
    with sqlite3.connect(db_path) as db:
        db.executescript(
            """
            CREATE TABLE notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                type TEXT NOT NULL CHECK(type IN ('comment_reply')),
                item_id TEXT NOT NULL,
                comment_id INTEGER NOT NULL,
                actor_nickname TEXT NOT NULL,
                excerpt TEXT NOT NULL,
                created_at TEXT NOT NULL,
                read_at TEXT
            );
            INSERT INTO notifications (
                user_id, type, item_id, comment_id, actor_nickname,
                excerpt, created_at, read_at
            ) VALUES (
                7, 'comment_reply', 'paper-1', 11, 'legacy-user',
                '老回复', '2026-07-20T00:00:00+00:00',
                '2026-07-21T00:00:00+00:00'
            );
            """
        )

    await localdb.init_web_db(db_path)
    await localdb.init_web_db(db_path)

    rows, unread = await localdb.list_notifications(db_path, 7)
    assert unread == 0
    assert len(rows) == 1
    assert rows[0]["type"] == "comment_reply"
    assert rows[0]["title"] == "收到新回复"
    assert rows[0]["content"] == "老回复"
    assert rows[0]["excerpt"] == "老回复"
    assert rows[0]["metadata"] == {}

    with sqlite3.connect(db_path) as db:
        schema = db.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='notifications'"
        ).fetchone()[0]
        indexes = {
            row[1] for row in db.execute("PRAGMA index_list(notifications)")
        }
    assert "source_no_update" in schema
    assert "board_reply" in schema
    assert "notifications_user_dedupe_idx" in indexes


async def test_notification_schema_migration_preserves_modern_system_rows(tmp_path):
    db_path = tmp_path / "modern-inbox.sqlite3"
    with sqlite3.connect(db_path) as db:
        db.executescript(
            """
            CREATE TABLE notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                type TEXT NOT NULL CHECK(type IN (
                    'comment_reply', 'announcement', 'source_no_update'
                )),
                title TEXT NOT NULL DEFAULT '',
                content TEXT NOT NULL DEFAULT '',
                item_id TEXT,
                comment_id INTEGER,
                actor_nickname TEXT,
                excerpt TEXT,
                metadata_json TEXT NOT NULL DEFAULT '{}',
                dedupe_key TEXT,
                broadcast_id TEXT,
                created_at TEXT NOT NULL,
                read_at TEXT
            );
            INSERT INTO notifications (
                user_id, type, title, content, metadata_json, dedupe_key,
                created_at
            ) VALUES (
                7, 'source_no_update', '订阅提醒', '昨日无更新',
                '{"sourceId":3}', 'source:3', '2026-07-20T00:00:00+00:00'
            );
            INSERT INTO notifications (
                user_id, type, title, content, metadata_json, broadcast_id,
                created_at, read_at
            ) VALUES (
                7, 'announcement', '系统公告', '维护通知', '{"severity":"info"}',
                'broadcast-1', '2026-07-21T00:00:00+00:00',
                '2026-07-22T00:00:00+00:00'
            );
            """
        )

    await localdb.init_web_db(db_path)
    await localdb.init_web_db(db_path)

    rows, unread = await localdb.list_notifications(db_path, 7)
    assert unread == 1
    assert [row["type"] for row in rows] == ["announcement", "source_no_update"]
    assert rows[0]["metadata"] == {"severity": "info"}
    assert rows[0]["broadcast_id"] == "broadcast-1"
    assert rows[1]["metadata"] == {"sourceId": 3}
    assert rows[1]["dedupe_key"] == "source:3"
    with sqlite3.connect(db_path) as db:
        schema = db.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='notifications'"
        ).fetchone()[0]
    assert "board_reply" in schema


async def test_notification_schema_detection_runs_inside_write_lock(
    tmp_path, monkeypatch
):
    db_path = tmp_path / "locked-migration.sqlite3"
    with sqlite3.connect(db_path) as db:
        db.execute(
            """
            CREATE TABLE notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                type TEXT NOT NULL CHECK(type IN ('comment_reply')),
                item_id TEXT NOT NULL,
                comment_id INTEGER NOT NULL,
                actor_nickname TEXT NOT NULL,
                excerpt TEXT NOT NULL,
                created_at TEXT NOT NULL,
                read_at TEXT
            )
            """
        )

    original = localdb._ensure_notification_schema_locked
    observed_transaction_states: list[bool] = []

    async def checked_under_lock(connection):
        observed_transaction_states.append(connection.in_transaction)
        await original(connection)

    monkeypatch.setattr(
        localdb, "_ensure_notification_schema_locked", checked_under_lock
    )
    await localdb.init_web_db(db_path)

    # Separate processes only synchronize through SQLite, so the schema must
    # be re-read after BEGIN IMMEDIATE rather than relying on a stale pre-lock
    # observation protected only by the process-local asyncio lock.
    assert observed_transaction_states == [True]
    with sqlite3.connect(db_path) as db:
        schema = db.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='notifications'"
        ).fetchone()[0]
    assert "source_no_update" in schema
    assert "board_reply" in schema


async def test_legacy_notification_migration_is_safe_across_event_loops(tmp_path):
    db_path = tmp_path / "cross-process-shape.sqlite3"
    with sqlite3.connect(db_path) as db:
        db.executescript(
            """
            CREATE TABLE notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                type TEXT NOT NULL CHECK(type IN ('comment_reply')),
                item_id TEXT NOT NULL,
                comment_id INTEGER NOT NULL,
                actor_nickname TEXT NOT NULL,
                excerpt TEXT NOT NULL,
                created_at TEXT NOT NULL,
                read_at TEXT
            );
            INSERT INTO notifications (
                user_id, type, item_id, comment_id, actor_nickname,
                excerpt, created_at
            ) VALUES (
                1, 'comment_reply', 'paper-1', 1, 'legacy-user',
                'legacy reply', '2026-07-20T00:00:00+00:00'
            );
            """
        )

    barrier = threading.Barrier(2)

    def initialize_from_independent_loop() -> None:
        barrier.wait(timeout=5)
        asyncio.run(localdb.init_web_db(db_path))

    # Each thread owns a distinct event loop and therefore a distinct
    # process-local init lock, matching the SQLite coordination used by two web
    # workers. Both initializers must finish and preserve the legacy row.
    await asyncio.gather(
        asyncio.to_thread(initialize_from_independent_loop),
        asyncio.to_thread(initialize_from_independent_loop),
    )

    rows, unread = await localdb.list_notifications(db_path, 1)
    assert unread == 1
    assert len(rows) == 1
    assert rows[0]["content"] == "legacy reply"


async def test_system_notifications_are_concurrently_idempotent_and_isolated(tmp_path):
    db_path = tmp_path / "web.sqlite3"
    alice = await localdb.create_user(db_path, "mail-alice", token="alice-token")
    bob = await localdb.create_user(db_path, "mail-bob", token="bob-token")
    kwargs = {
        "type": "source_no_update",
        "title": "订阅源昨日无更新",
        "content": "你关注的订阅源 A 昨日没有新内容。",
        "dedupe_key": "source_no_update:2026-07-29:source-1",
        "metadata": {"reportDate": "2026-07-29", "sourceId": 1},
    }

    results = await asyncio.gather(
        *(localdb.add_system_notification(db_path, alice["id"], **kwargs) for _ in range(8))
    )
    assert sum(created for _, created in results) == 1
    assert len({row["id"] for row, _ in results}) == 1
    assert results[0][0]["metadata"] == {
        "reportDate": "2026-07-29",
        "sourceId": 1,
    }

    # The same stable key is scoped per user, not globally.
    _, bob_created = await localdb.add_system_notification(
        db_path, bob["id"], **kwargs
    )
    assert bob_created is True
    alice_rows, alice_unread = await localdb.list_notifications(db_path, alice["id"])
    bob_rows, bob_unread = await localdb.list_notifications(db_path, bob["id"])
    assert len(alice_rows) == alice_unread == 1
    assert len(bob_rows) == bob_unread == 1

    with pytest.raises(ValueError, match="unsupported"):
        await localdb.add_system_notification(
            db_path,
            alice["id"],
            **{**kwargs, "type": "comment_reply"},
        )
    with pytest.raises(ValueError, match="recipient not found"):
        await localdb.add_system_notification(db_path, 999_999, **kwargs)


async def test_system_notification_batch_uses_one_init_and_isolates_missing_users(
    tmp_path, monkeypatch
):
    db_path = tmp_path / "batch.sqlite3"
    alice = await localdb.create_user(db_path, "batch-alice", token="alice-token")
    bob = await localdb.create_user(db_path, "batch-bob", token="bob-token")
    original_init = localdb.init_web_db
    init_calls = 0

    async def counted_init(path):
        nonlocal init_calls
        init_calls += 1
        await original_init(path)

    monkeypatch.setattr(localdb, "init_web_db", counted_init)

    alice_draft = localdb.SystemNotificationDraft(
        user_id=alice["id"],
        type="source_no_update",
        title="Alice quiet source",
        content="No updates yesterday.",
        dedupe_key="source_no_update:2026-07-29:1",
    )
    missing_draft = localdb.SystemNotificationDraft(
        user_id=999_999,
        type="source_no_update",
        title="Missing recipient",
        content="This must not create an orphan.",
        dedupe_key="source_no_update:2026-07-29:2",
    )
    bob_draft = localdb.SystemNotificationDraft(
        user_id=bob["id"],
        type="source_no_update",
        title="Bob quiet source",
        content="No updates yesterday.",
        dedupe_key="source_no_update:2026-07-29:3",
    )

    results = await localdb.add_system_notifications(
        db_path,
        [alice_draft, missing_draft, bob_draft, alice_draft],
    )

    # One batch performs exactly one schema initialization; duplicate input is
    # idempotent inside the same transaction and a missing user does not abort
    # valid recipients on either side of it.
    assert init_calls == 1
    assert [result.created for result in results] == [True, False, True, False]
    assert results[1].row is None
    assert results[0].row is not None
    assert results[3].row is not None
    assert results[0].row["id"] == results[3].row["id"]
    assert len((await localdb.list_notifications(db_path, alice["id"]))[0]) == 1
    assert len((await localdb.list_notifications(db_path, bob["id"]))[0]) == 1

    retried = await localdb.add_system_notifications(
        db_path, [alice_draft, missing_draft, bob_draft]
    )
    assert init_calls == 2  # one initialization per batch, never per draft
    assert [result.created for result in retried] == [False, False, False]
    assert retried[1].row is None


async def test_notification_page_and_unread_count_share_one_wal_snapshot(
    tmp_path, monkeypatch
):
    db_path = tmp_path / "notification-snapshot.sqlite3"
    user = await localdb.create_user(db_path, "snapshot-user", token="snapshot-token")
    for source_id in (1, 2):
        await localdb.add_system_notification(
            db_path,
            user["id"],
            type="source_no_update",
            title="Quiet source",
            content=f"Source {source_id} had no updates.",
            dedupe_key=f"source_no_update:2026-07-29:{source_id}",
        )

    original_count = localdb._count_unread_notifications
    concurrent_write_done = False

    async def mark_all_between_the_two_selects(connection, user_id):
        nonlocal concurrent_write_done
        if not concurrent_write_done:
            assert connection.in_transaction
            concurrent_write_done = True
            # WAL permits this separate writer to commit while the list reader
            # retains its earlier snapshot.
            await localdb.mark_notifications_read(db_path, user_id)
        return await original_count(connection, user_id)

    monkeypatch.setattr(
        localdb, "_count_unread_notifications", mark_all_between_the_two_selects
    )
    rows, unread = await localdb.list_notifications(db_path, user["id"])

    assert concurrent_write_done is True
    assert unread == 2
    assert all(row["read_at"] is None for row in rows)
    # A new snapshot observes the concurrent mark-all commit.
    assert await localdb.count_unread_notifications(db_path, user["id"]) == 0


async def test_broadcast_announcement_delivers_to_every_current_user(tmp_path):
    db_path = tmp_path / "web.sqlite3"
    alice = await localdb.create_user(db_path, "broadcast-alice", token="alice-token")
    bob = await localdb.create_user(db_path, "broadcast-bob", token="bob-token")
    await localdb.set_user_admin(db_path, bob["id"], is_admin=True)

    result = await localdb.broadcast_announcement(
        db_path,
        title="系统维护公告",
        content="今晚 22:00 将进行维护。",
        metadata={"severity": "info"},
    )
    assert len(result["broadcast_id"]) == 32
    assert result["recipient_count"] == 2

    for user in (alice, bob):
        rows, unread = await localdb.list_notifications(db_path, user["id"])
        assert unread == 1
        assert rows[0]["type"] == "announcement"
        assert rows[0]["title"] == "系统维护公告"
        assert rows[0]["content"] == "今晚 22:00 将进行维护。"
        assert rows[0]["metadata"] == {"severity": "info"}
        assert rows[0]["broadcast_id"] == result["broadcast_id"]

    # A later registration is not retroactively included in "all current users".
    carol = await localdb.create_user(db_path, "broadcast-carol", token="carol-token")
    rows, unread = await localdb.list_notifications(db_path, carol["id"])
    assert rows == []
    assert unread == 0


async def test_mailbox_api_admin_broadcast_pagination_and_read_isolation(project_root):
    settings = load_project_settings(project_root, require_openai_key=False).model_copy(
        update={"admin_token": ADMIN_TOKEN}
    )
    db_path = settings.local_web_db_path
    alice = await localdb.create_user(db_path, "api-mail-alice", token="alice-token")
    bob = await localdb.create_user(db_path, "api-mail-bob", token="bob-token")
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)

    async with (
        httpx.AsyncClient(transport=transport, base_url="http://testserver") as alice_client,
        httpx.AsyncClient(transport=transport, base_url="http://testserver") as bob_client,
        httpx.AsyncClient(transport=transport, base_url="http://testserver") as admin_client,
        httpx.AsyncClient(transport=transport, base_url="http://testserver") as anonymous,
    ):
        alice_client.cookies.set(COOKIE_NAME, alice["token"])
        bob_client.cookies.set(COOKIE_NAME, bob["token"])

        denied = await alice_client.post(
            "/api/admin/notifications/broadcast",
            json={"title": "公告", "content": "正文"},
        )
        assert denied.status_code == 401
        # Authentication is deliberately evaluated before body validation.
        assert (await anonymous.post(
            "/api/admin/notifications/broadcast", json={}
        )).status_code == 401
        assert (await admin_client.post(
            "/api/admin/session", json={"token": ADMIN_TOKEN}
        )).status_code == 200

        for number in range(3):
            response = await admin_client.post(
                "/api/admin/notifications/broadcast",
                json={"title": f"公告 {number}", "content": f"内容 {number}"},
            )
            assert response.status_code == 200
            assert response.json()["recipientCount"] == 2
            assert len(response.json()["broadcastId"]) == 32

        first = await alice_client.get("/api/notifications", params={"limit": 2})
        assert first.status_code == 200
        first_data = first.json()
        assert first_data["unreadCount"] == 3
        assert [row["title"] for row in first_data["notifications"]] == [
            "公告 2",
            "公告 1",
        ]
        assert all(row["type"] == "announcement" for row in first_data["notifications"])
        assert all(row["metadata"] == {} for row in first_data["notifications"])
        assert first_data["nextCursor"]

        second = await alice_client.get(
            "/api/notifications",
            params={"limit": 2, "cursor": first_data["nextCursor"]},
        )
        assert [row["title"] for row in second.json()["notifications"]] == ["公告 0"]
        assert second.json()["nextCursor"] is None
        assert (await alice_client.get(
            "/api/notifications/unread-count"
        )).json() == {"unreadCount": 3}

        bob_box = (await bob_client.get("/api/notifications")).json()
        bob_message_id = bob_box["notifications"][0]["id"]
        # A user cannot mark another user's globally unique notification id.
        assert (await alice_client.post(
            "/api/notifications/read", json={"ids": [bob_message_id]}
        )).json() == {"ok": True}
        assert (await alice_client.get(
            "/api/notifications/unread-count"
        )).json() == {"unreadCount": 3}
        assert (await bob_client.get(
            "/api/notifications/unread-count"
        )).json() == {"unreadCount": 3}

        own_id = first_data["notifications"][0]["id"]
        assert (await alice_client.post(
            "/api/notifications/read", json={"ids": [own_id, own_id]}
        )).json() == {"ok": True}
        assert (await alice_client.get(
            "/api/notifications/unread-count"
        )).json() == {"unreadCount": 2}
        assert (await alice_client.post(
            "/api/notifications/read", json={}
        )).json() == {"ok": True}
        assert (await alice_client.get(
            "/api/notifications/unread-count"
        )).json() == {"unreadCount": 0}

        assert (await alice_client.get(
            "/api/notifications", params={"cursor": "not-a-cursor"}
        )).status_code == 400
        assert (await alice_client.post(
            "/api/notifications/read", json={"ids": [0]}
        )).status_code == 422
        assert (await admin_client.post(
            "/api/admin/notifications/broadcast",
            json={"title": "   ", "content": "x"},
        )).status_code == 422
        assert (await anonymous.get("/api/notifications")).status_code == 401
        assert (await anonymous.get(
            "/api/notifications/unread-count"
        )).status_code == 401


async def test_broadcast_endpoint_is_hidden_when_admin_panel_disabled(project_root):
    settings = load_project_settings(project_root, require_openai_key=False)
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as client:
        for body in (
            {"title": "公告", "content": "正文"},
            {},
            {"title": "   ", "content": ""},
        ):
            response = await client.post(
                "/api/admin/notifications/broadcast",
                json=body,
            )
            assert response.status_code == 404
