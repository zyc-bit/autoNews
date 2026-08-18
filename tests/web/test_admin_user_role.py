from __future__ import annotations

import sqlite3

import httpx

from autonews.web import admin
from autonews.db import localdb
from autonews.core.settings import load_project_settings
from autonews.web.webapi import COOKIE_NAME, create_app


ADMIN_TOKEN = "user-role-admin-token-0123456789"
USER_PASSWORD = "role-user-password"


def _credentials(
    nickname: str, password: str = USER_PASSWORD
) -> dict[str, str]:
    return {
        "nickname": nickname,
        "password": password,
        "passwordConfirmation": password,
    }


def _client(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    )


async def test_users_role_column_migrates_existing_database_idempotently(tmp_path):
    db_path = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(db_path) as db:
        db.execute(
            """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nickname TEXT UNIQUE NOT NULL,
                token TEXT UNIQUE NOT NULL,
                profile_text TEXT,
                profile_updated_at TEXT,
                profile_feedback_cursor INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """
        )
        db.execute(
            "INSERT INTO users (nickname, token, created_at) VALUES (?, ?, ?)",
            ("legacy", "legacy-token", "2026-07-30T00:00:00+00:00"),
        )

    await localdb.init_web_db(db_path)
    await localdb.init_web_db(db_path)

    with sqlite3.connect(db_path) as db:
        columns = {row[1]: row for row in db.execute("PRAGMA table_info(users)")}
        row = db.execute(
            "SELECT nickname, token, is_admin, password_hash "
            "FROM users WHERE nickname = 'legacy'"
        ).fetchone()

    assert columns["is_admin"][3] == 1  # NOT NULL
    assert columns["is_admin"][4] == "0"  # DEFAULT 0
    assert columns["password_hash"][3] == 0  # nullable legacy setup marker
    assert row == ("legacy", "legacy-token", 0, None)


async def test_role_changes_are_immediate_and_promotion_can_rotate_credentials(
    project_root,
):
    settings = load_project_settings(project_root, require_openai_key=False)
    user = await localdb.create_user(
        settings.local_web_db_path,
        "legacy-admin",
        token="pre-promotion-token",
    )

    promoted = await localdb.set_user_admin(
        settings.local_web_db_path,
        user["id"],
        is_admin=True,
    )
    assert promoted is not None
    assert promoted["is_admin"] is True
    assert promoted["token"] != "pre-promotion-token"
    assert (
        await localdb.get_user_by_token(
            settings.local_web_db_path, "pre-promotion-token"
        )
        is None
    )

    promoted_again = await localdb.set_user_admin(
        settings.local_web_db_path,
        user["id"],
        is_admin=True,
    )
    assert promoted_again is not None
    assert promoted_again["token"] == promoted["token"]

    demoted = await localdb.set_user_admin(
        settings.local_web_db_path,
        user["id"],
        is_admin=False,
    )
    assert demoted is not None
    assert demoted["is_admin"] is False
    assert demoted["token"] == promoted["token"]


async def test_admin_user_session_authorizes_panel_and_demotion_revokes_it(
    project_root,
):
    base = load_project_settings(project_root, require_openai_key=False)
    settings = base.model_copy(update={"admin_token": ADMIN_TOKEN})
    app = create_app(settings)

    async with _client(app) as browser:
        login = await browser.post(
            "/api/users", json=_credentials("贺泽宇")
        )
        assert login.status_code == 200
        assert login.json()["user"]["isAdmin"] is False
        user = await localdb.get_user_by_nickname(
            settings.local_web_db_path, "贺泽宇"
        )
        assert user is not None

        assert (await browser.get("/api/admin/overview")).status_code == 401

        await localdb.set_user_admin(
            settings.local_web_db_path,
            user["id"],
            is_admin=True,
            rotate_token_on_promotion=False,
        )
        me = await browser.get("/api/me")
        assert me.status_code == 200
        assert me.json()["user"]["isAdmin"] is True
        assert user["token"] not in me.text

        overview = await browser.get("/api/admin/overview")
        assert overview.status_code == 200
        users = await browser.get("/api/admin/users")
        assert users.status_code == 200
        summary = next(
            row for row in users.json()["users"] if row["id"] == user["id"]
        )
        assert summary["isAdmin"] is True
        assert user["token"] not in users.text

        await localdb.set_user_admin(
            settings.local_web_db_path,
            user["id"],
            is_admin=False,
        )
        assert (await browser.get("/api/admin/overview")).status_code == 401


async def test_admin_password_login_requires_the_correct_password(
    project_root,
):
    base = load_project_settings(project_root, require_openai_key=False)
    settings = base.model_copy(update={"admin_token": ADMIN_TOKEN})
    app = create_app(settings)

    async with (
        _client(app) as original,
        _client(app) as anonymous,
        _client(app) as ordinary,
        _client(app) as recovery,
    ):
        initial = await original.post(
            "/api/users", json=_credentials("贺泽宇")
        )
        assert initial.status_code == 200
        old_cookie = original.cookies.get(COOKIE_NAME)
        user = await localdb.get_user_by_nickname(
            settings.local_web_db_path, "贺泽宇"
        )
        assert user is not None

        promoted = await localdb.set_user_admin(
            settings.local_web_db_path,
            user["id"],
            is_admin=True,
        )
        assert promoted is not None
        assert promoted["token"] != old_cookie
        assert (await original.get("/api/me")).status_code == 401

        claim = await anonymous.post(
            "/api/users", json=_credentials("贺泽宇", "incorrect-password")
        )
        assert claim.status_code == 401
        assert claim.json() == {"detail": "姓名或密码错误"}
        assert anonymous.cookies.get(COOKIE_NAME) is None

        ordinary_login = await ordinary.post(
            "/api/users", json=_credentials("马振翔")
        )
        assert ordinary_login.status_code == 200
        ordinary_cookie = ordinary.cookies.get(COOKIE_NAME)
        blocked_switch = await ordinary.post(
            "/api/users", json=_credentials("贺泽宇", "incorrect-password")
        )
        assert blocked_switch.status_code == 401
        assert ordinary.cookies.get(COOKIE_NAME) == ordinary_cookie
        assert (await ordinary.get("/api/me")).json()["user"]["nickname"] == "马振翔"

        password_login = await anonymous.post(
            "/api/users", json=_credentials("贺泽宇")
        )
        assert password_login.status_code == 200
        assert password_login.json()["user"]["isAdmin"] is True
        assert (await anonymous.get("/api/admin/overview")).status_code == 200

        admin_login = await recovery.post(
            "/api/admin/session", json={"token": ADMIN_TOKEN}
        )
        assert admin_login.status_code == 200
        recovered = await recovery.post(
            "/api/users", json=_credentials("贺泽宇")
        )
        assert recovered.status_code == 200
        assert recovered.json()["user"]["isAdmin"] is True
        assert promoted["token"] not in recovered.text
        assert recovery.cookies.get(COOKIE_NAME) == promoted["token"]
        assert (await recovery.get("/api/admin/overview")).status_code == 200

        # Reissuing the same administrator session still requires its password.
        assert (
            await recovery.post("/api/users", json=_credentials("贺泽宇"))
        ).status_code == 200


async def test_admin_role_does_not_bypass_the_panel_feature_gate(project_root):
    settings = load_project_settings(project_root, require_openai_key=False)
    app = create_app(settings)

    user = await localdb.create_user(
        settings.local_web_db_path,
        "role-with-disabled-panel",
        token="disabled-panel-user-token",
    )
    await localdb.set_user_admin(
        settings.local_web_db_path,
        user["id"],
        is_admin=True,
        rotate_token_on_promotion=False,
    )

    async with _client(app) as browser:
        browser.cookies.set(COOKIE_NAME, "disabled-panel-user-token")
        assert (await browser.get("/api/me")).status_code == 200
        hidden = await browser.get("/api/admin/overview")

    assert hidden.status_code == 404
    assert hidden.json() == {"detail": "not found"}


async def test_account_admin_can_execute_admin_write_without_shared_cookie(
    project_root,
):
    base = load_project_settings(project_root, require_openai_key=False)
    settings = base.model_copy(update={"admin_token": ADMIN_TOKEN})
    app = create_app(settings)
    operator = await localdb.create_user(
        settings.local_web_db_path,
        "operator",
        token="operator-user-token",
    )
    await localdb.set_user_admin(
        settings.local_web_db_path,
        operator["id"],
        is_admin=True,
        rotate_token_on_promotion=False,
    )
    victim = await localdb.create_user(
        settings.local_web_db_path,
        "victim",
        token="victim-token",
    )

    async with _client(app) as browser:
        browser.cookies.set(COOKIE_NAME, "operator-user-token")
        assert browser.cookies.get(admin.COOKIE_NAME) is None
        deleted = await browser.delete(f"/api/admin/users/{victim['id']}")

    assert deleted.status_code == 200
    assert await localdb.get_user_by_nickname(settings.local_web_db_path, "victim") is None
