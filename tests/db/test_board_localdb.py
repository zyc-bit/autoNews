"""Data-layer invariants for site-wide discussion threads."""

from __future__ import annotations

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

    assert await localdb.delete_user(db, alice["id"])
    rows, total = await localdb.list_board_posts(db)
    assert total == 1
    assert [row["id"] for row in rows] == [bob_post["id"]]
    assert await localdb.list_board_replies(db, bob_post["id"]) == []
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
