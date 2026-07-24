from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

import pytest

from autonews import localdb
from autonews.models import CandidateItem, NewsRun, ScoreBreakdown


def _item(item_id: str, *, topics: list[str] | None = None) -> CandidateItem:
    return CandidateItem(
        id=item_id,
        title=f"Paper {item_id}",
        url=f"https://example.org/{item_id}",
        source="arxiv",
        source_type="arxiv",
        published_at=datetime(2026, 7, 20, 8, 0, tzinfo=UTC),
        topic_ids=topics or ["ai4s"],
        score=ScoreBreakdown(
            relevance=0.8, novelty=1.0, credibility=0.9, impact=0.7, total=0.85
        ),
        title_zh=f"标题 {item_id}",
        summary_zh="摘要",
        key_points=["要点"],
    )


def _run(run_id: str, items: list[CandidateItem]) -> NewsRun:
    return NewsRun(
        id=run_id,
        generated_at=datetime(2026, 7, 20, 8, 0, tzinfo=UTC),
        since="24h",
        limit=len(items),
        items=items,
        markdown="# 每日前沿速递",
        brief_zh="导读",
    )


async def test_init_web_db_idempotent(tmp_path):
    db = tmp_path / "web.sqlite3"
    await localdb.init_web_db(db)
    await localdb.init_web_db(db)
    assert db.exists()


async def test_save_run_localdb_writes_then_replaces_same_date(tmp_path):
    db = tmp_path / "web.sqlite3"
    date = "2026-07-20"
    await localdb.save_run_localdb(db, date, _run("run-1", [_item("a"), _item("b")]))

    latest = await localdb.get_latest_run(db)
    assert latest is not None
    assert latest["report_date"] == date
    assert latest["run_id"] == "run-1"
    assert latest["brief_zh"] == "导读"
    _, edition = await localdb.list_latest_edition_items(db)
    assert [row["id"] for row in edition] == ["a", "b"]
    assert [row["rank"] for row in edition] == [0, 1]

    # 同日重跑：runs upsert、edition_items 整体替换，items 保留全量
    await localdb.save_run_localdb(db, date, _run("run-2", [_item("b"), _item("c")]))
    latest = await localdb.get_latest_run(db)
    assert latest["run_id"] == "run-2"
    _, edition = await localdb.list_latest_edition_items(db)
    assert [row["id"] for row in edition] == ["b", "c"]
    assert await localdb.get_item(db, "a") is not None


async def test_users_unique_nickname_and_token(tmp_path):
    db = tmp_path / "web.sqlite3"
    await localdb.create_user(db, "alice", token="token-1")
    with pytest.raises(sqlite3.IntegrityError):
        await localdb.create_user(db, "alice", token="token-2")
    with pytest.raises(sqlite3.IntegrityError):
        await localdb.create_user(db, "bob", token="token-1")


async def test_feedback_unique_constraint_idempotent(tmp_path):
    db = tmp_path / "web.sqlite3"
    await localdb.init_web_db(db)
    user = await localdb.create_user(db, "carol", token="token-3")

    assert await localdb.add_feedback(db, user["id"], "item-1", "like") is True
    assert await localdb.add_feedback(db, user["id"], "item-1", "like") is False
    # 不同 signal 不冲突
    assert await localdb.add_feedback(db, user["id"], "item-1", "click") is True
    assert await localdb.remove_feedback(db, user["id"], "item-1", "like") is True
    assert await localdb.remove_feedback(db, user["id"], "item-1", "like") is False
    assert await localdb.list_user_item_feedback(db, user["id"], "item-1") == ["click"]


async def test_edition_page_global_order_and_cursor(tmp_path):
    db = tmp_path / "web.sqlite3"
    await localdb.save_run_localdb(
        db, "2026-07-20", _run("run-new", [_item("n1"), _item("n2")])
    )
    await localdb.save_run_localdb(
        db, "2026-07-19", _run("run-old", [_item("o1"), _item("o2")])
    )

    first = await localdb.list_edition_page(db, after=None, limit=3)
    assert [(row["report_date"], row["id"]) for row in first] == [
        ("2026-07-20", "n1"),
        ("2026-07-20", "n2"),
        ("2026-07-19", "o1"),
    ]
    last = first[-1]
    second = await localdb.list_edition_page(
        db, after=(last["report_date"], last["rank"], last["id"]), limit=3
    )
    assert [(row["report_date"], row["id"]) for row in second] == [("2026-07-19", "o2")]


def test_pick_explore_items_marks_and_skips_selected():
    from autonews.workflow import pick_explore_items

    pool = [_item(f"c{i}") for i in range(5)]
    selected = [pool[0], pool[1]]

    assert pick_explore_items(pool, selected, slots=0) == []
    picks = pick_explore_items(pool, selected, slots=2)
    assert len(picks) == 2
    assert all(item.explore for item in picks)
    assert all(item.id not in {"c0", "c1"} for item in picks)
    # 候选不足时全部取走；无候选时优雅降级
    assert len(pick_explore_items(pool, selected, slots=10)) == 3
    assert pick_explore_items([], [], slots=2) == []


# ---------------------------------------------------------------------------
# 用户主动订阅信息源
# ---------------------------------------------------------------------------


async def test_source_request_create_resolve_list(tmp_path):
    db = tmp_path / "web.sqlite3"
    user = await localdb.create_user(db, "dave", token="token-4")

    request = await localdb.create_source_request(
        db,
        user["id"],
        kind="wechat",
        name="机器之心",
        url=None,
        note="想关注它的每日推送",
        duration="long",
    )
    assert request["status"] == "pending"
    assert request["duration"] == "long"
    assert request["resolution"] is None
    assert request["resolved_at"] is None
    assert request["created_at"]

    resolution = {"action": "add_source", "source_type": "wechat", "feed_url": None}
    resolved = await localdb.resolve_source_request(
        db,
        request["id"],
        status="resolved",
        reply="已加入你的个人信息源",
        resolution=resolution,
    )
    assert resolved["status"] == "resolved"
    assert resolved["reply"] == "已加入你的个人信息源"
    # resolution JSON 往返
    assert resolved["resolution"] == resolution
    assert resolved["resolved_at"]

    # 第二条请求 + list：按 id DESC，limit 生效
    second = await localdb.create_source_request(
        db,
        user["id"],
        kind="site",
        name="OpenAI Blog",
        url="https://openai.com/blog/rss.xml",
        note=None,
        duration="temp",
    )
    requests = await localdb.list_user_source_requests(db, user["id"])
    assert [row["id"] for row in requests] == [second["id"], request["id"]]
    assert [row["id"] for row in await localdb.list_user_source_requests(db, user["id"], limit=1)] == [
        second["id"]
    ]
    # 其他用户看不到
    other = await localdb.create_user(db, "erin", token="token-5")
    assert await localdb.list_user_source_requests(db, other["id"]) == []


async def test_upsert_user_source_idempotent_on_url(tmp_path):
    db = tmp_path / "web.sqlite3"
    user = await localdb.create_user(db, "frank", token="token-6")

    first = await localdb.upsert_user_source(
        db,
        user["id"],
        request_id=None,
        name="OpenAI Blog",
        url="https://openai.com/blog/rss.xml",
        source_type="rss",
        language="en",
        weight=1.0,
        expires_at=None,
    )
    assert first["status"] == "active"
    assert first["source_type"] == "rss"
    assert first["language"] == "en"

    # 同 url 二次 upsert：更新字段、复活 status，不产生重复行
    await localdb.remove_user_source(db, user["id"], first["id"])
    second = await localdb.upsert_user_source(
        db,
        user["id"],
        request_id=7,
        name="OpenAI 博客",
        url="https://openai.com/blog/rss.xml",
        source_type="rss",
        language="zh",
        weight=2.0,
        expires_at=None,
    )
    assert second["id"] == first["id"]
    assert second["name"] == "OpenAI 博客"
    assert second["language"] == "zh"
    assert second["weight"] == 2.0
    assert second["request_id"] == 7
    assert second["status"] == "active"

    sources = await localdb.list_user_sources(db, user["id"])
    assert len(sources) == 1
    assert sources[0]["id"] == first["id"]


async def test_list_active_user_sources_filters_expired(tmp_path):
    db = tmp_path / "web.sqlite3"
    user = await localdb.create_user(db, "grace", token="token-7")
    now = "2026-07-24T08:00:00+00:00"

    permanent = await localdb.upsert_user_source(
        db, user["id"], request_id=None, name="长期源", url="https://a.example/rss",
        source_type="rss", language="zh", weight=None, expires_at=None,
    )
    future = await localdb.upsert_user_source(
        db, user["id"], request_id=None, name="未到期", url="https://b.example/rss",
        source_type="rss", language="zh", weight=None, expires_at="2026-08-01T00:00:00+00:00",
    )
    await localdb.upsert_user_source(
        db, user["id"], request_id=None, name="已到期", url="https://c.example/rss",
        source_type="rss", language="zh", weight=None, expires_at="2026-07-01T00:00:00+00:00",
    )

    active = await localdb.list_active_user_sources(db, now_iso=now)
    assert [row["id"] for row in active] == [permanent["id"], future["id"]]


async def test_mark_user_sources_expired(tmp_path):
    db = tmp_path / "web.sqlite3"
    user = await localdb.create_user(db, "heidi", token="token-8")
    now = "2026-07-24T08:00:00+00:00"

    expired = await localdb.upsert_user_source(
        db, user["id"], request_id=None, name="临时源", url="https://d.example/rss",
        source_type="rss", language="zh", weight=None, expires_at="2026-07-24T08:00:00+00:00",
    )
    await localdb.upsert_user_source(
        db, user["id"], request_id=None, name="未到期", url="https://e.example/rss",
        source_type="rss", language="zh", weight=None, expires_at="2026-08-01T00:00:00+00:00",
    )
    await localdb.upsert_user_source(
        db, user["id"], request_id=None, name="长期源", url="https://f.example/rss",
        source_type="rss", language="zh", weight=None, expires_at=None,
    )

    assert await localdb.mark_user_sources_expired(db, now_iso=now) == 1
    # 幂等：再跑一次没有可过期的行
    assert await localdb.mark_user_sources_expired(db, now_iso=now) == 0

    sources = {row["id"]: row for row in await localdb.list_user_sources(db, user["id"])}
    assert sources[expired["id"]]["status"] == "expired"


async def test_remove_user_source_isolated_by_user(tmp_path):
    db = tmp_path / "web.sqlite3"
    alice = await localdb.create_user(db, "ivan", token="token-9")
    bob = await localdb.create_user(db, "judy", token="token-10")

    source = await localdb.upsert_user_source(
        db, alice["id"], request_id=None, name="私源", url="https://g.example/rss",
        source_type="rss", language="zh", weight=None, expires_at=None,
    )
    # 删别人的源：不命中
    assert await localdb.remove_user_source(db, bob["id"], source["id"]) is False
    assert [row["id"] for row in await localdb.list_user_sources(db, alice["id"])] == [source["id"]]
    # 删自己的源：软删除后不再列出
    assert await localdb.remove_user_source(db, alice["id"], source["id"]) is True
    assert await localdb.list_user_sources(db, alice["id"]) == []


async def test_replace_and_list_user_edition_items(tmp_path):
    db = tmp_path / "web.sqlite3"
    date = "2026-07-24"
    alice = await localdb.create_user(db, "kate", token="token-11")
    bob = await localdb.create_user(db, "leo", token="token-12")

    def _row(item_id: str, rank: int) -> dict:
        row = localdb.item_row_from_candidate(_item(item_id))
        row["rank"] = rank
        return row

    await localdb.replace_user_edition_items(db, date, alice["id"], [_row("u1", 0), _row("u2", 1)])
    await localdb.replace_user_edition_items(db, date, bob["id"], [_row("v1", 0)])

    mine = await localdb.list_user_edition_items(db, date, alice["id"])
    assert [row["id"] for row in mine] == ["u1", "u2"]
    assert [row["rank"] for row in mine] == [0, 1]
    assert all(row["report_date"] == date for row in mine)
    assert mine[0]["title"] == "Paper u1"
    assert mine[0]["topic_ids"] == ["ai4s"]

    # 同日重跑：该用户条目整体替换，其他用户不受影响
    await localdb.replace_user_edition_items(db, date, alice["id"], [_row("u3", 0)])
    mine = await localdb.list_user_edition_items(db, date, alice["id"])
    assert [row["id"] for row in mine] == ["u3"]
    assert [row["id"] for row in await localdb.list_user_edition_items(db, date, bob["id"])] == ["v1"]
    # 个人版条目也 upsert 进了全局 items 表
    assert (await localdb.get_item(db, "u3"))["title_zh"] == "标题 u3"


# ---------------------------------------------------------------------------
# 评论回复与站内通知（含老库平滑迁移）
# ---------------------------------------------------------------------------


async def test_comments_parent_id_migration_on_legacy_db(tmp_path):
    """老库 comments 无 parent_id 列：init_web_db 用 ALTER TABLE 补齐且数据不丢。"""

    db = tmp_path / "web.sqlite3"
    # 手工建一个升级前 schema 的老库
    connection = sqlite3.connect(db)
    connection.executescript(
        """
        CREATE TABLE comments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            item_id TEXT NOT NULL,
            body TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        INSERT INTO comments (user_id, item_id, body, created_at)
        VALUES (1, 'item-1', '老评论', '2026-07-01T00:00:00+00:00');
        """
    )
    connection.commit()
    connection.close()

    await localdb.init_web_db(db)
    # 幂等：再跑一次不报错
    await localdb.init_web_db(db)

    connection = sqlite3.connect(db)
    columns = {row[1] for row in connection.execute("PRAGMA table_info(comments)")}
    assert "parent_id" in columns
    row = connection.execute(
        "SELECT body, parent_id FROM comments WHERE item_id = 'item-1'"
    ).fetchone()
    assert row == ("老评论", None)
    tables = {row[0] for row in connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
    )}
    assert "notifications" in tables
    connection.close()


async def test_comment_reply_and_count_queries(tmp_path):
    db = tmp_path / "web.sqlite3"
    await localdb.init_web_db(db)
    alice = await localdb.create_user(db, "mike", token="token-20")
    bob = await localdb.create_user(db, "nina", token="token-21")

    top = await localdb.add_comment(db, alice["id"], "item-1", "顶层")
    reply = await localdb.add_comment(
        db, bob["id"], "item-1", "回复", parent_id=top["id"]
    )
    await localdb.add_comment(db, alice["id"], "item-2", "别的条目")

    parent = await localdb.get_comment(db, top["id"])
    assert parent is not None
    assert parent["nickname"] == "mike"
    assert parent["item_id"] == "item-1"
    assert parent["parent_id"] is None
    assert await localdb.get_comment(db, 9999) is None

    comments = await localdb.list_comments(db, "item-1")
    assert [row["id"] for row in comments] == [top["id"], reply["id"]]
    assert comments[0]["parent_id"] is None
    assert comments[0]["reply_to_nickname"] is None
    assert comments[1]["parent_id"] == top["id"]
    assert comments[1]["reply_to_nickname"] == "mike"

    # item_stats 的 comment_count 含回复
    stats = await localdb.item_stats(db, ["item-1", "item-2", "item-3"])
    assert stats["item-1"]["comment_count"] == 2
    assert stats["item-2"]["comment_count"] == 1
    assert stats["item-3"]["comment_count"] == 0


async def test_notifications_add_list_mark_read(tmp_path):
    db = tmp_path / "web.sqlite3"
    await localdb.save_run_localdb(db, "2026-07-20", _run("run-1", [_item("a")]))
    alice = await localdb.create_user(db, "olivia", token="token-22")

    first = await localdb.add_notification(
        db, alice["id"], type="comment_reply", item_id="a",
        comment_id=11, actor_nickname="bob", excerpt="回复一",
    )
    second = await localdb.add_notification(
        db, alice["id"], type="comment_reply", item_id="a",
        comment_id=12, actor_nickname="carol", excerpt="回复二",
    )
    # 别的用户的通知不混进来
    bob = await localdb.create_user(db, "pete", token="token-23")
    await localdb.add_notification(
        db, bob["id"], type="comment_reply", item_id="a",
        comment_id=13, actor_nickname="olivia", excerpt="给别人的",
    )

    rows, unread = await localdb.list_notifications(db, alice["id"])
    assert unread == 2
    # 最新在前，附条目标题
    assert [row["id"] for row in rows] == [second["id"], first["id"]]
    assert rows[0]["item_title"] == "Paper a"
    assert rows[0]["actor_nickname"] == "carol"
    assert rows[0]["read_at"] is None

    # 按 ids 标已读：只影响自己的指定行
    assert await localdb.mark_notifications_read(db, alice["id"], [first["id"]]) == 1
    _, unread = await localdb.list_notifications(db, alice["id"])
    assert unread == 1
    # 重复标已读是空操作
    assert await localdb.mark_notifications_read(db, alice["id"], [first["id"]]) == 0

    # 全部标已读
    assert await localdb.mark_notifications_read(db, alice["id"]) == 1
    rows, unread = await localdb.list_notifications(db, alice["id"])
    assert unread == 0
    assert all(row["read_at"] is not None for row in rows)
    # bob 的通知不受影响
    _, bob_unread = await localdb.list_notifications(db, bob["id"])
    assert bob_unread == 1
