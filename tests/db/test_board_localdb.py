"""Data-layer invariants for site-wide discussion threads."""

from __future__ import annotations

import sqlite3

import pytest

from autonews.db import localdb


async def _users(db):
    alice = await localdb.create_user(db, "贺泽宇", token=localdb.new_user_token())
    bob = await localdb.create_user(db, "马振翔", token=localdb.new_user_token())
    return alice, bob


async def test_board_rows_are_removed_with_deleted_user_without_orphans(tmp_path):
    db = tmp_path / "board.sqlite3"
    await localdb.init_web_db(db)
    alice, bob = await _users(db)

    alice_post = await localdb.create_board_post(
        db, alice["id"], title="Alice", body="主题"
    )
    # Bob's reply belongs to Alice's thread and should disappear with that
    # thread; Bob's independent thread must survive the account deletion.
    await localdb.create_board_reply(
        db, bob["id"], alice_post["id"], body="回复 Alice"
    )
    bob_post = await localdb.create_board_post(db, bob["id"], body="Bob 的主题")
    alice_reply = await localdb.create_board_reply(
        db, alice["id"], bob_post["id"], body="Alice 的回复"
    )
    bob_child = await localdb.create_board_reply(
        db,
        bob["id"],
        bob_post["id"],
        body="Bob 定向回复 Alice",
        parent_id=alice_reply["id"],
    )

    assert await localdb.delete_user(db, alice["id"])
    rows, total = await localdb.list_board_posts(db)
    assert total == 1
    assert [row["id"] for row in rows] == [bob_post["id"]]
    surviving_replies = await localdb.list_board_replies(db, bob_post["id"])
    assert [reply["id"] for reply in surviving_replies] == [bob_child["id"]]
    assert surviving_replies[0]["parent_id"] is None
    assert surviving_replies[0]["reply_to_nickname"] is None
    assert await localdb.get_board_reply(db, alice_reply["id"]) is None
    assert await localdb.get_board_post(db, alice_post["id"]) is None


@pytest.mark.parametrize(
    ("field", "maximum"),
    [
        ("title", localdb.BOARD_TITLE_MAX_LENGTH),
        ("body", localdb.BOARD_BODY_MAX_LENGTH),
    ],
)
async def test_board_data_layer_normalizes_and_enforces_limits(tmp_path, field, maximum):
    db = tmp_path / "board.sqlite3"
    await localdb.init_web_db(db)
    alice, _bob = await _users(db)

    kwargs = {"body": "正文"}
    kwargs[field] = f"  {'x' * maximum}  "
    post = await localdb.create_board_post(db, alice["id"], **kwargs)
    assert len(post[field]) == maximum
    assert post[field] == "x" * maximum

    too_long = {"body": "正文"}
    too_long[field] = "x" * (maximum + 1)
    with pytest.raises(ValueError):
        await localdb.create_board_post(db, alice["id"], **too_long)

    reply = await localdb.create_board_reply(
        db,
        alice["id"],
        post["id"],
        body=f"  {'r' * localdb.BOARD_REPLY_MAX_LENGTH}  ",
    )
    assert reply["body"] == "r" * localdb.BOARD_REPLY_MAX_LENGTH
    with pytest.raises(ValueError):
        await localdb.create_board_reply(
            db,
            alice["id"],
            post["id"],
            body="r" * (localdb.BOARD_REPLY_MAX_LENGTH + 1),
        )


async def test_board_reply_parent_column_migrates_without_losing_legacy_rows(tmp_path):
    db = tmp_path / "legacy-board.sqlite3"
    await localdb.init_web_db(db)
    alice, _bob = await _users(db)
    post = await localdb.create_board_post(db, alice["id"], body="主题")
    reply = await localdb.create_board_reply(
        db, alice["id"], post["id"], body="迁移前回复"
    )

    # Rebuild only board_replies in its pre-parent_id shape, while retaining a
    # real row. Startup must add the nullable column and index idempotently.
    with sqlite3.connect(db) as connection:
        connection.executescript(
            """
            DROP INDEX board_replies_post_idx;
            DROP INDEX board_replies_user_idx;
            DROP INDEX board_replies_parent_idx;
            ALTER TABLE board_replies RENAME TO board_replies_legacy;
            CREATE TABLE board_replies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                post_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                body TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            INSERT INTO board_replies (id, post_id, user_id, body, created_at)
            SELECT id, post_id, user_id, body, created_at
            FROM board_replies_legacy;
            DROP TABLE board_replies_legacy;
            """
        )

    await localdb.init_web_db(db)
    await localdb.init_web_db(db)

    migrated = await localdb.get_board_reply(db, reply["id"])
    assert migrated is not None
    assert migrated["body"] == "迁移前回复"
    assert migrated["parent_id"] is None
    assert migrated["reply_to_nickname"] is None
    with sqlite3.connect(db) as connection:
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(board_replies)")
        }
        indexes = {
            row[1] for row in connection.execute("PRAGMA index_list(board_replies)")
        }
    assert "parent_id" in columns
    assert "board_replies_parent_idx" in indexes


async def test_deleting_reply_detaches_children_and_cleans_board_notifications(tmp_path):
    db = tmp_path / "reply-delete.sqlite3"
    await localdb.init_web_db(db)
    alice, bob = await _users(db)
    carol = await localdb.create_user(db, "周元桢", token=localdb.new_user_token())
    post = await localdb.create_board_post(db, alice["id"], body="主题")
    parent = await localdb.create_board_reply(
        db, bob["id"], post["id"], body="顶层回复"
    )
    child = await localdb.create_board_reply(
        db,
        carol["id"],
        post["id"],
        body="定向回复",
        parent_id=parent["id"],
    )

    assert (await localdb.list_notifications(db, alice["id"]))[1] == 1
    bob_notifications, bob_unread = await localdb.list_notifications(db, bob["id"])
    assert bob_unread == 1
    assert bob_notifications[0]["metadata"]["parentId"] == parent["id"]

    assert await localdb.delete_board_reply(db, parent["id"], bob["id"])
    stored_child = await localdb.get_board_reply(db, child["id"])
    assert stored_child is not None
    assert stored_child["parent_id"] is None
    assert stored_child["reply_to_nickname"] is None
    assert (await localdb.list_notifications(db, alice["id"]))[0] == []
    bob_notifications, bob_unread = await localdb.list_notifications(db, bob["id"])
    assert bob_unread == 1
    assert bob_notifications[0]["comment_id"] == child["id"]
    assert bob_notifications[0]["metadata"]["parentId"] is None

    assert await localdb.delete_board_post(db, post["id"], alice["id"])
    assert (await localdb.list_notifications(db, bob["id"]))[0] == []


async def test_deleting_post_author_removes_other_authors_dead_board_deep_links(tmp_path):
    db = tmp_path / "author-delete.sqlite3"
    await localdb.init_web_db(db)
    alice, bob = await _users(db)
    carol = await localdb.create_user(db, "周元桢", token=localdb.new_user_token())
    post = await localdb.create_board_post(db, alice["id"], body="即将删除的主题")
    parent = await localdb.create_board_reply(
        db, bob["id"], post["id"], body="Bob 回复"
    )
    child = await localdb.create_board_reply(
        db,
        carol["id"],
        post["id"],
        body="Carol 回复 Bob",
        parent_id=parent["id"],
    )
    bob_notifications, _ = await localdb.list_notifications(db, bob["id"])
    assert bob_notifications[0]["comment_id"] == child["id"]

    assert await localdb.delete_user(db, alice["id"])
    assert await localdb.get_board_post(db, post["id"]) is None
    assert await localdb.get_board_reply(db, parent["id"]) is None
    assert await localdb.get_board_reply(db, child["id"]) is None
    assert (await localdb.list_notifications(db, bob["id"]))[0] == []


async def test_comment_id_collision_does_not_delete_unrelated_board_notification(tmp_path):
    db = tmp_path / "notification-id-collision.sqlite3"
    await localdb.init_web_db(db)
    alice, bob = await _users(db)
    carol = await localdb.create_user(db, "周元桢", token=localdb.new_user_token())
    post = await localdb.create_board_post(db, bob["id"], body="Bob 的主题")
    reply = await localdb.create_board_reply(
        db, carol["id"], post["id"], body="Carol 回复"
    )

    # Article comments and board replies use independent integer sequences.
    # Deleting Alice's colliding article comment must not remove Bob's board
    # notification whose comment_id intentionally stores a board reply id.
    with sqlite3.connect(db) as connection:
        connection.execute(
            """
            INSERT INTO comments (id, user_id, item_id, body, created_at)
            VALUES (?, ?, 'legacy-item', 'Alice comment', ?)
            """,
            (reply["id"], alice["id"], "2026-08-18T00:00:00+00:00"),
        )

    assert await localdb.delete_user(db, alice["id"])
    notifications, unread = await localdb.list_notifications(db, bob["id"])
    assert unread == 1
    assert notifications[0]["type"] == "board_reply"
    assert notifications[0]["comment_id"] == reply["id"]
