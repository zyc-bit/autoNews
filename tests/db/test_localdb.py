from __future__ import annotations

import asyncio
import sqlite3
from datetime import UTC, date, datetime

import pytest

from autonews.db import localdb
from autonews.core.exceptions import StaleContentError
from autonews.core.models import CandidateItem, NewsRun, ScoreBreakdown
from autonews.web.nickname_policy import NicknamePolicyError


def _item(
    item_id: str,
    *,
    topics: list[str] | None = None,
    image_url: str | None = None,
    image_alt: str | None = None,
    image_source: str | None = None,
) -> CandidateItem:
    return CandidateItem(
        id=item_id,
        title=f"Paper {item_id}",
        url=f"https://example.org/{item_id}",
        source="arxiv",
        source_type="arxiv",
        image_url=image_url,
        image_alt=image_alt,
        image_source=image_source,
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


async def test_items_image_columns_migrate_on_legacy_db(tmp_path):
    db = tmp_path / "web.sqlite3"
    connection = sqlite3.connect(db)
    connection.executescript(
        """
        CREATE TABLE items (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            url TEXT NOT NULL,
            source TEXT,
            source_type TEXT,
            published_at TEXT,
            authors_json TEXT,
            topic_ids_json TEXT,
            title_zh TEXT,
            summary_zh TEXT,
            body_zh TEXT,
            category TEXT,
            key_points_json TEXT,
            score_json TEXT,
            total_score REAL,
            doi TEXT,
            arxiv_id TEXT,
            evidence_urls_json TEXT,
            reasons_json TEXT,
            risk_flags_json TEXT,
            analysis_confidence REAL,
            explore INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE edition_items (
            report_date TEXT NOT NULL,
            item_id TEXT NOT NULL,
            rank INTEGER NOT NULL,
            PRIMARY KEY (report_date, item_id)
        );
        INSERT INTO items (id, title, url)
        VALUES ('legacy-item', '旧条目', 'https://example.org/legacy');
        INSERT INTO edition_items (report_date, item_id, rank)
        VALUES ('2026-06-28', 'legacy-item', 0);
        """
    )
    connection.commit()
    connection.close()

    await localdb.init_web_db(db)
    await localdb.init_web_db(db)

    connection = sqlite3.connect(db)
    columns = {row[1] for row in connection.execute("PRAGMA table_info(items)")}
    row = connection.execute(
        """
        SELECT title, image_url, image_alt, image_source, last_seen_date
        FROM items WHERE id = ?
        """,
        ("legacy-item",),
    ).fetchone()
    connection.close()
    assert {"image_url", "image_alt", "image_source"} <= columns
    assert row == ("旧条目", None, None, None, "2026-06-28")


async def test_init_web_db_is_safe_under_concurrent_cold_start(tmp_path):
    db = tmp_path / "web.sqlite3"
    await asyncio.gather(*(localdb.init_web_db(db) for _ in range(20)))
    connection = sqlite3.connect(db)
    tables = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    connection.close()
    assert {"users", "canonical_sources", "user_interest_subscriptions"} <= tables


def test_init_web_db_lock_is_scoped_to_event_loop(tmp_path):
    db = tmp_path / "web.sqlite3"

    async def initialize_concurrently():
        await asyncio.gather(*(localdb.init_web_db(db) for _ in range(5)))

    asyncio.run(initialize_concurrently())
    asyncio.run(initialize_concurrently())
    assert db.exists()


async def test_save_run_localdb_writes_then_replaces_same_date(tmp_path):
    db = tmp_path / "web.sqlite3"
    date = "2026-07-20"
    item_with_image = _item(
        "a",
        image_url="https://images.example.org/a.jpg",
        image_alt="Figure 1",
        image_source="arxiv_figure",
    )
    await localdb.save_run_localdb(db, date, _run("run-1", [item_with_image, _item("b")]))

    latest = await localdb.get_latest_run(db)
    assert latest is not None
    assert latest["report_date"] == date
    assert latest["run_id"] == "run-1"
    assert latest["brief_zh"] == "导读"
    _, edition = await localdb.list_latest_edition_items(db)
    assert [row["id"] for row in edition] == ["a", "b"]
    assert [row["rank"] for row in edition] == [0, 1]
    assert edition[0]["image_url"] == "https://images.example.org/a.jpg"
    assert edition[0]["image_alt"] == "Figure 1"
    assert edition[0]["image_source"] == "arxiv_figure"
    assert edition[1]["image_url"] is None

    # 同日重跑：runs upsert、edition_items 整体替换，items 保留全量
    await localdb.save_run_localdb(db, date, _run("run-2", [_item("b"), _item("c")]))
    latest = await localdb.get_latest_run(db)
    assert latest["run_id"] == "run-2"
    _, edition = await localdb.list_latest_edition_items(db)
    assert [row["id"] for row in edition] == ["b", "c"]
    assert await localdb.get_item(db, "a") is not None


async def test_cleanup_uses_last_seen_date_and_strict_30_day_boundary(tmp_path):
    db = tmp_path / "web.sqlite3"
    old = _item("old").model_copy(
        update={"published_at": datetime(2050, 1, 1, tzinfo=UTC)}
    )
    edge = _item("edge").model_copy(
        update={"published_at": datetime(2020, 1, 1, tzinfo=UTC)}
    )
    resurfaced = _item("resurfaced").model_copy(
        update={"published_at": datetime(2020, 1, 1, tzinfo=UTC)}
    )

    await localdb.save_run_localdb(db, "2026-06-28", _run("old-run", [old, resurfaced]))
    await localdb.save_run_localdb(db, "2026-06-29", _run("edge-run", [edge]))
    # The same old publication appears again recently. The retention clock
    # follows its latest edition date, not the article's published_at value.
    await localdb.save_run_localdb(
        db, "2026-07-20", _run("recent-run", [resurfaced])
    )

    result = await localdb.cleanup_stale_content(
        db,
        retention_days=30,
        as_of=date(2026, 7, 29),
    )

    assert result.cutoff_date == date(2026, 6, 29)
    assert result.items_deleted == 1
    assert result.runs_scrubbed == 1
    assert await localdb.get_item(db, "old") is None
    assert await localdb.get_item(db, "edge") is not None
    assert await localdb.get_item(db, "resurfaced") is not None
    with sqlite3.connect(db) as connection:
        old_run_payload = connection.execute(
            """
            SELECT summary_markdown, brief_zh, metadata_json
            FROM runs WHERE report_date = '2026-06-28'
            """
        ).fetchone()
    assert old_run_payload == (None, None, "{}")


async def test_cleanup_interaction_events_have_independent_rolling_retention(
    tmp_path,
):
    db = tmp_path / "web.sqlite3"
    await localdb.save_run_localdb(
        db, "2026-06-28", _run("old-run", [_item("doomed")])
    )
    await localdb.save_run_localdb(
        db, "2026-06-29", _run("edge-run", [_item("retained")])
    )
    user = await localdb.create_user(db, "event-cleanup", token="event-cleanup-token")
    fresh_doomed = await localdb.record_interaction_event(
        db, user["id"], "doomed", "expand", require_item=True
    )
    expired_retained = await localdb.record_interaction_event(
        db, user["id"], "retained", "expand", require_item=True
    )
    boundary_retained = await localdb.record_interaction_event(
        db, user["id"], "retained", "expand", require_item=True
    )
    with sqlite3.connect(db) as connection:
        connection.executemany(
            "UPDATE interaction_events SET created_at = ? WHERE id = ?",
            [
                ("2026-07-20T00:00:00+00:00", fresh_doomed),
                ("2026-06-29T11:59:59+00:00", expired_retained),
                ("2026-06-29T12:00:00+00:00", boundary_retained),
            ],
        )
        connection.commit()

    result = await localdb.cleanup_stale_content(
        db,
        as_of=datetime(2026, 7, 29, 12, 0, tzinfo=UTC),
    )

    assert result.items_deleted == 1
    assert result.interaction_events_deleted == 1
    assert await localdb.get_item(db, "doomed") is None
    assert await localdb.get_item(db, "retained") is not None
    with sqlite3.connect(db) as connection:
        events = connection.execute(
            "SELECT id, item_id FROM interaction_events ORDER BY id"
        ).fetchall()
    # The fresh event survives its item's eviction; the event exactly on the
    # rolling cutoff also survives. Only the independently stale event goes.
    assert events == [
        (fresh_doomed, "doomed"),
        (boundary_retained, "retained"),
    ]


async def test_cleanup_prunes_30_day_events_even_without_item_candidates(tmp_path):
    db = tmp_path / "web.sqlite3"
    await localdb.save_run_localdb(
        db, "2026-07-23", _run("recent-run", [_item("retained")])
    )
    user = await localdb.create_user(db, "event-only-cleanup", token="event-only-token")
    expired_event_id = await localdb.record_interaction_event(
        db, user["id"], "retained", "expand", require_item=True
    )
    younger_event_id = await localdb.record_interaction_event(
        db, user["id"], "retained", "expand", require_item=True
    )
    with sqlite3.connect(db) as connection:
        connection.executemany(
            "UPDATE interaction_events SET created_at = ? WHERE id = ?",
            [
                ("2026-06-28T00:00:00+00:00", expired_event_id),
                ("2026-07-10T00:00:00+00:00", younger_event_id),
            ],
        )
        connection.commit()

    # A custom article-retention window must not change the fixed 30-day raw
    # event policy. There are no item candidates, so this also covers the
    # cleanup function's early-return branch.
    result = await localdb.cleanup_stale_content(
        db,
        retention_days=7,
        as_of=datetime(2026, 7, 29, 12, 0, tzinfo=UTC),
    )

    assert result.items_deleted == 0
    assert result.interaction_events_deleted == 1
    assert result.related_rows_deleted == 1
    assert await localdb.get_item(db, "retained") is not None
    with sqlite3.connect(db) as connection:
        events = connection.execute(
            "SELECT id, created_at FROM interaction_events"
        ).fetchall()
    # Nineteen days old is outside the custom 7-day *content* window but must
    # stay inside the event table's fixed 30-day window.
    assert events == [(younger_event_id, "2026-07-10T00:00:00+00:00")]


async def test_cleanup_removes_dependents_but_preserves_any_like_or_favorite(tmp_path):
    db = tmp_path / "web.sqlite3"
    doomed = _item("doomed")
    liked = _item("liked")
    favorited = _item("favorited")
    survivor = _item("survivor")
    await localdb.save_run_localdb(
        db,
        "2026-06-28",
        _run("old-run", [doomed, liked, favorited]),
    )
    await localdb.save_run_localdb(
        db,
        "2026-06-29",
        _run("edge-run", [survivor]),
    )

    alice = await localdb.create_user(db, "cleanup-alice", token="cleanup-alice-token")
    bob = await localdb.create_user(db, "cleanup-bob", token="cleanup-bob-token")
    await localdb.replace_user_edition_items(
        db,
        "2026-06-28",
        alice["id"],
        [
            {**localdb.item_row_from_candidate(doomed), "rank": 0},
            {**localdb.item_row_from_candidate(liked), "rank": 1},
        ],
    )

    # Only like/favorite protect. Click, dislike, comments, and notifications
    # are dependent data and must disappear with an old unprotected item.
    await localdb.add_feedback(db, alice["id"], "doomed", "click")
    await localdb.add_feedback(db, alice["id"], "doomed", "dislike")
    await localdb.add_feedback(db, alice["id"], "survivor", "click")
    await localdb.add_feedback(db, bob["id"], "liked", "like")
    await localdb.set_favorite(db, bob["id"], "favorited", on=True)
    comment = await localdb.add_comment(db, alice["id"], "doomed", "old comment")
    await localdb.add_notification(
        db,
        bob["id"],
        type="comment_reply",
        item_id="doomed",
        comment_id=comment["id"],
        actor_nickname=alice["nickname"],
        excerpt="old comment",
    )
    await localdb.rebuild_user_topic_weights(
        db, alice["id"], ema_lambda=localdb.FEEDBACK_EMA_LAMBDA
    )
    with sqlite3.connect(db) as connection:
        connection.execute(
            """
            UPDATE users
            SET profile_text = 'mentions doomed',
                profile_updated_at = '2026-07-01T00:00:00+00:00',
                profile_feedback_cursor = 3
            WHERE id = ?
            """,
            (alice["id"],),
        )
        connection.commit()

    result = await localdb.cleanup_stale_content(
        db,
        as_of=date(2026, 7, 29),
    )

    assert result.items_deleted == 1
    assert result.feedback_deleted == 2
    assert result.comments_deleted == 1
    assert result.notifications_deleted == 1
    assert result.edition_items_deleted == 1
    assert result.user_edition_items_deleted == 1
    assert await localdb.get_item(db, "doomed") is None
    assert await localdb.get_item(db, "liked") is not None
    assert await localdb.get_item(db, "favorited") is not None

    with sqlite3.connect(db) as connection:
        for table in (
            "items",
            "edition_items",
            "user_edition_items",
            "feedback",
            "favorites",
            "comments",
            "notifications",
        ):
            count = connection.execute(
                f"SELECT COUNT(*) FROM {table} WHERE item_id = ?"
                if table != "items"
                else "SELECT COUNT(*) FROM items WHERE id = ?",
                ("doomed",),
            ).fetchone()[0]
            assert count == 0, table
        user_edition_count = connection.execute(
            """
            SELECT item_count FROM user_editions
            WHERE report_date = '2026-06-28' AND user_id = ?
            """,
            (alice["id"],),
        ).fetchone()[0]
        profile = connection.execute(
            """
            SELECT profile_text, profile_updated_at, profile_feedback_cursor
            FROM users WHERE id = ?
            """,
            (alice["id"],),
        ).fetchone()
    assert user_edition_count == 1
    assert profile == (None, None, 0)
    weights = await localdb.list_user_topic_weights(db, alice["id"])
    assert weights == [
        {
            "topic_id": "ai4s",
            "weight": pytest.approx(0.06),
            "n": 1,
            "updated_at": weights[0]["updated_at"],
        }
    ]

    again = await localdb.cleanup_stale_content(db, as_of=date(2026, 7, 29))
    assert again.items_deleted == 0
    assert again.related_rows_deleted == 0


async def test_users_unique_nickname_and_token(tmp_path):
    db = tmp_path / "web.sqlite3"
    await localdb.create_user(db, "alice", token="token-1")
    with pytest.raises(sqlite3.IntegrityError):
        await localdb.create_user(db, "alice", token="token-2")
    with pytest.raises(sqlite3.IntegrityError):
        await localdb.create_user(db, "bob", token="token-1")


async def test_create_user_rejects_reserved_nickname(tmp_path):
    db = tmp_path / "web.sqlite3"
    with pytest.raises(NicknamePolicyError):
        await localdb.create_user(db, "宇常", token="token-reserved")
    assert not db.exists()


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


async def test_init_backfills_legacy_click_event_once(tmp_path):
    db = tmp_path / "web.sqlite3"
    with sqlite3.connect(db) as connection:
        connection.executescript(
            """
            CREATE TABLE users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nickname TEXT UNIQUE NOT NULL,
                token TEXT UNIQUE NOT NULL,
                profile_text TEXT,
                profile_updated_at TEXT,
                profile_feedback_cursor INTEGER NOT NULL DEFAULT 0,
                is_admin INTEGER NOT NULL DEFAULT 0,
                avatar_version TEXT,
                created_at TEXT NOT NULL
            );
            CREATE TABLE feedback (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                item_id TEXT NOT NULL,
                signal TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE (user_id, item_id, signal)
            );
            INSERT INTO users (id, nickname, token, created_at)
            VALUES (1, 'legacy-click', 'legacy-click-token',
                    '2026-07-20T00:00:00+00:00');
            """
        )
        connection.executemany(
            """
            INSERT INTO feedback (user_id, item_id, signal, created_at)
            VALUES (1, ?, 'click', ?)
            """,
            [
                ("legacy-item", datetime.now(UTC).isoformat()),
                ("expired-item", "2020-01-01T00:00:00+00:00"),
            ],
        )
        connection.commit()

    # The old database has click feedback but no interaction_events table.
    await localdb.init_web_db(db)
    await localdb.init_web_db(db)

    with sqlite3.connect(db) as connection:
        feedback = connection.execute(
            """
            SELECT id, created_at FROM feedback
            WHERE signal = 'click' AND item_id = 'legacy-item'
            """
        ).fetchone()
        events = connection.execute(
            """
            SELECT user_id, item_id, event_type, created_at, legacy_feedback_id
            FROM interaction_events
            """
        ).fetchall()
        indexes = {
            row[1] for row in connection.execute("PRAGMA index_list(interaction_events)")
        }
    assert events == [
        (
            1,
            "legacy-item",
            "original_open",
            feedback[1],
            feedback[0],
        )
    ]
    assert {
        "interaction_events_created_idx",
        "interaction_events_user_type_created_idx",
    } <= indexes


async def test_original_open_raw_events_and_weak_signal_share_one_transaction(
    tmp_path,
):
    db = tmp_path / "web.sqlite3"
    await localdb.save_run_localdb(db, "2026-07-20", _run("run", [_item("item-1")]))
    user = await localdb.create_user(db, "raw-click", token="raw-click-token")

    assert await localdb.record_original_open(
        db, user["id"], "item-1", require_item=True
    ) is True
    assert await localdb.record_original_open(
        db, user["id"], "item-1", require_item=True
    ) is False

    with sqlite3.connect(db) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM interaction_events WHERE event_type = 'original_open'"
        ).fetchone()[0] == 2
        assert connection.execute(
            "SELECT COUNT(*) FROM feedback WHERE signal = 'click'"
        ).fetchone()[0] == 1
    weights = await localdb.list_user_topic_weights(db, user["id"])
    assert [(row["topic_id"], row["weight"], row["n"]) for row in weights] == [
        ("ai4s", pytest.approx(0.06), 1)
    ]


async def test_original_open_rolls_back_event_and_feedback_when_rebuild_fails(
    tmp_path, monkeypatch
):
    db = tmp_path / "web.sqlite3"
    await localdb.save_run_localdb(db, "2026-07-20", _run("run", [_item("item-1")]))
    user = await localdb.create_user(db, "failed-click", token="failed-click-token")

    async def fail_rebuild(*_args, **_kwargs):
        raise RuntimeError("rebuild failed")

    monkeypatch.setattr(
        localdb, "_rebuild_user_topic_weights_in_connection", fail_rebuild
    )
    with pytest.raises(RuntimeError, match="rebuild failed"):
        await localdb.record_original_open(
            db, user["id"], "item-1", require_item=True
        )

    with sqlite3.connect(db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM interaction_events").fetchone()[
            0
        ] == 0
        assert connection.execute("SELECT COUNT(*) FROM feedback").fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM user_topic_weights"
        ).fetchone()[0] == 0


async def test_raw_interactions_do_not_recreate_deleted_user_data(tmp_path):
    db = tmp_path / "web.sqlite3"
    await localdb.save_run_localdb(db, "2026-07-20", _run("run", [_item("item-1")]))
    user = await localdb.create_user(db, "deleted-event", token="deleted-event-token")
    assert await localdb.delete_user(db, user["id"]) is True

    assert await localdb.record_original_open(
        db, user["id"], "item-1", require_item=True
    ) is None
    assert await localdb.record_interaction_event(
        db, user["id"], "item-1", "expand", require_item=True
    ) is None

    with sqlite3.connect(db) as connection:
        for table in ("interaction_events", "feedback", "user_topic_weights"):
            assert connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


async def test_interaction_write_recheck_prevents_post_cleanup_orphans(tmp_path):
    db = tmp_path / "web.sqlite3"
    await localdb.init_web_db(db)
    user = await localdb.create_user(db, "retention-race", token="retention-race-token")

    with pytest.raises(StaleContentError):
        await localdb.add_feedback(
            db,
            user["id"],
            "already-cleaned",
            "like",
            require_item=True,
        )
    with pytest.raises(StaleContentError):
        await localdb.set_favorite(
            db,
            user["id"],
            "already-cleaned",
            on=True,
            require_item=True,
        )
    with pytest.raises(StaleContentError):
        await localdb.record_interaction_event(
            db,
            user["id"],
            "already-cleaned",
            "expand",
            require_item=True,
        )
    with pytest.raises(StaleContentError):
        await localdb.record_original_open(
            db,
            user["id"],
            "already-cleaned",
            require_item=True,
        )

    with sqlite3.connect(db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM feedback").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM favorites").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM interaction_events").fetchone()[
            0
        ] == 0


async def test_like_dislike_switch_is_atomic_under_concurrency(tmp_path):
    db = tmp_path / "web.sqlite3"
    await localdb.init_web_db(db)
    user = await localdb.create_user(db, "atomic-feedback", token="atomic-token")

    await asyncio.gather(
        localdb.set_user_feedback(db, user["id"], "item-1", "like", on=True),
        localdb.set_user_feedback(db, user["id"], "item-1", "dislike", on=True),
    )

    signals = await localdb.list_user_item_feedback(db, user["id"], "item-1")
    assert len(set(signals) & {"like", "dislike"}) == 1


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
    from autonews.pipeline.workflow import pick_explore_items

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


def test_explore_items_are_reserved_inside_daily_limit():
    from autonews.pipeline.workflow import fit_explore_within_limit

    selected = [_item(f"selected-{index}") for index in range(30)]
    explores = [_item("explore-1"), _item("explore-2")]

    result = fit_explore_within_limit(selected, explores, limit=30)

    assert len(result) == 30
    assert [item.id for item in result[-2:]] == ["explore-1", "explore-2"]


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


async def test_canonical_source_is_shared_across_users(tmp_path):
    db = tmp_path / "web.sqlite3"
    alice = await localdb.create_user(db, "source-alice", token="source-token-1")
    bob = await localdb.create_user(db, "source-bob", token="source-token-2")

    first = await localdb.upsert_user_source(
        db,
        alice["id"],
        request_id=None,
        name="Example Feed",
        url=" HTTPS://Example.ORG:443/feed?token=AbC#latest ",
        source_type="rss",
        language="en",
        weight=None,
        expires_at=None,
    )
    second = await localdb.upsert_user_source(
        db,
        bob["id"],
        request_id=None,
        name="同一个源",
        url="https://example.org/feed?token=AbC",
        source_type="rss",
        language="zh",
        weight=2.0,
        expires_at=None,
    )

    assert first["source_id"] == second["source_id"]
    assert first["canonical_url"] == "https://example.org/feed?token=AbC"
    assert second["canonical_url"] == first["canonical_url"]
    # Identity normalization never rewrites the verified URL used for fetching.
    assert first["url"] == "HTTPS://Example.ORG:443/feed?token=AbC#latest"
    assert second["url"] == "https://example.org/feed?token=AbC"
    assert first["canonical_fetch_url"].endswith("/feed?token=AbC#latest")
    assert second["canonical_fetch_url"] == second["url"]
    connection = sqlite3.connect(db)
    assert connection.execute("SELECT COUNT(*) FROM canonical_sources").fetchone()[0] == 1
    connection.close()


async def test_legacy_user_sources_migrate_and_backfill_canonical_id(tmp_path):
    db = tmp_path / "legacy.sqlite3"
    connection = sqlite3.connect(db)
    connection.executescript(
        """
        CREATE TABLE user_sources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            request_id INTEGER,
            name TEXT NOT NULL,
            url TEXT NOT NULL,
            source_type TEXT NOT NULL DEFAULT 'rss',
            language TEXT NOT NULL DEFAULT 'zh',
            weight REAL,
            status TEXT NOT NULL DEFAULT 'active',
            expires_at TEXT,
            created_at TEXT NOT NULL,
            UNIQUE (user_id, url)
        );
        INSERT INTO user_sources
            (user_id, name, url, source_type, language, status, created_at)
        VALUES
            (7, 'Legacy A', 'https://EXAMPLE.org/feed#fragment', 'rss', 'en',
             'active', '2026-07-01T00:00:00+00:00'),
            (8, 'Legacy B', 'https://example.org/feed', 'rss', 'zh',
             'active', '2026-07-01T00:00:00+00:00');
        """
    )
    connection.commit()
    connection.close()

    await asyncio.gather(*(localdb.init_web_db(db) for _ in range(10)))
    await localdb.init_web_db(db)
    rows = await localdb.list_active_user_sources(
        db, now_iso="2026-07-27T00:00:00+00:00"
    )
    assert len(rows) == 2
    assert rows[0]["source_id"] == rows[1]["source_id"]
    assert {row["canonical_url"] for row in rows} == {"https://example.org/feed"}
    assert {row["url"] for row in rows} == {
        "https://EXAMPLE.org/feed#fragment",
        "https://example.org/feed",
    }
    assert all(row["canonical_fetch_url"] for row in rows)

    connection = sqlite3.connect(db)
    columns = {row[1] for row in connection.execute("PRAGMA table_info(user_sources)")}
    assert "source_id" in columns
    assert connection.execute("SELECT COUNT(*) FROM canonical_sources").fetchone()[0] == 1
    connection.close()


async def test_legacy_source_fold_preserves_permanent_subscription(tmp_path):
    db = tmp_path / "legacy-permanent-source.sqlite3"
    connection = sqlite3.connect(db)
    connection.executescript(
        """
        CREATE TABLE user_sources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            request_id INTEGER,
            name TEXT NOT NULL,
            url TEXT NOT NULL,
            source_type TEXT NOT NULL DEFAULT 'rss',
            language TEXT NOT NULL DEFAULT 'zh',
            weight REAL,
            status TEXT NOT NULL DEFAULT 'active',
            expires_at TEXT,
            created_at TEXT NOT NULL,
            UNIQUE (user_id, url)
        );
        INSERT INTO user_sources
            (user_id, name, url, status, expires_at, created_at)
        VALUES
            (9, 'Permanent', 'https://EXAMPLE.org/feed#old', 'active', NULL,
             '2026-07-01T00:00:00+00:00'),
            (9, 'Temporary', 'https://example.org/feed#new', 'active',
             '2026-07-28T00:00:00+00:00', '2026-07-27T00:00:00+00:00');
        """
    )
    connection.commit()
    connection.close()

    await localdb.init_web_db(db)
    rows = await localdb.list_user_sources(db, 9)

    assert len(rows) == 1
    assert rows[0]["expires_at"] is None
    assert rows[0]["created_at"] == "2026-07-01T00:00:00+00:00"

async def test_canonical_fetch_url_migrates_from_existing_subscription(tmp_path):
    db = tmp_path / "legacy-canonical.sqlite3"
    connection = sqlite3.connect(db)
    connection.executescript(
        """
        CREATE TABLE canonical_sources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            canonical_url TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            source_type TEXT NOT NULL DEFAULT 'rss',
            language TEXT NOT NULL DEFAULT 'zh',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        INSERT INTO canonical_sources
            (id, canonical_url, name, source_type, language, created_at, updated_at)
        VALUES
            (1, 'https://example.org/feed', 'Legacy', 'rss', 'en',
             '2026-07-01T00:00:00+00:00', '2026-07-01T00:00:00+00:00');
        CREATE TABLE user_sources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            source_id INTEGER,
            request_id INTEGER,
            name TEXT NOT NULL,
            url TEXT NOT NULL,
            source_type TEXT NOT NULL DEFAULT 'rss',
            language TEXT NOT NULL DEFAULT 'zh',
            weight REAL,
            status TEXT NOT NULL DEFAULT 'active',
            expires_at TEXT,
            created_at TEXT NOT NULL,
            UNIQUE (user_id, url)
        );
        INSERT INTO user_sources
            (user_id, source_id, name, url, source_type, language, status, created_at)
        VALUES
            (9, 1, 'Legacy', 'https://example.org/feed/', 'rss', 'en', 'active',
             '2026-07-01T00:00:00+00:00'),
            (10, 1, 'Legacy no slash', 'https://example.org/feed', 'rss', 'en',
             'active', '2026-07-01T00:00:00+00:00');
        """
    )
    connection.commit()
    connection.close()

    await localdb.init_web_db(db)
    rows = await localdb.list_active_user_sources(
        db, now_iso="2026-07-27T00:00:00+00:00"
    )
    by_url = {row["url"]: row for row in rows}
    assert by_url["https://example.org/feed/"]["canonical_url"] == (
        "https://example.org/feed/"
    )
    assert by_url["https://example.org/feed"]["canonical_url"] == (
        "https://example.org/feed"
    )
    assert by_url["https://example.org/feed/"]["source_id"] != by_url[
        "https://example.org/feed"
    ]["source_id"]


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


async def test_source_subscription_limit_is_atomic_under_concurrency(tmp_path):
    db = tmp_path / "web.sqlite3"
    user = await localdb.create_user(db, "atomic-source", token="source-atomic-token")

    async def add(suffix: str) -> dict:
        return await localdb.upsert_user_source(
            db,
            user["id"],
            request_id=None,
            name=suffix,
            url=f"https://{suffix}.example/feed.xml",
            source_type="rss",
            language="en",
            weight=None,
            expires_at=None,
            max_active=1,
            now_iso="2026-07-27T00:00:00+00:00",
        )

    results = await asyncio.gather(add("source-a"), add("source-b"), return_exceptions=True)
    assert sum(isinstance(result, dict) for result in results) == 1
    assert sum(
        isinstance(result, localdb.SourceSubscriptionLimitError)
        for result in results
    ) == 1
    active = await localdb.list_active_user_sources(
        db, now_iso="2026-07-27T00:00:00+00:00"
    )
    assert len(active) == 1
    assert active[0]["user_id"] == user["id"]


async def test_expired_same_source_reactivation_obeys_active_limit(tmp_path):
    db = tmp_path / "web.sqlite3"
    user = await localdb.create_user(db, "expired-source", token="source-expired-token")

    expired = await localdb.upsert_user_source(
        db,
        user["id"],
        request_id=None,
        name="Expired source",
        url="https://expired.example/feed.xml",
        source_type="rss",
        language="en",
        weight=None,
        expires_at="2026-07-20T00:00:00+00:00",
    )
    assert await localdb.mark_user_sources_expired(
        db, now_iso="2026-07-27T00:00:00+00:00"
    ) == 1
    await localdb.upsert_user_source(
        db,
        user["id"],
        request_id=None,
        name="Current source",
        url="https://current.example/feed.xml",
        source_type="rss",
        language="en",
        weight=None,
        expires_at=None,
    )

    with pytest.raises(localdb.SourceSubscriptionLimitError):
        await localdb.upsert_user_source(
            db,
            user["id"],
            request_id=99,
            name="Expired source revival",
            url="https://expired.example/feed.xml",
            source_type="rss",
            language="zh",
            weight=2.0,
            expires_at=None,
            max_active=1,
            now_iso="2026-07-27T00:00:00+00:00",
        )

    unchanged = next(
        row
        for row in await localdb.list_user_sources(db, user["id"])
        if row["id"] == expired["id"]
    )
    assert unchanged["status"] == "expired"
    assert unchanged["expires_at"] == "2026-07-20T00:00:00+00:00"
    assert unchanged["name"] == "Expired source"


async def test_interest_subscription_idempotence_expiry_and_evidence(tmp_path):
    db = tmp_path / "web.sqlite3"
    user = await localdb.create_user(db, "interest-user", token="interest-token")
    first = await localdb.upsert_user_interest_subscription(
        db,
        user["id"],
        request_id=1,
        kind="topic",
        name="具身智能",
        raw_text="关注具身智能，不要融资新闻",
        query={"include": ["embodied AI"], "exclude": ["funding"]},
        query_hash="embodied-ai-v1",
        topic_ids=["agi_agents"],
        weight=1.5,
        expires_at="2026-08-03T00:00:00+00:00",
    )
    second = await localdb.upsert_user_interest_subscription(
        db,
        user["id"],
        request_id=2,
        kind="other",
        name="具身智能更新",
        raw_text="具身机器人产品更新",
        query={"include": ["embodied robotics"]},
        query_hash="embodied-ai-v1",
        topic_ids=["agi_agents"],
        weight=2.0,
        expires_at="2026-07-28T00:00:00+00:00",
    )

    assert second["id"] == first["id"]
    assert second["status"] == "active"
    assert second["query"] == {"include": ["embodied robotics"]}
    assert second["topic_ids"] == ["agi_agents"]
    assert len(await localdb.list_user_interest_subscriptions(db, user["id"])) == 1
    assert await localdb.count_explicit_interest_evidence(
        db, user["id"], now_iso="2026-07-27T00:00:00+00:00"
    ) == 1

    assert await localdb.mark_user_interest_subscriptions_expired(
        db, now_iso="2026-07-28T00:00:00+00:00"
    ) == 1
    assert await localdb.mark_user_interest_subscriptions_expired(
        db, now_iso="2026-07-28T00:00:00+00:00"
    ) == 0
    assert await localdb.list_active_user_interest_subscriptions(
        db, now_iso="2026-07-28T00:00:00+00:00"
    ) == []
    assert (await localdb.list_user_interest_subscriptions(db, user["id"]))[0][
        "status"
    ] == "expired"


async def test_interest_subscription_limit_is_atomic_under_concurrency(tmp_path):
    db = tmp_path / "web.sqlite3"
    user = await localdb.create_user(db, "atomic-interest", token="atomic-token")

    async def add(query_hash: str) -> dict:
        return await localdb.upsert_user_interest_subscription(
            db,
            user["id"],
            request_id=None,
            kind="other",
            name=query_hash,
            raw_text=query_hash,
            query={"query": query_hash},
            query_hash=query_hash,
            topic_ids=[],
            weight=1.0,
            expires_at=None,
            max_active=1,
            now_iso="2026-07-27T00:00:00+00:00",
        )

    results = await asyncio.gather(add("query-a"), add("query-b"), return_exceptions=True)
    assert sum(isinstance(result, dict) for result in results) == 1
    assert sum(
        isinstance(result, localdb.InterestSubscriptionLimitError)
        for result in results
    ) == 1
    active = await localdb.list_active_user_interest_subscriptions(
        db, user_id=user["id"], now_iso="2026-07-27T00:00:00+00:00"
    )
    assert len(active) == 1


async def test_expired_same_hash_reactivation_obeys_active_limit(tmp_path):
    db = tmp_path / "web.sqlite3"
    user = await localdb.create_user(db, "expired-interest", token="expired-token")

    async def upsert(query_hash: str, *, expires_at: str | None = None) -> dict:
        return await localdb.upsert_user_interest_subscription(
            db,
            user["id"],
            request_id=None,
            kind="other",
            name=query_hash,
            raw_text=query_hash,
            query={"query": query_hash},
            query_hash=query_hash,
            topic_ids=[],
            weight=1.0,
            expires_at=expires_at,
        )

    expired = await upsert("expired-query", expires_at="2026-07-20T00:00:00+00:00")
    await upsert("current-query")
    with pytest.raises(localdb.InterestSubscriptionLimitError):
        await localdb.upsert_user_interest_subscription(
            db,
            user["id"],
            request_id=None,
            kind="other",
            name="expired-query-revival",
            raw_text="expired-query-revival",
            query={"query": "expired-query-revival"},
            query_hash="expired-query",
            topic_ids=[],
            weight=1.0,
            expires_at=None,
            max_active=1,
            now_iso="2026-07-27T00:00:00+00:00",
        )

    unchanged = next(
        row
        for row in await localdb.list_user_interest_subscriptions(db, user["id"])
        if row["id"] == expired["id"]
    )
    assert unchanged["expires_at"] == "2026-07-20T00:00:00+00:00"
    assert unchanged["name"] == "expired-query"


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


async def test_complete_user_edition_status_origin_and_reasons(tmp_path):
    db = tmp_path / "web.sqlite3"
    user = await localdb.create_user(db, "edition-user", token="edition-token")
    date = "2026-07-27"
    row = localdb.item_row_from_candidate(_item("ranked"))
    row.update(
        rank=0,
        origin="interest",
        reasons_match=["命中你关注的具身智能", "来自个人检索订阅"],
    )

    await localdb.replace_user_edition_items(
        db, date, user["id"], [row], complete=True
    )
    items = await localdb.list_user_edition_items(db, date, user["id"])
    assert items[0]["origin"] == "interest"
    assert items[0]["personalization_reasons"] == [
        "命中你关注的具身智能",
        "来自个人检索订阅",
    ]
    # CandidateItem 自身的 reasons 字段没有被映射表的理由覆盖。
    assert items[0]["reasons"] == []

    status = await localdb.get_user_edition_status(db, date, user["id"])
    assert status is not None
    assert status["is_complete"] is True
    assert status["item_count"] == 1
    assert await localdb.is_complete_user_edition(db, date, user["id"]) is True

    # 默认参数仍表示旧版“额外条目”，并清除先前的完整标记。
    await localdb.replace_user_edition_items(db, date, user["id"], [row])
    assert await localdb.is_complete_user_edition(db, date, user["id"]) is False


async def test_effective_user_feed_falls_back_on_missing_personal_date(tmp_path):
    db = tmp_path / "web.sqlite3"
    for date, item_id in (
        ("2026-07-18", "public-18"),
        ("2026-07-19", "public-19"),
        ("2026-07-20", "public-20"),
    ):
        await localdb.save_run_localdb(db, date, _run(f"run-{date}", [_item(item_id)]))
    user = await localdb.create_user(db, "effective-feed", token="effective-token")
    for date, item_id in (
        ("2026-07-18", "personal-18"),
        ("2026-07-20", "personal-20"),
    ):
        row = localdb.item_row_from_candidate(_item(item_id))
        row.update(rank=0, origin="interest", personalization_reasons=[date])
        await localdb.replace_user_edition_items(
            db, date, user["id"], [row], complete=True
        )

    first = await localdb.list_effective_user_feed_page(
        db, user["id"], after=None, limit=2
    )
    assert [(row["report_date"], row["id"]) for row in first] == [
        ("2026-07-20", "personal-20"),
        ("2026-07-19", "public-19"),
    ]
    assert first[0]["origin"] == "interest"
    assert first[1]["origin"] is None
    last = first[-1]
    second = await localdb.list_effective_user_feed_page(
        db,
        user["id"],
        after=(last["report_date"], last["rank"], last["id"]),
        limit=2,
    )
    assert [(row["report_date"], row["id"]) for row in second] == [
        ("2026-07-18", "personal-18")
    ]


async def test_user_edition_does_not_overwrite_shared_item(tmp_path):
    db = tmp_path / "web.sqlite3"
    date = "2026-07-27"
    shared = _item("shared")
    await localdb.save_run_localdb(db, date, _run("global-run", [shared]))
    user = await localdb.create_user(db, "shared-user", token="shared-token")

    personal_row = localdb.item_row_from_candidate(
        shared.model_copy(
            update={
                "image_url": "https://images.example.org/shared.jpg",
                "image_alt": "Shared figure",
                "image_source": "og",
            }
        )
    )
    personal_row.update(rank=0, title="用户候选中的临时标题", origin="profile")
    await localdb.replace_user_edition_items(
        db, date, user["id"], [personal_row], complete=True
    )

    stored = await localdb.get_item(db, "shared")
    assert stored["title"] == "Paper shared"
    assert stored["image_url"] == "https://images.example.org/shared.jpg"
    assert stored["image_alt"] == "Shared figure"
    assert stored["image_source"] == "og"
    _, global_items = await localdb.list_latest_edition_items(db)
    assert global_items[0]["title"] == "Paper shared"
    user_items = await localdb.list_user_edition_items(db, date, user["id"])
    assert user_items[0]["title"] == "Paper shared"


async def test_replacing_global_run_invalidates_complete_user_editions(tmp_path):
    db = tmp_path / "web.sqlite3"
    date = "2026-07-27"
    await localdb.save_run_localdb(db, date, _run("global-v1", [_item("v1")]))
    user = await localdb.create_user(db, "rerun-user", token="rerun-token")
    row = localdb.item_row_from_candidate(_item("personal-v1"))
    row["rank"] = 0
    await localdb.replace_user_edition_items(
        db, date, user["id"], [row], complete=True
    )
    assert await localdb.is_complete_user_edition(db, date, user["id"]) is True

    await localdb.save_run_localdb(db, date, _run("global-v2", [_item("v2")]))
    status = await localdb.get_user_edition_status(db, date, user["id"])
    assert status is None
    assert await localdb.list_user_edition_items(db, date, user["id"]) == []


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


async def test_item_stats_batches_latest_comment_previews(tmp_path):
    db = tmp_path / "web.sqlite3"
    await localdb.init_web_db(db)
    alice = await localdb.create_user(db, "mike", token="token-preview-1")
    bob = await localdb.create_user(db, "nina", token="token-preview-2")
    await localdb.set_user_avatar(
        db, bob["id"], data=_avatar_bytes(0xAB), content_type="image/png", version="vb"
    )

    oldest = await localdb.add_comment(db, alice["id"], "item-1", "最早")
    second = await localdb.add_comment(db, alice["id"], "item-1", "第二")
    reply = await localdb.add_comment(
        db, bob["id"], "item-1", "第三（回复）", parent_id=oldest["id"]
    )
    fourth = await localdb.add_comment(db, alice["id"], "item-1", "第四")
    newest = await localdb.add_comment(db, bob["id"], "item-1", "最新")
    other = await localdb.add_comment(db, alice["id"], "item-2", "另一条")

    # Make the ordering deterministic and deliberately leave the parent of
    # the first preview row outside the three-row slice.
    timestamps = {
        oldest["id"]: "2026-07-20T00:00:00+00:00",
        second["id"]: "2026-07-20T00:01:00+00:00",
        reply["id"]: "2026-07-20T00:02:00+00:00",
        fourth["id"]: "2026-07-20T00:03:00+00:00",
        newest["id"]: "2026-07-20T00:04:00+00:00",
        other["id"]: "2026-07-20T00:05:00+00:00",
    }
    with sqlite3.connect(db) as connection:
        connection.executemany(
            "UPDATE comments SET created_at = ? WHERE id = ?",
            [(created_at, comment_id) for comment_id, created_at in timestamps.items()],
        )

    stats = await localdb.item_stats(db, ["item-1", "item-2", "missing"])

    assert stats["item-1"]["comment_count"] == 5
    preview = stats["item-1"]["comment_preview"]
    assert [row["id"] for row in preview] == [reply["id"], fourth["id"], newest["id"]]
    assert [row["body"] for row in preview] == ["第三（回复）", "第四", "最新"]
    assert [row["created_at"] for row in preview] == [
        timestamps[reply["id"]],
        timestamps[fourth["id"]],
        timestamps[newest["id"]],
    ]
    assert preview[0]["parent_id"] == oldest["id"]
    assert preview[0]["reply_to_nickname"] == "mike"
    assert preview[0]["nickname"] == "nina"
    assert preview[0]["avatar_version"] == "vb"
    assert stats["item-2"]["comment_count"] == 1
    assert [row["body"] for row in stats["item-2"]["comment_preview"]] == ["另一条"]
    assert stats["missing"]["comment_count"] == 0
    assert stats["missing"]["comment_preview"] == []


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


# ---------------------------------------------------------------------------
# 用户头像（一人一张，上传即覆盖）
# ---------------------------------------------------------------------------


def _avatar_bytes(marker: int) -> bytes:
    """一段可辨识的假头像；localdb 不做格式校验，那是 avatars.py 的职责。"""

    return b"\x89PNG\r\n\x1a\n" + bytes([marker]) * 16


async def _avatar_hint(db, user_id: int) -> str | None:
    async with localdb._connect(db) as connection:
        cursor = await connection.execute(
            "SELECT avatar_version FROM users WHERE id = ?", (user_id,)
        )
        row = await cursor.fetchone()
    return None if row is None else row["avatar_version"]


async def _avatar_row_count(db, user_id: int) -> int:
    async with localdb._connect(db) as connection:
        cursor = await connection.execute(
            "SELECT COUNT(*) AS n FROM user_avatars WHERE user_id = ?", (user_id,)
        )
        row = await cursor.fetchone()
    return int(row["n"])


async def test_user_avatar_upsert_replaces_the_single_row(tmp_path):
    db = tmp_path / "web.sqlite3"
    await localdb.init_web_db(db)
    user = await localdb.create_user(db, "quinn", token="token-avatar-1")

    first = _avatar_bytes(0x11)
    assert await localdb.set_user_avatar(
        db, user["id"], data=first, content_type="image/png", version="v-first"
    ) == "v-first"

    second = _avatar_bytes(0x22)
    assert await localdb.set_user_avatar(
        db, user["id"], data=second, content_type="image/webp", version="v-second"
    ) == "v-second"

    # 「只允许一个头像，上传新的自动覆盖」由主键保证，不靠应用层记得删旧图。
    assert await _avatar_row_count(db, user["id"]) == 1
    stored = await localdb.get_user_avatar(db, user["id"])
    assert stored is not None
    assert stored["data"] == second
    assert stored["content_type"] == "image/webp"
    assert stored["version"] == "v-second"
    assert stored["byte_size"] == len(second)
    assert stored["updated_at"]


async def test_user_avatar_version_hint_matches_the_stored_blob(tmp_path):
    db = tmp_path / "web.sqlite3"
    await localdb.init_web_db(db)
    user = await localdb.create_user(db, "rita", token="token-avatar-2")

    # 未设置头像：标记为空且无 blob 行
    assert await _avatar_hint(db, user["id"]) is None
    assert await localdb.get_user_avatar(db, user["id"]) is None

    await localdb.set_user_avatar(
        db, user["id"], data=_avatar_bytes(0x33), content_type="image/png", version="v1"
    )
    assert await _avatar_hint(db, user["id"]) == "v1"

    await localdb.set_user_avatar(
        db, user["id"], data=_avatar_bytes(0x44), content_type="image/png", version="v2"
    )
    assert await _avatar_hint(db, user["id"]) == "v2"

    await localdb.delete_user_avatar(db, user["id"])
    assert await _avatar_hint(db, user["id"]) is None
    assert await localdb.get_user_avatar(db, user["id"]) is None


async def test_get_user_avatar_ignores_a_drifted_hint(tmp_path):
    """标记漂移时退化成「无头像」，而不是用错误版本号发出字节。"""

    db = tmp_path / "web.sqlite3"
    await localdb.init_web_db(db)
    user = await localdb.create_user(db, "sam", token="token-avatar-3")

    async with localdb._connect(db) as connection:
        await connection.execute(
            "UPDATE users SET avatar_version = 'ghost' WHERE id = ?", (user["id"],)
        )
        await connection.commit()

    assert await localdb.get_user_avatar(db, user["id"]) is None


async def test_delete_user_avatar_is_idempotent_and_clears_the_hint(tmp_path):
    db = tmp_path / "web.sqlite3"
    await localdb.init_web_db(db)
    user = await localdb.create_user(db, "tara", token="token-avatar-4")
    await localdb.set_user_avatar(
        db, user["id"], data=_avatar_bytes(0x55), content_type="image/png", version="v1"
    )

    assert await localdb.delete_user_avatar(db, user["id"]) is True
    assert await localdb.delete_user_avatar(db, user["id"]) is False
    assert await _avatar_hint(db, user["id"]) is None


async def test_set_user_avatar_returns_none_for_a_missing_user(tmp_path):
    db = tmp_path / "web.sqlite3"
    await localdb.init_web_db(db)

    assert await localdb.set_user_avatar(
        db, 999999, data=_avatar_bytes(0x66), content_type="image/png", version="v1"
    ) is None
    assert await _avatar_row_count(db, 999999) == 0


async def test_delete_user_removes_the_avatar_blob(tmp_path):
    db = tmp_path / "web.sqlite3"
    await localdb.init_web_db(db)
    alice = await localdb.create_user(db, "uma", token="token-avatar-5")
    bob = await localdb.create_user(db, "vera", token="token-avatar-6")
    for user in (alice, bob):
        await localdb.set_user_avatar(
            db,
            user["id"],
            data=_avatar_bytes(0x77),
            content_type="image/png",
            version="v1",
        )

    assert await localdb.delete_user(db, alice["id"]) is True

    assert await localdb.get_user_avatar(db, alice["id"]) is None
    # 只删被删账号的那一张
    assert await localdb.get_user_avatar(db, bob["id"]) is not None


async def test_delete_user_removes_only_their_interaction_events(tmp_path):
    db = tmp_path / "web.sqlite3"
    await localdb.save_run_localdb(db, "2026-07-20", _run("run", [_item("item-1")]))
    alice = await localdb.create_user(db, "event-alice", token="event-alice-token")
    bob = await localdb.create_user(db, "event-bob", token="event-bob-token")
    await localdb.record_interaction_event(
        db, alice["id"], "item-1", "expand", require_item=True
    )
    await localdb.record_original_open(
        db, alice["id"], "item-1", require_item=True
    )
    await localdb.record_interaction_event(
        db, bob["id"], "item-1", "expand", require_item=True
    )

    assert await localdb.delete_user(db, alice["id"]) is True

    with sqlite3.connect(db) as connection:
        events = connection.execute(
            "SELECT user_id, event_type FROM interaction_events ORDER BY id"
        ).fetchall()
    assert events == [(bob["id"], "expand")]


async def test_avatar_storage_totals_sums_byte_sizes(tmp_path):
    db = tmp_path / "web.sqlite3"
    await localdb.init_web_db(db)

    assert await localdb.avatar_storage_totals(db) == {
        "avatars": 0,
        "avatar_bytes": 0,
    }

    alice = await localdb.create_user(db, "wendy", token="token-avatar-7")
    bob = await localdb.create_user(db, "xena", token="token-avatar-8")
    small = _avatar_bytes(0x88)
    large = b"\x89PNG\r\n\x1a\n" + b"\x99" * 100
    await localdb.set_user_avatar(
        db, alice["id"], data=small, content_type="image/png", version="v1"
    )
    await localdb.set_user_avatar(
        db, bob["id"], data=large, content_type="image/png", version="v2"
    )

    assert await localdb.avatar_storage_totals(db) == {
        "avatars": 2,
        "avatar_bytes": len(small) + len(large),
    }


async def test_user_avatars_content_type_check_rejects_unsniffed_types(tmp_path):
    """schema 层第二道防线：未经字节嗅探的类型不可能落库。"""

    db = tmp_path / "web.sqlite3"
    await localdb.init_web_db(db)
    user = await localdb.create_user(db, "yuri", token="token-avatar-9")

    with pytest.raises(sqlite3.IntegrityError):
        await localdb.set_user_avatar(
            db,
            user["id"],
            data=b"<svg/>",
            content_type="image/svg+xml",
            version="v1",
        )


async def test_avatar_schema_migrates_on_legacy_db(tmp_path):
    """老库 users 无 avatar_version 列、也没有 user_avatars 表：init 时补齐。"""

    db = tmp_path / "web.sqlite3"
    connection = sqlite3.connect(db)
    connection.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nickname TEXT UNIQUE NOT NULL,
            token TEXT UNIQUE NOT NULL,
            profile_text TEXT,
            profile_updated_at TEXT,
            profile_feedback_cursor INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        INSERT INTO users (nickname, token, created_at)
        VALUES ('老用户', 'legacy-token', '2026-07-01T00:00:00+00:00');
        """
    )
    connection.commit()
    connection.close()

    await localdb.init_web_db(db)
    # 幂等：再跑一次不报错
    await localdb.init_web_db(db)

    connection = sqlite3.connect(db)
    columns = {row[1] for row in connection.execute("PRAGMA table_info(users)")}
    assert "avatar_version" in columns
    tables = {
        row[0]
        for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert "user_avatars" in tables
    row = connection.execute(
        "SELECT id, avatar_version FROM users WHERE nickname = '老用户'"
    ).fetchone()
    connection.close()
    assert row is not None
    legacy_id, hint = row
    assert hint is None

    # 老账号补列后仍能正常上传头像
    assert await localdb.set_user_avatar(
        db, legacy_id, data=_avatar_bytes(0xAA), content_type="image/png", version="v1"
    ) == "v1"
    stored = await localdb.get_user_avatar(db, legacy_id)
    assert stored is not None
    assert stored["version"] == "v1"


async def test_list_comments_carries_author_id_and_avatar_version(tmp_path):
    db = tmp_path / "web.sqlite3"
    await localdb.init_web_db(db)
    alice = await localdb.create_user(db, "zoe", token="token-avatar-10")
    bob = await localdb.create_user(db, "abe", token="token-avatar-11")
    await localdb.set_user_avatar(
        db, alice["id"], data=_avatar_bytes(0xBB), content_type="image/png", version="va"
    )

    top = await localdb.add_comment(db, alice["id"], "item-1", "顶层")
    await localdb.add_comment(db, bob["id"], "item-1", "回复", parent_id=top["id"])

    comments = await localdb.list_comments(db, "item-1")
    assert [row["user_id"] for row in comments] == [alice["id"], bob["id"]]
    assert [row["avatar_version"] for row in comments] == ["va", None]
