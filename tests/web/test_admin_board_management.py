"""Administrator moderation contract for the site-wide discussion board."""

from __future__ import annotations

import httpx
import pytest

from autonews.core.settings import load_project_settings
from autonews.db import localdb
from autonews.web import admin
from autonews.web.webapi import COOKIE_NAME, create_app


ADMIN_TOKEN = "board-management-admin-token-0123456789"


@pytest.fixture()
def settings(project_root):
    base = load_project_settings(project_root, require_openai_key=False)
    return base.model_copy(update={"admin_token": ADMIN_TOKEN})


@pytest.fixture()
def app(settings):
    return create_app(settings)


def _client(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    )


async def _admin_login(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/api/admin/session", json={"token": ADMIN_TOKEN}
    )
    assert response.status_code == 200


async def _user(db_path, nickname: str, token: str) -> dict:
    return await localdb.create_user(db_path, nickname, token=token)


async def test_admin_board_routes_require_auth_and_preserve_disabled_404(
    project_root,
    settings,
):
    enabled = create_app(settings)
    base = load_project_settings(project_root, require_openai_key=False)
    disabled = create_app(base)
    ordinary_user = await _user(
        settings.local_web_db_path, "ordinary", "ordinary-board-token"
    )

    async with (
        _client(enabled) as anonymous,
        _client(enabled) as ordinary,
        _client(disabled) as hidden,
    ):
        ordinary.cookies.set(COOKIE_NAME, ordinary_user["token"])

        for client, expected_status in (
            (anonymous, 401),
            (ordinary, 401),
            (hidden, 404),
        ):
            listed = await client.get("/api/admin/board/posts")
            deleted = await client.delete("/api/admin/board/posts/1")
            invalid_list = await client.get(
                "/api/admin/board/posts", params={"limit": 0}
            )
            invalid_delete = await client.delete("/api/admin/board/posts/not-an-id")
            assert listed.status_code == expected_status
            assert deleted.status_code == expected_status
            assert invalid_list.status_code == expected_status
            assert invalid_delete.status_code == expected_status

        assert anonymous.cookies.get(admin.COOKIE_NAME) is None
        assert ordinary.cookies.get(admin.COOKIE_NAME) is None

        await _admin_login(anonymous)
        invalid_list = await anonymous.get(
            "/api/admin/board/posts", params={"limit": 0}
        )
        invalid_delete = await anonymous.delete(
            "/api/admin/board/posts/9999999999999999999"
        )
        assert invalid_list.status_code == 400
        assert invalid_list.json() == {"detail": "invalid limit"}
        assert invalid_delete.status_code == 400
        assert invalid_delete.json() == {"detail": "invalid board post id"}


async def test_admin_board_listing_is_lightweight_and_cursor_paginated(
    app,
    settings,
):
    db_path = settings.local_web_db_path
    alice = await _user(db_path, "alice", "alice-board-token")
    bob = await _user(db_path, "bob", "bob-board-token")
    first = await localdb.create_board_post(
        db_path, alice["id"], title="第一帖", body="第一帖正文"
    )
    second = await localdb.create_board_post(
        db_path, bob["id"], title="第二帖", body="第二帖正文"
    )
    third = await localdb.create_board_post(
        db_path, alice["id"], title="第三帖", body="第三帖正文"
    )
    for index in range(3):
        await localdb.create_board_reply(
            db_path,
            bob["id"],
            first["id"],
            body=f"第一帖回复 {index}",
        )
    await localdb.create_board_reply(
        db_path, alice["id"], second["id"], body="第二帖回复"
    )

    async with _client(app) as operator:
        await _admin_login(operator)
        latest = await operator.get(
            "/api/admin/board/posts",
            params={"sort": "latest", "limit": 2},
        )
        assert latest.status_code == 200
        latest_data = latest.json()
        assert latest_data["total"] == 3
        assert [post["id"] for post in latest_data["posts"]] == [
            third["id"],
            second["id"],
        ]
        assert latest_data["nextCursor"]
        assert all(post["replies"] == [] for post in latest_data["posts"])
        assert "第二帖回复" not in latest.text

        next_page = await operator.get(
            "/api/admin/board/posts",
            params={
                "sort": "latest",
                "limit": 2,
                "cursor": latest_data["nextCursor"],
            },
        )
        assert next_page.status_code == 200
        assert [post["id"] for post in next_page.json()["posts"]] == [
            first["id"]
        ]
        assert next_page.json()["nextCursor"] is None

        popular = await operator.get(
            "/api/admin/board/posts",
            params={"sort": "popular", "limit": 3},
        )

    assert popular.status_code == 200
    popular_posts = popular.json()["posts"]
    assert [post["id"] for post in popular_posts] == [
        first["id"],
        second["id"],
        third["id"],
    ]
    assert [post["replyCount"] for post in popular_posts] == [3, 1, 0]
    assert popular_posts[0]["userId"] == alice["id"]
    assert popular_posts[0]["nickname"] == "alice"
    assert popular_posts[0]["author"] == {
        "id": alice["id"],
        "nickname": "alice",
        "avatarVersion": None,
    }
    assert all(post["replies"] == [] for post in popular_posts)
    assert "第一帖回复" not in popular.text


async def test_admin_can_delete_another_users_thread_and_all_deep_links(
    app,
    settings,
):
    db_path = settings.local_web_db_path
    alice = await _user(db_path, "alice", "alice-board-token")
    bob = await _user(db_path, "bob", "bob-board-token")
    carol = await _user(db_path, "carol", "carol-board-token")
    post = await localdb.create_board_post(
        db_path, alice["id"], body="需要管理员删除的主题"
    )
    survivor = await localdb.create_board_post(
        db_path, bob["id"], body="不相关主题"
    )
    parent = await localdb.create_board_reply(
        db_path, bob["id"], post["id"], body="Bob 回复 Alice"
    )
    child = await localdb.create_board_reply(
        db_path,
        carol["id"],
        post["id"],
        body="Carol 回复 Bob",
        parent_id=parent["id"],
    )
    assert (await localdb.list_notifications(db_path, alice["id"]))[1] == 1
    assert (await localdb.list_notifications(db_path, bob["id"]))[1] == 1

    async with _client(app) as operator:
        await _admin_login(operator)
        deleted = await operator.delete(
            f"/api/admin/board/posts/{post['id']}"
        )
        detail = await operator.get(f"/api/board/posts/{post['id']}")
        listed = await operator.get("/api/board")
        repeated = await operator.delete(
            f"/api/admin/board/posts/{post['id']}"
        )

    assert deleted.status_code == 200
    assert deleted.json() == {"ok": True}
    assert detail.status_code == 404
    assert [row["id"] for row in listed.json()["posts"]] == [survivor["id"]]
    assert repeated.status_code == 404
    assert repeated.json() == {"detail": "board post not found"}
    assert await localdb.get_board_reply(db_path, parent["id"]) is None
    assert await localdb.get_board_reply(db_path, child["id"]) is None
    assert (await localdb.list_notifications(db_path, alice["id"]))[0] == []
    assert (await localdb.list_notifications(db_path, bob["id"]))[0] == []
    for user in (alice, bob, carol):
        assert await localdb.get_user_by_token(db_path, user["token"]) is not None


async def test_account_admin_can_list_and_delete_posts_without_shared_cookie(
    app,
    settings,
):
    db_path = settings.local_web_db_path
    operator = await _user(db_path, "operator", "operator-board-token")
    promoted = await localdb.set_user_admin(
        db_path,
        operator["id"],
        is_admin=True,
        rotate_token_on_promotion=False,
    )
    assert promoted is not None
    author = await _user(db_path, "author", "author-board-token")
    post = await localdb.create_board_post(
        db_path, author["id"], body="管理员账号可管理的帖子"
    )

    async with _client(app) as browser:
        browser.cookies.set(COOKIE_NAME, operator["token"])
        assert browser.cookies.get(admin.COOKIE_NAME) is None
        listed = await browser.get("/api/admin/board/posts")
        deleted = await browser.delete(
            f"/api/admin/board/posts/{post['id']}"
        )

    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()["posts"]] == [post["id"]]
    assert deleted.status_code == 200
    assert await localdb.get_board_post(db_path, post["id"]) is None
    assert await localdb.get_user_by_token(db_path, author["token"]) is not None
