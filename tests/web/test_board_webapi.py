"""Security and contract tests for the site-wide discussion board.

The board is deliberately separate from article comments: reading a board is
public, while creating/replying/deleting requires the password-authenticated
session established by ``POST /api/users``.  Keep these tests in a separate
module so the board contract remains easy to audit as the news feed evolves.
"""

from __future__ import annotations

import httpx
import pytest

from autonews.core.settings import load_project_settings
from autonews.web.webapi import (
    BOARD_BODY_MAX_LENGTH,
    BOARD_DEFAULT_PAGE_SIZE,
    BOARD_REPLY_MAX_LENGTH,
    BOARD_TITLE_MAX_LENGTH,
    create_app,
)

TEST_PASSWORD = "board-test-password"


@pytest.fixture()
def board_settings(project_root):
    return load_project_settings(project_root, require_openai_key=False)


@pytest.fixture()
def board_app(board_settings):
    return create_app(board_settings)


@pytest.fixture()
async def board_client(board_app):
    transport = httpx.ASGITransport(app=board_app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as async_client:
        yield async_client


@pytest.fixture()
async def make_board_client(board_app):
    clients: list[httpx.AsyncClient] = []

    async def factory() -> httpx.AsyncClient:
        transport = httpx.ASGITransport(app=board_app)
        client = httpx.AsyncClient(transport=transport, base_url="http://testserver")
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
            "password": TEST_PASSWORD,
            "passwordConfirmation": TEST_PASSWORD,
        },
    )
    assert response.status_code == 200, response.text


async def test_board_read_is_public_but_all_mutations_require_auth(
    board_client: httpx.AsyncClient,
    make_board_client,
):
    """An anonymous visitor may browse, but cannot forge a board identity."""

    empty = await board_client.get("/api/board")
    assert empty.status_code == 200
    assert empty.json()["posts"] == []
    assert empty.json()["total"] == 0
    assert empty.json()["nextCursor"] is None

    # Seed a real post so reply/delete checks are not confounded with a
    # missing-resource response.  The anonymous client has a separate cookie
    # jar and therefore cannot reuse the author's session.
    await _login(board_client, "贺泽宇")
    post = (
        await board_client.post("/api/board/posts", json={"body": "主题"})
    ).json()["post"]
    anonymous = await make_board_client()

    assert (
        await anonymous.post("/api/board/posts", json={"body": "匿名发帖"})
    ).status_code == 401
    assert (
        await anonymous.post(
            f"/api/board/posts/{post['id']}/replies", json={"body": "匿名回复"}
        )
    ).status_code == 401
    assert (
        await anonymous.delete(f"/api/board/posts/{post['id']}")
    ).status_code == 401
    assert (
        await anonymous.delete("/api/board/replies/1")
    ).status_code == 401


async def test_board_round_trip_uses_authenticated_author_and_plain_text(
    board_client: httpx.AsyncClient,
    make_board_client,
):
    """Author fields come from the session, never from client-supplied JSON."""

    await _login(board_client, "贺泽宇")
    body = "<script>alert('xss')</script>'); DROP TABLE board_posts; --"
    created = await board_client.post(
        "/api/board/posts",
        json={
            "title": "  讨论一下  ",
            "body": f"  {body}  ",
            # These fields must be ignored/rejected, not used as identity.
            "userId": 999999,
            "nickname": "管理员",
        },
    )
    assert created.status_code == 200, created.text
    post = created.json()["post"]
    assert post["title"] == "讨论一下"
    assert post["body"] == body
    assert post["nickname"] == "贺泽宇"
    assert post["userId"] != 999999
    assert post["replyCount"] == 0
    assert post["replies"] == []
    assert post["createdAt"]

    bob = await make_board_client()
    await _login(bob, "马振翔")
    reply = await bob.post(
        f"/api/board/posts/{post['id']}/replies",
        json={
            "content": "  回复内容  ",
            "userId": post["userId"],
            "nickname": "贺泽宇",
        },
    )
    assert reply.status_code == 200, reply.text
    reply_payload = reply.json()["reply"]
    assert reply_payload["postId"] == post["id"]
    assert reply_payload["body"] == "回复内容"
    assert reply_payload["nickname"] == "马振翔"
    assert reply_payload["userId"] != post["userId"]
    assert reply_payload["createdAt"]

    # Public listing returns the same plain text and nested reply, without
    # rendering executable HTML on the server.
    anonymous = await make_board_client()
    listed = await anonymous.get("/api/board")
    assert listed.status_code == 200
    data = listed.json()
    assert data["total"] == 1
    listed_post = data["posts"][0]
    assert listed_post["id"] == post["id"]
    assert listed_post["body"] == body
    assert listed_post["nickname"] == "贺泽宇"
    assert listed_post["replyCount"] == 1
    assert [row["id"] for row in listed_post["replies"]] == [reply_payload["id"]]
    assert listed_post["replies"][0]["body"] == "回复内容"

    # Dedicated detail/replies endpoints use the same public visibility and
    # serialization contract as the list endpoint.
    detail = await anonymous.get(f"/api/board/posts/{post['id']}")
    assert detail.status_code == 200
    assert detail.json()["post"] == listed_post
    replies = await anonymous.get(f"/api/board/posts/{post['id']}/replies")
    assert replies.status_code == 200
    assert replies.json()["replies"] == listed_post["replies"]


async def test_board_list_can_omit_reply_payloads_without_losing_reply_count(
    board_client: httpx.AsyncClient,
    monkeypatch,
):
    await _login(board_client, "贺泽宇")
    post = (
        await board_client.post("/api/board/posts", json={"body": "首页预览主题"})
    ).json()["post"]
    reply_body = "只应出现在默认完整响应里的回复正文"
    reply = await board_client.post(
        f"/api/board/posts/{post['id']}/replies", json={"body": reply_body}
    )
    assert reply.status_code == 200

    # Omitting includeReplies keeps the historical response contract.
    complete = await board_client.get("/api/board")
    assert complete.status_code == 200
    complete_post = complete.json()["posts"][0]
    assert complete_post["replyCount"] == 1
    assert [row["body"] for row in complete_post["replies"]] == [reply_body]

    async def unexpected_reply_query(*_args, **_kwargs):
        raise AssertionError("lightweight board listing queried full replies")

    monkeypatch.setattr(
        "autonews.web.webapi.localdb.list_board_replies_for_posts",
        unexpected_reply_query,
    )
    lightweight = await board_client.get(
        "/api/board", params={"includeReplies": "false"}
    )
    assert lightweight.status_code == 200
    lightweight_post = lightweight.json()["posts"][0]
    assert lightweight_post["id"] == post["id"]
    assert lightweight_post["replyCount"] == 1
    assert lightweight_post["replies"] == []
    assert reply_body not in lightweight.text


async def test_board_directed_replies_validate_parent_and_notify_target(
    board_client: httpx.AsyncClient,
    make_board_client,
):
    await _login(board_client, "贺泽宇")
    first = (
        await board_client.post("/api/board/posts", json={"body": "主题一"})
    ).json()["post"]
    second = (
        await board_client.post("/api/board/posts", json={"body": "主题二"})
    ).json()["post"]

    # A top-level self-reply is valid but must not create an inbox entry.
    self_reply = await board_client.post(
        f"/api/board/posts/{first['id']}/replies", json={"body": "楼主补充"}
    )
    assert self_reply.status_code == 200
    assert self_reply.json()["reply"]["parentId"] is None
    assert self_reply.json()["reply"]["replyToNickname"] is None
    assert (await board_client.get("/api/notifications")).json() == {
        "notifications": [],
        "unreadCount": 0,
    }

    bob = await make_board_client()
    await _login(bob, "马振翔")
    top = await bob.post(
        f"/api/board/posts/{first['id']}/replies", json={"body": "Bob 的观点"}
    )
    assert top.status_code == 200
    top_reply = top.json()["reply"]
    assert top_reply["parentId"] is None

    alice_inbox = (await board_client.get("/api/notifications")).json()
    assert alice_inbox["unreadCount"] == 1
    top_notice = alice_inbox["notifications"][0]
    assert top_notice["type"] == "board_reply"
    assert top_notice["itemId"] is None
    assert top_notice["commentId"] == top_reply["id"]
    assert top_notice["fromNickname"] == "马振翔"
    assert top_notice["metadata"] == {
        "postId": first["id"],
        "replyId": top_reply["id"],
        "parentId": None,
    }

    # Replying directly to another user's reply targets that author and exposes
    # authoritative parent/mention fields to every reader.
    directed = await board_client.post(
        f"/api/board/posts/{first['id']}/replies",
        json={"body": "回复 Bob", "parentId": top_reply["id"]},
    )
    assert directed.status_code == 200
    directed_reply = directed.json()["reply"]
    assert directed_reply["parentId"] == top_reply["id"]
    assert directed_reply["replyToNickname"] == "马振翔"

    bob_inbox = (await bob.get("/api/notifications")).json()
    assert bob_inbox["unreadCount"] == 1
    directed_notice = bob_inbox["notifications"][0]
    assert directed_notice["type"] == "board_reply"
    assert directed_notice["commentId"] == directed_reply["id"]
    assert directed_notice["metadata"] == {
        "postId": first["id"],
        "replyId": directed_reply["id"],
        "parentId": top_reply["id"],
    }

    # A parent id from another thread is not silently accepted or reparented.
    rejected = await bob.post(
        f"/api/board/posts/{second['id']}/replies",
        json={"body": "错误跨帖回复", "parentId": top_reply["id"]},
    )
    assert rejected.status_code == 400
    assert rejected.json()["detail"] == "invalid parent board reply"
    missing_parent = await bob.post(
        f"/api/board/posts/{second['id']}/replies",
        json={"body": "不存在的父回复", "parentId": 999_999},
    )
    assert missing_parent.status_code == 400
    second_detail = await bob.get(f"/api/board/posts/{second['id']}")
    assert second_detail.json()["post"]["replies"] == []

    # Bob replying to Bob targets himself, so no second notification appears.
    self_directed = await bob.post(
        f"/api/board/posts/{first['id']}/replies",
        json={"body": "Bob 自回", "parentId": top_reply["id"]},
    )
    assert self_directed.status_code == 200
    assert (await bob.get("/api/notifications")).json()["unreadCount"] == 1


async def test_board_payload_limits_aliases_and_title_fallback(
    board_client: httpx.AsyncClient,
):
    await _login(board_client, "贺泽宇")

    # A title-only message is accepted and normalized into a usable body;
    # completely blank input is not.
    title_only = await board_client.post(
        "/api/board/posts", json={"title": "只有标题"}
    )
    assert title_only.status_code == 200
    assert title_only.json()["post"]["body"] == "只有标题"
    assert (
        await board_client.post("/api/board/posts", json={})
    ).status_code == 422
    assert (
        await board_client.post("/api/board/posts", json={"body": "   "})
    ).status_code == 422

    # Boundary values are accepted, and one extra character is rejected
    # before any database write.
    accepted_title = await board_client.post(
        "/api/board/posts",
        json={"title": "t" * BOARD_TITLE_MAX_LENGTH, "body": "ok"},
    )
    assert accepted_title.status_code == 200
    too_long_title = await board_client.post(
        "/api/board/posts",
        json={"title": "t" * (BOARD_TITLE_MAX_LENGTH + 1), "body": "ok"},
    )
    assert too_long_title.status_code == 422

    accepted_body = await board_client.post(
        "/api/board/posts", json={"body": "b" * BOARD_BODY_MAX_LENGTH}
    )
    assert accepted_body.status_code == 200
    too_long_body = await board_client.post(
        "/api/board/posts", json={"body": "b" * (BOARD_BODY_MAX_LENGTH + 1)}
    )
    assert too_long_body.status_code == 422

    post_id = title_only.json()["post"]["id"]
    accepted_reply = await board_client.post(
        f"/api/board/posts/{post_id}/replies",
        json={"content": "r" * BOARD_REPLY_MAX_LENGTH},
    )
    assert accepted_reply.status_code == 200
    too_long_reply = await board_client.post(
        f"/api/board/posts/{post_id}/replies",
        json={"body": "r" * (BOARD_REPLY_MAX_LENGTH + 1)},
    )
    assert too_long_reply.status_code == 422


async def test_board_cursor_and_latest_order_are_opaque_and_stable(
    board_client: httpx.AsyncClient,
):
    await _login(board_client, "贺泽宇")
    created_ids: list[int] = []
    for index in range(BOARD_DEFAULT_PAGE_SIZE + 2):
        response = await board_client.post(
            "/api/board/posts", json={"body": f"主题 {index}"}
        )
        assert response.status_code == 200
        created_ids.append(response.json()["post"]["id"])

    first = await board_client.get(
        "/api/board", params={"sort": "latest", "limit": 5}
    )
    assert first.status_code == 200
    first_data = first.json()
    assert first_data["total"] == len(created_ids)
    assert [p["id"] for p in first_data["posts"]] == list(reversed(created_ids[-5:]))
    assert first_data["nextCursor"]

    second = await board_client.get(
        "/api/board",
        params={"sort": "latest", "limit": 5, "cursor": first_data["nextCursor"]},
    )
    assert second.status_code == 200
    assert not {
        p["id"] for p in first_data["posts"]
    } & {p["id"] for p in second.json()["posts"]}

    # Cursors are bound to their sort mode; treating a latest cursor as a
    # popular cursor must not silently produce an incoherent page.
    mismatched = await board_client.get(
        "/api/board",
        params={"sort": "popular", "cursor": first_data["nextCursor"]},
    )
    assert mismatched.status_code == 400

    invalid_cursor = await board_client.get(
        "/api/board", params={"cursor": "definitely-not-a-cursor"}
    )
    assert invalid_cursor.status_code == 400
    assert (
        await board_client.get("/api/board", params={"limit": 0})
    ).status_code == 422
    assert (
        await board_client.get("/api/board", params={"limit": 51})
    ).status_code == 422


async def test_board_popular_sort_uses_reply_count_and_aliases(
    board_client: httpx.AsyncClient,
    make_board_client,
):
    await _login(board_client, "贺泽宇")
    posts = []
    for index in range(3):
        response = await board_client.post(
            "/api/board/posts", json={"body": f"热度 {index}"}
        )
        assert response.status_code == 200
        posts.append(response.json()["post"])

    bob = await make_board_client()
    await _login(bob, "马振翔")
    # p0 gets two replies, p1 one, p2 none.  Popular order must be
    # deterministic for equal counts (newer id first), while the alias ``hot``
    # should resolve to the same ordering.
    for post, count in ((posts[0], 2), (posts[1], 1)):
        for index in range(count):
            response = await bob.post(
                f"/api/board/posts/{post['id']}/replies",
                json={"body": f"回复 {index}"},
            )
            assert response.status_code == 200

    popular = await board_client.get(
        "/api/board", params={"sort": "popular", "limit": 3}
    )
    assert popular.status_code == 200
    popular_posts = popular.json()["posts"]
    assert [post["id"] for post in popular_posts] == [
        posts[0]["id"],
        posts[1]["id"],
        posts[2]["id"],
    ]
    assert [post["replyCount"] for post in popular_posts] == [2, 1, 0]

    hot = await board_client.get(
        "/api/board", params={"sort": "hot", "limit": 3}
    )
    assert [post["id"] for post in hot.json()["posts"]] == [
        post["id"] for post in popular_posts
    ]


async def test_board_delete_is_owner_only_and_cascades_replies(
    board_client: httpx.AsyncClient,
    make_board_client,
):
    await _login(board_client, "贺泽宇")
    post = (
        await board_client.post("/api/board/posts", json={"body": "待删除"})
    ).json()["post"]
    bob = await make_board_client()
    await _login(bob, "马振翔")
    reply = (
        await bob.post(
            f"/api/board/posts/{post['id']}/replies", json={"body": "回复"}
        )
    ).json()["reply"]

    # A different user cannot delete either resource or use a spoofed author.
    assert (
        await bob.delete(f"/api/board/posts/{post['id']}")
    ).status_code == 403
    # The post author still does not own another user's reply.
    assert (
        await board_client.delete(f"/api/board/replies/{reply['id']}")
    ).status_code == 403
    assert (
        await board_client.delete(f"/api/board/posts/{post['id']}")
    ).status_code == 200
    assert (
        await board_client.get("/api/board")
    ).json()["posts"] == []

    # Deleting the parent removes its replies and does not leave an orphan
    # visible through the public listing.
    assert (
        await bob.delete(f"/api/board/replies/{reply['id']}")
    ).status_code == 404
    assert (
        await board_client.delete(f"/api/board/posts/{post['id']}")
    ).status_code == 404
