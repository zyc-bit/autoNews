from __future__ import annotations

import base64
import sqlite3

import httpx
import pytest

from autonews.web import admin, nickname_policy
from autonews.db import localdb
from autonews.core.settings import load_project_settings
from autonews.web.webapi import COOKIE_NAME, create_app


ADMIN_TOKEN = "admin-user-management-0123456789"
USER_PASSWORD = "managed-user-password"


def _credentials(nickname: str) -> dict[str, str]:
    return {
        "nickname": nickname,
        "password": USER_PASSWORD,
        "passwordConfirmation": USER_PASSWORD,
    }


@pytest.fixture()
def settings(project_root):
    base = load_project_settings(project_root, require_openai_key=False)
    return base.model_copy(update={"admin_token": ADMIN_TOKEN})


@pytest.fixture()
def app(settings):
    return create_app(settings)


def _client(app, ip_address: str = "127.0.0.1") -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, client=(ip_address, 43210))
    return httpx.AsyncClient(transport=transport, base_url="http://testserver")


async def _admin_login(client: httpx.AsyncClient) -> None:
    response = await client.post("/api/admin/session", json={"token": ADMIN_TOKEN})
    assert response.status_code == 200


async def test_login_history_records_every_successful_login_and_uses_peer_ip(app):
    async with (
        _client(app, "198.51.100.17") as first,
        _client(app, "2001:db8::7") as second,
        _client(app) as operator,
    ):
        first_login = await first.post(
            "/api/users",
            json=_credentials("贺泽宇"),
            # Application code must not trust a caller-supplied forwarding
            # header. A trusted reverse proxy is handled by the ASGI server.
            headers={"x-forwarded-for": "203.0.113.99"},
        )
        assert first_login.status_code == 200
        user_id = first_login.json()["user"]["id"]

        # Reusing a nickname is another successful login, even from the same IP.
        assert (
            await first.post("/api/users", json=_credentials("贺泽宇"))
        ).status_code == 200
        assert (
            await second.post("/api/users", json=_credentials("贺泽宇"))
        ).status_code == 200

        await _admin_login(operator)
        response = await operator.get(f"/api/admin/users/{user_id}")

    assert response.status_code == 200
    history = response.json()["loginHistory"]
    assert [row["ipAddress"] for row in history] == [
        "2001:db8::7",
        "198.51.100.17",
        "198.51.100.17",
    ]
    assert all(row["loggedInAt"] for row in history)
    assert [row["id"] for row in history] == sorted(
        (row["id"] for row in history), reverse=True
    )
    assert "203.0.113.99" not in response.text


async def test_login_history_table_is_added_to_an_existing_database(settings):
    db_path = settings.local_web_db_path
    await localdb.init_web_db(db_path)
    user = await localdb.create_user(db_path, "legacy", token="legacy-token")

    # Simulate a database created before login history existed.
    with sqlite3.connect(db_path) as db:
        db.execute("DROP TABLE user_login_history")
        db.commit()

    await localdb.init_web_db(db_path)
    event = await localdb.record_user_login(
        db_path, user["id"], ip_address="192.0.2.24"
    )

    assert event is not None
    assert await localdb.list_user_login_history(db_path, user["id"]) == [event]
    with sqlite3.connect(db_path) as db:
        columns = {
            row[1] for row in db.execute("PRAGMA table_info(user_login_history)")
        }
        indexes = {
            row[1] for row in db.execute("PRAGMA index_list(user_login_history)")
        }
    assert {"id", "user_id", "ip_address", "logged_in_at"} <= columns
    assert "user_login_history_user_idx" in indexes


async def test_admin_delete_requires_auth_and_preserves_disabled_404(
    project_root, settings
):
    enabled = create_app(settings)
    base = load_project_settings(project_root, require_openai_key=False)
    disabled = create_app(base)

    async with _client(enabled) as anonymous, _client(disabled) as hidden:
        response = await anonymous.delete("/api/admin/users/1")
        assert response.status_code == 401
        assert response.json() == {"detail": "admin authentication required"}
        assert (await hidden.delete("/api/admin/users/1")).status_code == 404

        await _admin_login(anonymous)
        missing = await anonymous.delete("/api/admin/users/999999")
        assert missing.status_code == 404
        assert missing.json() == {"detail": "user not found"}


def _seed_all_user_owned_tables(
    db_path, alice_id: int, bob_id: int
) -> tuple[int, int, str]:
    now = "2026-07-29T08:00:00+00:00"
    with sqlite3.connect(db_path) as db:
        db.execute(
            "INSERT INTO items (id, title, url) VALUES (?, ?, ?)",
            ("keep-item", "Keep item", "https://example.org/keep"),
        )
        db.execute(
            "INSERT INTO runs (report_date, run_id) VALUES (?, ?)",
            ("2026-07-29", "keep-run"),
        )
        db.execute(
            "INSERT INTO edition_items (report_date, item_id, rank) VALUES (?, ?, ?)",
            ("2026-07-29", "keep-item", 0),
        )
        db.execute(
            "INSERT INTO feedback (user_id, item_id, signal, created_at)"
            " VALUES (?, ?, 'like', ?)",
            (alice_id, "keep-item", now),
        )
        db.execute(
            "INSERT INTO favorites (user_id, item_id, created_at) VALUES (?, ?, ?)",
            (alice_id, "keep-item", now),
        )

        alice_root = db.execute(
            "INSERT INTO comments (user_id, item_id, body, created_at)"
            " VALUES (?, ?, ?, ?)",
            (alice_id, "keep-item", "alice root", now),
        ).lastrowid
        bob_reply = db.execute(
            "INSERT INTO comments (user_id, item_id, parent_id, body, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (bob_id, "keep-item", alice_root, "bob reply", now),
        ).lastrowid
        alice_reply = db.execute(
            "INSERT INTO comments (user_id, item_id, parent_id, body, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (alice_id, "keep-item", bob_reply, "alice reply", now),
        ).lastrowid
        db.executemany(
            "INSERT INTO notifications"
            " (user_id, type, item_id, comment_id, actor_nickname, excerpt, created_at)"
            " VALUES (?, 'comment_reply', 'keep-item', ?, ?, ?, ?)",
            [
                (alice_id, bob_reply, "马振翔", "incoming", now),
                (bob_id, alice_reply, "贺泽宇", "outgoing", now),
                (bob_id, bob_reply, "马振翔", "unrelated", now),
            ],
        )
        db.execute(
            "INSERT INTO user_topic_weights"
            " (user_id, topic_id, weight, n, updated_at) VALUES (?, ?, ?, ?, ?)",
            (alice_id, "ai4s", 0.2, 1, now),
        )
        source_request_id = db.execute(
            "INSERT INTO source_requests"
            " (user_id, kind, name, duration, status, created_at)"
            " VALUES (?, 'site', 'requested', 'long', 'pending', ?)",
            (alice_id, now),
        ).lastrowid

        shared_source_id = db.execute(
            "INSERT INTO canonical_sources"
            " (canonical_url, fetch_url, name, source_type, language, created_at, updated_at)"
            " VALUES (?, ?, ?, 'rss', 'zh', ?, ?)",
            ("https://shared.example/", "https://shared.example/", "shared", now, now),
        ).lastrowid
        private_source_id = db.execute(
            "INSERT INTO canonical_sources"
            " (canonical_url, fetch_url, name, source_type, language, created_at, updated_at)"
            " VALUES (?, ?, ?, 'rss', 'zh', ?, ?)",
            ("https://private.example/", "https://private.example/", "private", now, now),
        ).lastrowid
        db.executemany(
            "INSERT INTO user_sources"
            " (user_id, source_id, request_id, name, url, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            [
                (
                    alice_id,
                    shared_source_id,
                    source_request_id,
                    "shared",
                    "https://shared.example/",
                    now,
                ),
                (
                    alice_id,
                    private_source_id,
                    None,
                    "private",
                    "https://private.example/",
                    now,
                ),
                (
                    bob_id,
                    shared_source_id,
                    None,
                    "shared",
                    "https://shared.example/",
                    now,
                ),
            ],
        )
        db.execute(
            "INSERT INTO user_interest_subscriptions"
            " (user_id, kind, name, raw_text, query_hash, created_at, updated_at)"
            " VALUES (?, 'topic', 'AI', 'AI', 'alice-ai', ?, ?)",
            (alice_id, now, now),
        )
        db.execute(
            "INSERT INTO user_edition_items"
            " (report_date, user_id, item_id, rank, origin)"
            " VALUES ('2026-07-29', ?, 'keep-item', 0, 'profile')",
            (alice_id,),
        )
        db.execute(
            "INSERT INTO user_editions"
            " (report_date, user_id, base_run_id, is_complete, item_count, generated_at)"
            " VALUES ('2026-07-29', ?, 'keep-run', 1, 1, ?)",
            (alice_id, now),
        )
        # 头像：两人各一张，让下面「每个含 user_id 的表删号后 0 残留」的断言
        # 真的作用在 user_avatars 上，同时证明只删被删账号那一张。
        db.executemany(
            "INSERT INTO user_avatars"
            " (user_id, content_type, byte_size, version, data, updated_at)"
            " VALUES (?, 'image/png', ?, ?, ?, ?)",
            [
                (alice_id, 8, "alice-avatar", b"\x89PNG\r\n\x1a\n", now),
                (bob_id, 8, "bob-avatar", b"\x89PNG\r\n\x1a\n", now),
            ],
        )
        db.execute(
            "UPDATE users SET avatar_version = 'alice-avatar' WHERE id = ?",
            (alice_id,),
        )
        db.execute(
            "UPDATE users SET avatar_version = 'bob-avatar' WHERE id = ?", (bob_id,)
        )
        db.commit()
    return alice_root, bob_reply, "https://private.example/"


async def test_admin_delete_atomically_cleans_user_data_and_dangling_references(
    app, settings
):
    async with (
        _client(app, "198.51.100.31") as alice_client,
        _client(app, "198.51.100.32") as bob_client,
        _client(app) as operator,
    ):
        alice_response = await alice_client.post(
            "/api/users", json=_credentials("贺泽宇")
        )
        bob_response = await bob_client.post(
            "/api/users", json=_credentials("马振翔")
        )
        alice_id = alice_response.json()["user"]["id"]
        bob_id = bob_response.json()["user"]["id"]
        old_alice_token = alice_client.cookies[COOKIE_NAME]
        _alice_root, bob_reply, private_url = _seed_all_user_owned_tables(
            settings.local_web_db_path, alice_id, bob_id
        )

        await _admin_login(operator)
        deleted = await operator.delete(f"/api/admin/users/{alice_id}")
        assert deleted.status_code == 200
        assert deleted.json() == {"ok": True}

        # A cookie held by another browser is revoked by removing its token row.
        assert (await alice_client.get("/api/me")).status_code == 401
        assert (await operator.get(f"/api/admin/users/{alice_id}")).status_code == 404

    db_path = settings.local_web_db_path
    with sqlite3.connect(db_path) as db:
        db.row_factory = sqlite3.Row
        table_names = [
            row[0]
            for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
            if not row[0].startswith("sqlite_")
        ]
        for table in table_names:
            columns = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
            if "user_id" in columns:
                remaining = db.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE user_id = ?", (alice_id,)
                ).fetchone()[0]
                assert remaining == 0, f"{table} retained deleted user data"

        assert db.execute(
            "SELECT COUNT(*) FROM users WHERE token = ?", (old_alice_token,)
        ).fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM edition_items").fetchone()[0] == 1

        bob_comment = db.execute(
            "SELECT parent_id FROM comments WHERE id = ?", (bob_reply,)
        ).fetchone()
        assert bob_comment is not None
        assert bob_comment["parent_id"] is None
        assert db.execute("SELECT COUNT(*) FROM notifications").fetchone()[0] == 1
        assert db.execute(
            "SELECT COUNT(*) FROM notifications n"
            " WHERE NOT EXISTS (SELECT 1 FROM comments c WHERE c.id = n.comment_id)"
        ).fetchone()[0] == 0

        canonical_urls = {
            row[0] for row in db.execute("SELECT canonical_url FROM canonical_sources")
        }
        assert canonical_urls == {"https://shared.example/"}
        assert private_url not in canonical_urls
        assert db.execute(
            "SELECT COUNT(*) FROM user_sources WHERE user_id = ?", (bob_id,)
        ).fetchone()[0] == 1
        # 幸存账号的头像不受影响
        assert db.execute(
            "SELECT version FROM user_avatars WHERE user_id = ?", (bob_id,)
        ).fetchone()["version"] == "bob-avatar"

    # The nickname becomes available again, but it is a new account and audit trail.
    async with _client(app, "203.0.113.44") as replacement:
        recreated = await replacement.post(
            "/api/users", json=_credentials("贺泽宇")
        )
    assert recreated.status_code == 200
    assert recreated.json()["user"]["id"] != alice_id


async def test_deleting_the_user_logged_into_admin_client_clears_only_user_cookie(app):
    async with _client(app) as client:
        logged_in = await client.post(
            "/api/users", json=_credentials("贺泽宇")
        )
        user_id = logged_in.json()["user"]["id"]
        await _admin_login(client)

        response = await client.delete(f"/api/admin/users/{user_id}")

        assert response.status_code == 200
        assert client.cookies.get(COOKIE_NAME) in (None, "")
        assert client.cookies.get(admin.COOKIE_NAME)
        assert (await client.get("/api/admin/users")).status_code == 200


async def test_legacy_non_allowlisted_user_can_login_then_reapply_after_delete(
    app, settings
):
    legacy = await localdb.create_user(
        settings.local_web_db_path,
        "legacy-colleague",
        token=localdb.new_user_token(),
    )
    async with _client(app) as legacy_client, _client(app) as operator:
        login = await legacy_client.post(
            "/api/users", json=_credentials("legacy-colleague")
        )
        assert login.status_code == 200
        assert login.json()["user"]["id"] == legacy["id"]

        await _admin_login(operator)
        assert (
            await operator.delete(f"/api/admin/users/{legacy['id']}")
        ).status_code == 200

        recreate = await legacy_client.post(
            "/api/users", json=_credentials("legacy-colleague")
        )

    assert recreate.status_code == 202
    assert recreate.json()["registrationRequest"]["nickname"] == "legacy-colleague"
    assert recreate.json()["registrationRequest"]["status"] == "pending"


# ---------------------------------------------------------------------------
# 头像审核：清除某用户头像而不动账号
# ---------------------------------------------------------------------------


def _png() -> bytes:
    body = (256).to_bytes(4, "big") + (256).to_bytes(4, "big") + bytes([8, 6, 0, 0, 0])
    return (
        b"\x89PNG\r\n\x1a\n"
        + len(body).to_bytes(4, "big")
        + b"IHDR"
        + body
        + b"\x00\x00\x00\x00"
    )


def _avatar_payload() -> dict[str, str]:
    return {"dataBase64": base64.b64encode(_png()).decode("ascii")}


async def test_admin_can_clear_one_users_avatar_without_deleting_the_account(app):
    async with (
        _client(app, "198.51.100.41") as alice,
        _client(app, "198.51.100.42") as bob,
        _client(app) as operator,
    ):
        alice_id = (
            await alice.post("/api/users", json=_credentials("贺泽宇"))
        ).json()["user"]["id"]
        bob_id = (
            await bob.post("/api/users", json=_credentials("马振翔"))
        ).json()["user"]["id"]
        for client in (alice, bob):
            assert (
                await client.post("/api/profile/avatar", json=_avatar_payload())
            ).status_code == 200

        await _admin_login(operator)
        cleared = await operator.delete(f"/api/admin/users/{alice_id}/avatar")
        assert cleared.status_code == 200
        assert cleared.json() == {"ok": True}

        # 头像没了，账号与身份都还在
        assert (await alice.get(f"/api/users/{alice_id}/avatar")).status_code == 404
        me = await alice.get("/api/me")
        assert me.status_code == 200
        assert me.json()["user"]["avatarVersion"] is None
        # 别人的头像不受影响
        assert (await bob.get(f"/api/users/{bob_id}/avatar")).status_code == 200

        # 幂等：再清一次仍然 ok
        assert (
            await operator.delete(f"/api/admin/users/{alice_id}/avatar")
        ).status_code == 200

        # 清完还能重新上传
        assert (
            await alice.post("/api/profile/avatar", json=_avatar_payload())
        ).status_code == 200


async def test_admin_clear_avatar_requires_auth_and_preserves_the_disabled_404(
    app, settings
):
    hidden_app = create_app(settings.model_copy(update={"admin_token": None}))
    async with _client(app) as anonymous, _client(hidden_app) as hidden:
        response = await anonymous.delete("/api/admin/users/1/avatar")
        assert response.status_code == 401
        assert response.json() == {"detail": "admin authentication required"}
        # 面板未启用时对存在性保持沉默
        assert (await hidden.delete("/api/admin/users/1/avatar")).status_code == 404

        await _admin_login(anonymous)
        missing = await anonymous.delete("/api/admin/users/999999/avatar")
        assert missing.status_code == 404
        assert missing.json() == {"detail": "user not found"}


async def test_admin_user_views_expose_the_avatar_version(app):
    async with _client(app, "198.51.100.43") as alice, _client(app) as operator:
        alice_id = (
            await alice.post("/api/users", json=_credentials("贺泽宇"))
        ).json()["user"]["id"]
        version = (
            await alice.post("/api/profile/avatar", json=_avatar_payload())
        ).json()["avatarVersion"]

        await _admin_login(operator)
        listed = (await operator.get("/api/admin/users")).json()["users"]
        detail = (await operator.get(f"/api/admin/users/{alice_id}")).json()

    assert {row["id"]: row["avatarVersion"] for row in listed} == {alice_id: version}
    assert detail["user"]["avatarVersion"] == version


async def test_admin_overview_reports_avatar_storage(app):
    async with _client(app, "198.51.100.44") as alice, _client(app) as operator:
        await _admin_login(operator)
        empty = (await operator.get("/api/admin/overview")).json()["totals"]
        assert empty["avatars"] == 0
        assert empty["avatarBytes"] == 0

        await alice.post("/api/users", json=_credentials("贺泽宇"))
        await alice.post("/api/profile/avatar", json=_avatar_payload())

        totals = (await operator.get("/api/admin/overview")).json()["totals"]

    assert totals["avatars"] == 1
    assert totals["avatarBytes"] == len(_png())
