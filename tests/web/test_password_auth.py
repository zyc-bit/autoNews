from __future__ import annotations

import asyncio
import os
import sqlite3
from pathlib import Path

import httpx
import pytest

from autonews.web import admin, passwords
from autonews.db import localdb
from autonews.core.settings import load_project_settings
from autonews.web.webapi import COOKIE_NAME, create_app


PASSWORD = "correct-horse-battery-staple"


@pytest.fixture()
def settings(project_root):
    return load_project_settings(project_root, require_openai_key=False)


@pytest.fixture()
def app(settings):
    return create_app(settings)


@pytest.fixture()
async def make_client(app):
    clients: list[httpx.AsyncClient] = []

    async def factory() -> httpx.AsyncClient:
        transport = httpx.ASGITransport(app=app)
        client = httpx.AsyncClient(transport=transport, base_url="http://testserver")
        clients.append(client)
        return client

    yield factory
    for client in clients:
        await client.aclose()


async def _set_password(
    client: httpx.AsyncClient,
    nickname: str,
    password: str = PASSWORD,
) -> httpx.Response:
    setup_required = await client.post(
        "/api/users",
        json={"nickname": nickname, "password": password},
    )
    assert setup_required.status_code == 200, setup_required.text
    assert setup_required.json() == {
        "passwordSetupRequired": {"nickname": nickname.strip()}
    }
    assert COOKIE_NAME not in setup_required.cookies
    assert "set-cookie" not in setup_required.headers

    completed = await client.post(
        "/api/users",
        json={
            "nickname": nickname,
            "password": password,
            "passwordConfirmation": password,
        },
    )
    assert completed.status_code == 200, completed.text
    return completed


async def test_password_hashes_use_random_salts_and_fail_closed() -> None:
    first = await passwords.hash_password(PASSWORD)
    second = await passwords.hash_password(PASSWORD)

    assert first.startswith("$argon2id$")
    assert second.startswith("$argon2id$")
    assert first != second
    assert first.split("$")[4] != second.split("$")[4]
    assert await passwords.verify_password(PASSWORD, first) is True
    assert await passwords.verify_password("definitely-wrong", first) is False

    for malformed in (
        "",
        "not-an-argon2-hash",
        "$argon2id$v=19$m=garbage,t=2,p=1$bad$bad",
        f"{first[:-8]}!!!!!!!!",
    ):
        assert await passwords.verify_password(PASSWORD, malformed) is False


async def test_existing_users_table_migrates_password_hash_as_null_idempotently(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "legacy-web.db"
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
                is_admin INTEGER NOT NULL DEFAULT 0 CHECK(is_admin IN (0, 1)),
                avatar_version TEXT,
                created_at TEXT NOT NULL
            )
            """
        )
        db.execute(
            "INSERT INTO users (nickname, token, created_at) VALUES (?, ?, ?)",
            ("legacy-reader", "legacy-token", "2026-08-01T00:00:00+00:00"),
        )
        db.commit()

    await localdb.init_web_db(db_path)
    await localdb.init_web_db(db_path)

    with sqlite3.connect(db_path) as db:
        columns = [row[1] for row in db.execute("PRAGMA table_info(users)")]
        row = db.execute(
            "SELECT nickname, token, password_hash FROM users"
        ).fetchone()

    assert columns.count("password_hash") == 1
    assert row == ("legacy-reader", "legacy-token", None)
    if os.name == "posix":
        assert db_path.stat().st_mode & 0o777 == 0o600


async def test_first_request_requires_confirmation_without_cookie_then_rotates_token(
    make_client,
    settings,
) -> None:
    client = await make_client()
    first = await client.post(
        "/api/users",
        json={"nickname": "贺泽宇", "password": PASSWORD},
    )

    assert first.status_code == 200
    assert first.json() == {"passwordSetupRequired": {"nickname": "贺泽宇"}}
    assert COOKIE_NAME not in first.cookies
    assert "set-cookie" not in first.headers
    assert client.cookies.get(COOKIE_NAME) is None

    pending = await localdb.get_user_by_nickname(
        settings.local_web_db_path, "贺泽宇"
    )
    assert pending is not None
    assert pending["password_hash"] is None
    original_token = pending["token"]

    completed = await client.post(
        "/api/users",
        json={
            "nickname": "贺泽宇",
            "password": PASSWORD,
            "passwordConfirmation": PASSWORD,
        },
    )

    assert completed.status_code == 200
    assert completed.json()["user"]["nickname"] == "贺泽宇"
    saved = await localdb.get_user_by_nickname(
        settings.local_web_db_path, "贺泽宇"
    )
    assert saved is not None
    assert saved["password_hash"] != PASSWORD
    assert await passwords.verify_password(PASSWORD, saved["password_hash"])
    assert saved["password_hash"] not in completed.text
    assert "passwordHash" not in completed.text
    assert "password_hash" not in completed.text
    assert saved["token"] != original_token
    assert client.cookies.get(COOKIE_NAME) == saved["token"]
    assert await localdb.get_user_by_token(
        settings.local_web_db_path, original_token
    ) is None


async def test_normal_login_accepts_correct_and_rejects_wrong_password(
    make_client,
    settings,
) -> None:
    setup = await make_client()
    await _set_password(setup, "马振翔")

    wrong = await make_client()
    rejected = await wrong.post(
        "/api/users",
        json={"nickname": "马振翔", "password": "wrong-password-value"},
    )
    assert rejected.status_code == 401
    assert rejected.json() == {"detail": "姓名或密码错误"}
    assert wrong.cookies.get(COOKIE_NAME) is None
    user = await localdb.get_user_by_nickname(
        settings.local_web_db_path, "马振翔"
    )
    assert user is not None
    assert len(
        await localdb.list_user_login_history(
            settings.local_web_db_path, user["id"]
        )
    ) == 1

    correct = await make_client()
    accepted = await correct.post(
        "/api/users",
        json={"nickname": "马振翔", "password": PASSWORD},
    )
    assert accepted.status_code == 200
    assert accepted.json()["user"]["nickname"] == "马振翔"
    assert correct.cookies.get(COOKIE_NAME)


async def test_repeated_wrong_passwords_are_throttled(make_client) -> None:
    setup = await make_client()
    await _set_password(setup, "仇嘉伟")

    attacker = await make_client()
    for _ in range(5):
        response = await attacker.post(
            "/api/users",
            json={"nickname": "仇嘉伟", "password": "wrong-password-value"},
        )
        assert response.status_code == 401

    throttled = await attacker.post(
        "/api/users",
        json={"nickname": "仇嘉伟", "password": "wrong-password-value"},
    )
    assert throttled.status_code == 429
    assert int(throttled.headers["retry-after"]) >= 1


async def test_https_login_marks_the_session_cookie_secure(app) -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="https://testserver"
    ) as client:
        response = await client.post(
            "/api/users",
            json={
                "nickname": "杨振宇",
                "password": PASSWORD,
                "passwordConfirmation": PASSWORD,
            },
        )

    assert response.status_code == 200
    assert "Secure" in response.headers["set-cookie"]


async def test_password_preserves_spaces_and_supports_unicode(make_client) -> None:
    password = "  海风🔐 Pass  "
    setup = await make_client()
    completed = await _set_password(setup, "  周元桢  ", password)
    assert completed.json()["user"]["nickname"] == "周元桢"

    exact = await make_client()
    accepted = await exact.post(
        "/api/users",
        json={"nickname": "周元桢", "password": password},
    )
    assert accepted.status_code == 200

    trimmed = await make_client()
    rejected = await trimmed.post(
        "/api/users",
        json={"nickname": "周元桢", "password": password.strip()},
    )
    assert rejected.status_code == 401
    assert rejected.json() == {"detail": "姓名或密码错误"}


async def test_concurrent_initial_setup_with_different_passwords_has_one_winner(
    make_client,
    settings,
) -> None:
    bootstrap = await make_client()
    setup_required = await bootstrap.post(
        "/api/users",
        json={"nickname": "李恒杰", "password": PASSWORD},
    )
    assert setup_required.status_code == 200
    pending = await localdb.get_user_by_nickname(
        settings.local_web_db_path, "李恒杰"
    )
    assert pending is not None
    original_token = pending["token"]

    contenders = await asyncio.gather(make_client(), make_client())
    candidate_passwords = ("first-racing-password", "second-racing-password")

    async def claim(client: httpx.AsyncClient, password: str) -> httpx.Response:
        return await client.post(
            "/api/users",
            json={
                "nickname": "李恒杰",
                "password": password,
                "passwordConfirmation": password,
            },
        )

    responses = await asyncio.gather(
        *(
            claim(client, password)
            for client, password in zip(contenders, candidate_passwords)
        )
    )

    assert sorted(response.status_code for response in responses) == [200, 401]
    winner = next(
        index
        for index, response in enumerate(responses)
        if response.status_code == 200
    )
    loser = 1 - winner
    assert responses[loser].json() == {"detail": "姓名或密码错误"}
    assert contenders[winner].cookies.get(COOKIE_NAME)
    assert contenders[loser].cookies.get(COOKIE_NAME) is None

    saved = await localdb.get_user_by_nickname(
        settings.local_web_db_path, "李恒杰"
    )
    assert saved is not None
    assert saved["token"] != original_token
    assert await passwords.verify_password(
        candidate_passwords[winner], saved["password_hash"]
    )
    assert not await passwords.verify_password(
        candidate_passwords[loser], saved["password_hash"]
    )


async def test_password_validation_errors_do_not_echo_submitted_secrets(
    make_client,
) -> None:
    client = await make_client()
    password = "password-secret-marker-" * 7
    confirmation = "confirmation-secret-marker-" * 6

    response = await client.post(
        "/api/users",
        json={
            "nickname": "杨振宇",
            "password": password,
            "passwordConfirmation": confirmation,
        },
    )

    assert response.status_code == 422
    assert password not in response.text
    assert confirmation not in response.text
    assert "password-secret-marker" not in response.text
    assert "confirmation-secret-marker" not in response.text
    assert "[redacted]" in response.text


async def test_admin_without_password_requires_shared_recovery_session(
    project_root,
) -> None:
    shared_password = "shared-admin-recovery-password"
    personal_password = "private-admin-account-password"
    base = load_project_settings(project_root, require_openai_key=False)
    settings = base.model_copy(update={"admin_token": shared_password})
    app = create_app(settings)

    user = await localdb.create_user(
        settings.local_web_db_path,
        "付蓉",
        token="legacy-admin-user-token",
    )
    promoted = await localdb.set_user_admin(
        settings.local_web_db_path,
        user["id"],
        is_admin=True,
        rotate_token_on_promotion=False,
    )
    assert promoted is not None
    original_token = promoted["token"]

    transport = httpx.ASGITransport(app=app)
    async with (
        httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as anonymous,
        httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as recovery,
        httpx.AsyncClient(transport=transport, base_url="http://testserver") as login,
    ):
        blocked = await anonymous.post(
            "/api/users",
            json={
                "nickname": "付蓉",
                "password": personal_password,
                "passwordConfirmation": personal_password,
            },
        )
        assert blocked.status_code == 403
        assert "管理员账号首次设密" in blocked.json()["detail"]
        assert anonymous.cookies.get(COOKIE_NAME) is None

        unchanged = await localdb.get_user_by_nickname(
            settings.local_web_db_path, "付蓉"
        )
        assert unchanged is not None
        assert unchanged["password_hash"] is None
        assert unchanged["token"] == original_token

        recovered_session = await recovery.post(
            "/api/admin/session", json={"token": shared_password}
        )
        assert recovered_session.status_code == 200
        assert recovery.cookies.get(admin.COOKIE_NAME)

        claimed = await recovery.post(
            "/api/users",
            json={
                "nickname": "付蓉",
                "password": personal_password,
                "passwordConfirmation": personal_password,
            },
        )
        assert claimed.status_code == 200
        assert recovery.cookies.get(COOKIE_NAME)

        saved = await localdb.get_user_by_nickname(
            settings.local_web_db_path, "付蓉"
        )
        assert saved is not None
        assert saved["password_hash"]
        assert await passwords.verify_password(
            personal_password, saved["password_hash"]
        )
        assert saved["token"] != original_token

        normal_login = await login.post(
            "/api/users",
            json={"nickname": "付蓉", "password": personal_password},
        )
        assert normal_login.status_code == 200
        assert login.cookies.get(COOKIE_NAME) == saved["token"]
