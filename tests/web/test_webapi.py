from __future__ import annotations

import base64
import sqlite3
from datetime import UTC, datetime

import httpx
import pytest

from autonews.db import localdb
from autonews.web import nickname_policy
from autonews.web.avatars import (
    AVATAR_DECODE_FAILED_MESSAGE,
    AVATAR_DIMENSION_MESSAGE,
    AVATAR_FORMAT_MESSAGE,
    AVATAR_TOO_LARGE_MESSAGE,
    MAX_AVATAR_BASE64_CHARS,
)
from autonews.core.models import CandidateItem, NewsRun, ScoreBreakdown
from autonews.core.settings import load_project_settings
from autonews.web.webapi import MAX_AVATAR_BODY_BYTES, create_app


USER_PASSWORD = "webapi-user-password"


def _credentials(
    nickname: str,
    password: str = USER_PASSWORD,
    *,
    confirm: bool = True,
) -> dict[str, str]:
    payload = {"nickname": nickname, "password": password}
    if confirm:
        payload["passwordConfirmation"] = password
    return payload


def _item(
    item_id: str,
    *,
    topics: list[str] | None = None,
    total: float = 0.5,
    explore: bool = False,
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
            relevance=total, novelty=total, credibility=total, impact=total, total=total
        ),
        title_zh=f"标题 {item_id}",
        summary_zh=f"摘要 {item_id}",
        body_zh=f"正文 {item_id}",
        category="研究",
        key_points=[f"要点 {item_id}"],
        explore=explore,
    )


async def _seed_run(db_path, date: str, items: list[CandidateItem], run_id: str) -> None:
    run = NewsRun(
        id=run_id,
        generated_at=datetime.fromisoformat(date).replace(tzinfo=UTC),
        since="24h",
        limit=len(items),
        items=items,
        markdown=f"# 每日前沿速递 - {date}",
        brief_zh=f"导读 {date}",
        metadata={"sources_total": 3},
    )
    await localdb.save_run_localdb(db_path, date, run)


@pytest.fixture()
def settings(project_root):
    return load_project_settings(project_root, require_openai_key=False)


@pytest.fixture()
def app(settings):
    return create_app(settings)


@pytest.fixture()
async def client(app):
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://testserver"
    ) as async_client:
        yield async_client


@pytest.fixture()
async def make_client(app):
    clients = []

    async def factory() -> httpx.AsyncClient:
        transport = httpx.ASGITransport(app=app)
        client = httpx.AsyncClient(transport=transport, base_url="http://testserver")
        clients.append(client)
        return client

    yield factory
    for client in clients:
        await client.aclose()


async def test_register_login_idempotent_and_me(client):
    response = await client.post("/api/users", json=_credentials("贺泽宇"))
    assert response.status_code == 200
    data = response.json()
    assert data["user"]["nickname"] == "贺泽宇"
    assert data["user"]["createdAt"]
    assert data["stats"] == {"feedbackCount": 0, "favoriteCount": 0}
    assert "autonews_token" in response.cookies

    again = await client.post("/api/users", json=_credentials("贺泽宇"))
    assert again.status_code == 200
    assert again.json()["user"]["id"] == data["user"]["id"]

    me = await client.get("/api/me")
    assert me.status_code == 200
    assert me.json()["user"]["id"] == data["user"]["id"]


@pytest.mark.parametrize(
    "nickname", sorted(nickname_policy.REGISTRATION_NICKNAME_ALLOWLIST)
)
async def test_register_accepts_every_allowlisted_name_and_trims_edges(
    client, nickname
):
    response = await client.post(
        "/api/users", json=_credentials(f"  {nickname}  ")
    )

    assert response.status_code == 200
    assert response.json()["user"]["nickname"] == nickname


@pytest.mark.parametrize(
    "nickname",
    [
        "alice",
        "贺泽雨",
        "賀澤宇",
        "hezeyu",
        "贺 泽宇",
        "贺泽\u200b宇",
    ],
)
async def test_register_submits_non_allowlisted_variants_for_review(client, nickname):
    response = await client.post("/api/users", json=_credentials(nickname))

    assert response.status_code == 202
    request = response.json()["registrationRequest"]
    assert request["nickname"] == nickname
    assert request["status"] == "pending"
    assert request["id"] > 0
    assert request["createdAt"]
    assert "autonews_token" not in response.cookies


async def test_register_validates_nickname(client):
    assert (
        await client.post("/api/users", json=_credentials(""))
    ).status_code == 422
    assert (
        await client.post("/api/users", json=_credentials("x" * 33))
    ).status_code == 422


@pytest.mark.parametrize(
    "nickname",
    ["张宇常", "zhangyuchang", "ZHANG-YU-CHANG", "宇常", "张雨常", "yu常"],
)
async def test_register_rejects_reserved_nickname_variants(client, nickname):
    response = await client.post("/api/users", json=_credentials(nickname))
    assert response.status_code == 403
    assert response.json() == {"detail": nickname_policy.NICKNAME_UNAVAILABLE_MESSAGE}
    assert "autonews_token" not in response.cookies


async def test_reserved_nickname_cannot_log_in_even_if_a_legacy_row_exists(client, settings):
    # Simulate a row from before the policy was introduced.  The policy must
    # run before the idempotent nickname lookup, so this row cannot be reused.
    await localdb.init_web_db(settings.local_web_db_path)
    with sqlite3.connect(settings.local_web_db_path) as db:
        db.execute(
            "INSERT INTO users (nickname, token, created_at) VALUES (?, ?, ?)",
            ("张宇常", "legacy-token", "2026-07-20T00:00:00+00:00"),
        )
        db.commit()

    response = await client.post("/api/users", json=_credentials("张宇常"))
    assert response.status_code == 403
    assert response.json() == {"detail": nickname_policy.NICKNAME_UNAVAILABLE_MESSAGE}


async def test_me_and_profile_require_auth(client):
    for path in ("/api/me", "/api/profile/me"):
        response = await client.get(path)
        assert response.status_code == 401
        assert response.json() == {"detail": "unauthenticated"}


async def test_brief_latest_404_then_content(client, settings):
    assert (await client.get("/api/brief/latest")).status_code == 404

    await _seed_run(settings.local_web_db_path, "2026-07-20", [_item("p1")], "run-1")
    response = await client.get("/api/brief/latest")
    assert response.status_code == 200
    data = response.json()
    assert data["reportDate"] == "2026-07-20"
    assert data["runId"] == "run-1"
    assert data["briefZh"] == "导读 2026-07-20"
    assert data["summaryMarkdown"].startswith("# 每日前沿速递")
    assert data["metadata"]["sources_total"] == 3


async def test_feedback_mutual_exclusion_and_profile_update(client, settings):
    await _seed_run(settings.local_web_db_path, "2026-07-20", [_item("p1")], "run-1")
    await client.post("/api/users", json=_credentials("贺泽宇"))

    response = await client.post(
        "/api/feedback", json={"itemId": "p1", "signal": "like", "on": True}
    )
    assert response.json() == {"ok": True, "myFeedback": ["like"]}

    # like → dislike 互斥切换：旧信号撤掉并回滚画像
    response = await client.post(
        "/api/feedback", json={"itemId": "p1", "signal": "dislike", "on": True}
    )
    assert response.json() == {"ok": True, "myFeedback": ["dislike"]}

    profile = (await client.get("/api/profile/me")).json()
    weights = {row["topicId"]: row for row in profile["topicWeights"]}
    # 画像按仍然存在的 feedback 重放：like 已被替换，只有一次 dislike。
    assert weights["ai4s"]["weight"] == pytest.approx(-0.2)
    assert weights["ai4s"]["n"] == 1
    stats = profile["stats"]
    assert stats["likeCount"] == 0
    assert stats["dislikeCount"] == 1
    assert profile["recentFeedback"][0]["signal"] == "dislike"

    # 取消 dislike → myFeedback 清空
    response = await client.post(
        "/api/feedback", json={"itemId": "p1", "signal": "dislike", "on": False}
    )
    assert response.json() == {"ok": True, "myFeedback": []}


async def test_feedback_requires_auth_and_known_item(client, settings):
    await _seed_run(settings.local_web_db_path, "2026-07-20", [_item("p1")], "run-1")
    response = await client.post(
        "/api/feedback", json={"itemId": "p1", "signal": "like", "on": True}
    )
    assert response.status_code == 401

    await client.post("/api/users", json=_credentials("贺泽宇"))
    response = await client.post(
        "/api/feedback", json={"itemId": "missing", "signal": "like", "on": True}
    )
    assert response.status_code == 404


async def test_click_idempotent_weak_signal(client, settings):
    await _seed_run(settings.local_web_db_path, "2026-07-20", [_item("p1")], "run-1")
    await client.post("/api/users", json=_credentials("贺泽宇"))

    for _ in range(2):
        response = await client.post("/api/click", json={"itemId": "p1"})
        assert response.json() == {"ok": True}

    profile = (await client.get("/api/profile/me")).json()
    assert profile["stats"]["clickCount"] == 1
    assert profile["stats"]["originalOpenCount30d"] == 2
    assert profile["stats"]["expandCount30d"] == 0
    assert profile["stats"]["feedbackCount"] == 1
    weights = {row["topicId"]: row for row in profile["topicWeights"]}
    assert weights["ai4s"]["weight"] == pytest.approx(0.06)  # 只计一次 0.2*0.3
    assert weights["ai4s"]["n"] == 1
    with sqlite3.connect(settings.local_web_db_path) as connection:
        events = connection.execute(
            """
            SELECT event_type, legacy_feedback_id
            FROM interaction_events ORDER BY id
            """
        ).fetchall()
    # Raw PV counts both requests. The first event is linked to the one
    # idempotent feedback row so a later migration cannot duplicate it.
    assert [row[0] for row in events] == ["original_open", "original_open"]
    assert events[0][1] is not None
    assert events[1][1] is None


async def test_expand_records_every_visible_open_without_profile_signal(
    client, settings
):
    await _seed_run(settings.local_web_db_path, "2026-07-20", [_item("p1")], "run-1")

    response = await client.post("/api/expand", json={"itemId": "p1"})
    assert response.status_code == 401

    await client.post("/api/users", json=_credentials("贺泽宇"))
    for _ in range(2):
        response = await client.post("/api/expand", json={"itemId": "p1"})
        assert response.json() == {"ok": True}
    assert (
        await client.post("/api/expand", json={"itemId": "missing"})
    ).status_code == 404

    profile = (await client.get("/api/profile/me")).json()
    assert profile["stats"]["feedbackCount"] == 0
    assert profile["stats"]["clickCount"] == 0
    assert profile["stats"]["originalOpenCount30d"] == 0
    assert profile["stats"]["expandCount30d"] == 2
    assert profile["topicWeights"] == []
    with sqlite3.connect(settings.local_web_db_path) as connection:
        events = connection.execute(
            """
            SELECT item_id, event_type, legacy_feedback_id
            FROM interaction_events ORDER BY id
            """
        ).fetchall()
    assert events == [("p1", "expand", None), ("p1", "expand", None)]


@pytest.mark.parametrize("path", ["/api/click", "/api/expand"])
async def test_interactions_only_accept_items_visible_to_that_user(
    client, make_client, settings, path
):
    owner_response = await client.post("/api/users", json=_credentials("贺泽宇"))
    owner_id = owner_response.json()["user"]["id"]
    private_item = _item("private")
    await localdb.replace_user_edition_items(
        settings.local_web_db_path,
        "2026-07-20",
        owner_id,
        [{**localdb.item_row_from_candidate(private_item), "rank": 0}],
    )

    assert (await client.post(path, json={"itemId": "private"})).status_code == 200

    other = await make_client()
    await other.post("/api/users", json=_credentials("马振翔"))
    response = await other.post(path, json={"itemId": "private"})
    assert response.status_code == 404
    assert response.json() == {"detail": "item not found"}


async def test_interaction_endpoints_report_user_deletion_race(
    client, settings, monkeypatch
):
    await _seed_run(settings.local_web_db_path, "2026-07-20", [_item("p1")], "run-1")
    await client.post("/api/users", json=_credentials("贺泽宇"))

    async def missing_user(*_args, **_kwargs):
        return None

    monkeypatch.setattr(localdb, "record_original_open", missing_user)
    click = await client.post("/api/click", json={"itemId": "p1"})
    assert click.status_code == 409
    assert click.json() == {"detail": "user no longer exists"}

    monkeypatch.setattr(localdb, "record_interaction_event", missing_user)
    expand = await client.post("/api/expand", json={"itemId": "p1"})
    assert expand.status_code == 409
    assert expand.json() == {"detail": "user no longer exists"}


async def test_favorites_roundtrip(client, settings, make_client):
    await _seed_run(
        settings.local_web_db_path, "2026-07-20", [_item("p1"), _item("p2")], "run-1"
    )
    await client.post("/api/users", json=_credentials("贺泽宇"))

    assert (await client.get("/api/favorites")).json() == {"items": []}
    response = await client.post("/api/favorites", json={"itemId": "p1", "on": True})
    assert response.json() == {"ok": True, "isFavorite": True}
    await client.post("/api/favorites", json={"itemId": "p2", "on": True})

    favorites = (await client.get("/api/favorites")).json()["items"]
    assert {item["id"] for item in favorites} == {"p1", "p2"}
    assert all(item["isFavorite"] for item in favorites)

    response = await client.post("/api/favorites", json={"itemId": "p1", "on": False})
    assert response.json() == {"ok": True, "isFavorite": False}
    favorites = (await client.get("/api/favorites")).json()["items"]
    assert [item["id"] for item in favorites] == ["p2"]

    anonymous = await make_client()
    assert (await anonymous.get("/api/favorites")).status_code == 401


async def test_comments_public_read_auth_write(client, settings, make_client):
    await _seed_run(settings.local_web_db_path, "2026-07-20", [_item("p1")], "run-1")
    anonymous = await make_client()
    assert (
        await anonymous.post("/api/comments", json={"itemId": "p1", "body": "x"})
    ).status_code == 401

    await client.post("/api/users", json=_credentials("贺泽宇"))
    posted = await client.post("/api/comments", json={"itemId": "p1", "body": "好文"})
    assert posted.status_code == 200
    comment = posted.json()["comment"]
    assert comment["nickname"] == "贺泽宇"
    assert comment["body"] == "好文"
    assert comment["createdAt"]

    listed = await anonymous.get("/api/comments", params={"itemId": "p1"})
    assert listed.status_code == 200
    assert [row["body"] for row in listed.json()["comments"]] == ["好文"]

    assert (
        await client.post("/api/comments", json={"itemId": "p1", "body": " " * 1001})
    ).status_code == 422


async def test_signals_global_pagination(client, settings):
    db_path = settings.local_web_db_path
    await _seed_run(db_path, "2026-07-19", [_item("o1"), _item("o2")], "run-old")
    await _seed_run(
        db_path, "2026-07-20", [_item(f"p{i:02d}") for i in range(20)], "run-new"
    )

    first = await client.get("/api/signals")
    assert first.status_code == 200
    data = first.json()
    assert len(data["items"]) == 15
    assert data["nextCursor"]
    # 最新一版在前，按 rank 升序
    assert [item["id"] for item in data["items"]] == [f"p{i:02d}" for i in range(15)]
    summary = data["items"][0]
    assert summary["reportDate"] == "2026-07-20"
    assert summary["rank"] == 0
    assert summary["topicIds"] == ["ai4s"]
    assert summary["explore"] is False
    assert summary["likeCount"] == 0
    assert summary["myFeedback"] == []
    assert summary["isFavorite"] is False

    second = await client.get(
        "/api/signals", params={"cursor": data["nextCursor"]}
    )
    page2 = second.json()
    assert [item["id"] for item in page2["items"]] == [
        *[f"p{i:02d}" for i in range(15, 20)],
        "o1",
        "o2",
    ]
    assert page2["nextCursor"] is None

    bad = await client.get("/api/signals", params={"cursor": "not-a-cursor"})
    assert bad.status_code == 400


async def test_signals_personal_fallback_when_anonymous(client, settings):
    await _seed_run(
        settings.local_web_db_path, "2026-07-20", [_item("p1"), _item("p2")], "run-1"
    )
    personal = await client.get("/api/signals", params={"sort": "personal"})
    global_page = await client.get("/api/signals", params={"sort": "global"})
    assert personal.status_code == 200
    assert [i["id"] for i in personal.json()["items"]] == [
        i["id"] for i in global_page.json()["items"]
    ]


async def test_new_user_after_daily_run_keeps_exact_public_order(client, settings):
    await _seed_run(
        settings.local_web_db_path,
        "2026-07-20",
        [
            _item("editor-first", total=0.2),
            _item("editor-second", total=0.9),
        ],
        "run-before-registration",
    )
    await client.post("/api/users", json=_credentials("贺泽宇"))

    global_page = await client.get("/api/signals", params={"sort": "global"})
    personal = await client.get("/api/signals", params={"sort": "personal"})

    assert [row["id"] for row in personal.json()["items"]] == [
        row["id"] for row in global_page.json()["items"]
    ] == ["editor-first", "editor-second"]


async def test_signals_personal_reranks_latest_edition(client, settings):
    db_path = settings.local_web_db_path
    # 旧版：5 条 agi 条目供用户点赞积累画像权重
    older = [_item(f"old{i}", topics=["agi"], total=0.6) for i in range(5)]
    await _seed_run(db_path, "2026-07-19", older, "run-old")
    latest = [
        _item("p1", topics=["ai4s"], total=0.55),
        _item("p2", topics=["agi"], total=0.5),
        _item("p3", topics=["agi"], total=0.4),
    ]
    await _seed_run(db_path, "2026-07-20", latest, "run-new")

    await client.post("/api/users", json=_credentials("贺泽宇"))
    for i in range(5):
        await client.post(
            "/api/feedback", json={"itemId": f"old{i}", "signal": "like", "on": True}
        )

    global_page = await client.get("/api/signals", params={"sort": "global"})
    # 全局序：最新一版按 rank 在前，随后是更早版本
    assert [i["id"] for i in global_page.json()["items"]] == [
        "p1",
        "p2",
        "p3",
        *[f"old{i}" for i in range(5)],
    ]

    personal = await client.get("/api/signals", params={"sort": "personal"})
    page = personal.json()
    # agi 权重约 0.67：p2(0.5) 反超 p1(0.55)，p3 仍垫底
    assert [i["id"] for i in page["items"]] == ["p2", "p1", "p3"]
    # 最新一版翻完后，游标切到全局序继续更早版本
    assert page["nextCursor"]
    second = await client.get(
        "/api/signals", params={"sort": "personal", "cursor": page["nextCursor"]}
    )
    assert [i["id"] for i in second.json()["items"]] == [f"old{i}" for i in range(5)]
    assert second.json()["nextCursor"] is None


async def test_signal_detail_and_404(client, settings):
    await _seed_run(
        settings.local_web_db_path,
        "2026-07-20",
        [
            _item(
                "p1",
                explore=True,
                image_url="https://images.example.org/p1.jpg",
                image_alt="Paper figure",
                image_source="rss",
            )
        ],
        "run-1",
    )
    response = await client.get("/api/signals/p1")
    assert response.status_code == 200
    data = response.json()
    assert data["id"] == "p1"
    assert data["bodyZh"] == "正文 p1"
    assert data["titleZh"] == "标题 p1"
    assert data["imageUrl"] == "https://images.example.org/p1.jpg"
    assert data["imageAlt"] == "Paper figure"
    assert data["imageSource"] == "rss"
    assert data["explore"] is True
    assert data["score"]["total"] == pytest.approx(0.5)
    assert data["comments"] == []
    assert data["myFeedback"] == []
    assert data["reportDate"] == "2026-07-20"

    assert (await client.get("/api/signals/missing")).status_code == 404


async def test_frontend_static_serving(client, settings, project_root):
    # web/out 不存在时返回提示 JSON
    missing = await client.get("/")
    assert missing.status_code == 503
    assert "detail" in missing.json()

    static_dir = settings.web_static_dir
    (static_dir / "_next" / "static").mkdir(parents=True)
    (static_dir / "index.html").write_text("<html>app</html>", encoding="utf-8")
    (static_dir / "_next" / "static" / "chunk.js").write_text(
        "console.log(1)", encoding="utf-8"
    )

    root = await client.get("/")
    assert root.status_code == 200
    assert root.text == "<html>app</html>"

    spa = await client.get("/signals/whatever")
    assert spa.status_code == 200
    assert spa.text == "<html>app</html>"

    asset = await client.get("/_next/static/chunk.js")
    assert asset.status_code == 200
    assert "immutable" in asset.headers["cache-control"]

    assert (await client.get("/_next/static/missing.js")).status_code == 404
    assert (await client.get("/api/unknown-path")).status_code == 404
    assert project_root is not None  # fixture 提供隔离项目根


# ---------------------------------------------------------------------------
# 用户主动订阅信息源
# ---------------------------------------------------------------------------


def _source_request_row(**overrides):
    """伪造一行 agent 处理完的 source_requests 记录。"""
    row = {
        "id": 1,
        "user_id": 1,
        "kind": "site",
        "name": "Example Blog",
        "url": "https://example.org/feed",
        "note": None,
        "duration": "long",
        "status": "resolved",
        "reply": "已添加该信息源。",
        "resolution": {"source_type": "rss"},
        "created_at": "2026-07-20T08:00:00+00:00",
        "resolved_at": "2026-07-20T08:01:00+00:00",
    }
    row.update(overrides)
    return row


async def test_source_endpoints_require_auth(client):
    assert (
        await client.post("/api/source-requests", json={"kind": "site", "name": "x"})
    ).status_code == 401
    assert (await client.get("/api/source-requests/mine")).status_code == 401
    assert (await client.get("/api/sources/mine")).status_code == 401
    assert (await client.delete("/api/sources/mine/1")).status_code == 401
    assert (await client.get("/api/interests/mine")).status_code == 401
    assert (await client.delete("/api/interests/mine/1")).status_code == 401


async def test_source_request_validates_input(client):
    await client.post("/api/users", json=_credentials("贺泽宇"))
    # url 非 http(s) 开头 → 422
    bad_url = await client.post(
        "/api/source-requests",
        json={"kind": "site", "name": "x", "url": "ftp://example.org"},
    )
    assert bad_url.status_code == 422
    # 非法 kind / duration → 422（web 层挡掉，避免落到 DB CHECK 约束）
    bad_kind = await client.post(
        "/api/source-requests", json={"kind": "podcast", "name": "x"}
    )
    assert bad_kind.status_code == 422
    bad_duration = await client.post(
        "/api/source-requests",
        json={"kind": "site", "name": "x", "duration": "forever"},
    )
    assert bad_duration.status_code == 422


async def test_source_request_happy_path(client, monkeypatch):
    await client.post("/api/users", json=_credentials("贺泽宇"))
    calls = {}

    async def fake_handle(settings, db_path, **kwargs):
        calls.update(kwargs)
        return _source_request_row(
            kind=kwargs["kind"],
            name=kwargs["name"],
            url=kwargs["url"],
            note=kwargs["note"],
            duration=kwargs["duration"],
        )

    monkeypatch.setattr(
        "autonews.web.webapi.source_agent.handle_source_request", fake_handle
    )
    response = await client.post(
        "/api/source-requests",
        json={
            "kind": "wechat",
            "name": "  机器之心  ",
            "url": "https://example.org/feed",
            "note": " 关注具身智能 ",
            "duration": "temp",
        },
    )
    assert response.status_code == 200
    request = response.json()["request"]
    assert request["kind"] == "wechat"
    assert request["name"] == "机器之心"  # str_strip_whitespace 生效
    assert request["url"] == "https://example.org/feed"
    assert request["note"] == "关注具身智能"
    assert request["duration"] == "temp"
    assert request["status"] == "resolved"
    assert request["reply"] == "已添加该信息源。"
    assert request["createdAt"] == "2026-07-20T08:00:00+00:00"
    assert request["resolvedAt"] == "2026-07-20T08:01:00+00:00"
    # agent 收到的关键字参数与 web 层透传一致
    assert calls.pop("user_id") >= 1
    assert calls == {
        "kind": "wechat",
        "name": "机器之心",
        "url": "https://example.org/feed",
        "note": "关注具身智能",
        "duration": "temp",
    }


async def test_source_requests_mine_lists_only_own(client, settings):
    db_path = settings.local_web_db_path
    alice = await localdb.create_user(
        db_path, "贺泽宇", token=localdb.new_user_token()
    )
    bob = await localdb.create_user(db_path, "马振翔", token=localdb.new_user_token())
    first = await localdb.create_source_request(
        db_path,
        alice["id"],
        kind="site",
        name="博客 A",
        url="https://a.example.org",
        note=None,
        duration="long",
    )
    second = await localdb.create_source_request(
        db_path,
        alice["id"],
        kind="wechat",
        name="公众号 B",
        url=None,
        note="备注",
        duration="temp",
    )
    await localdb.resolve_source_request(
        db_path,
        second["id"],
        status="resolved",
        reply="已添加。",
        resolution={"source_type": "wechat"},
    )
    await localdb.create_source_request(
        db_path,
        bob["id"],
        kind="topic",
        name="别人的请求",
        url=None,
        note=None,
        duration="long",
    )

    await client.post("/api/users", json=_credentials("贺泽宇"))
    response = await client.get("/api/source-requests/mine")
    assert response.status_code == 200
    requests = response.json()["requests"]
    # id DESC（新的在前），且不含别人的请求
    assert [row["id"] for row in requests] == [second["id"], first["id"]]
    assert requests[0]["kind"] == "wechat"
    assert requests[0]["status"] == "resolved"
    assert requests[0]["reply"] == "已添加。"
    assert requests[0]["resolvedAt"]
    assert requests[1]["status"] == "pending"
    assert requests[1]["reply"] is None
    assert requests[1]["resolvedAt"] is None
    # 内部字段不外泄
    assert "resolution" not in requests[0]
    assert "user_id" not in requests[0]


async def test_sources_mine_list_and_delete(client, settings):
    db_path = settings.local_web_db_path
    alice = await localdb.create_user(
        db_path, "贺泽宇", token=localdb.new_user_token()
    )
    bob = await localdb.create_user(db_path, "马振翔", token=localdb.new_user_token())
    mine = await localdb.upsert_user_source(
        db_path,
        alice["id"],
        request_id=None,
        name="博客 A",
        url="https://a.example.org/feed",
        source_type="rss",
        language="zh",
        weight=1.0,
        expires_at=None,
    )
    other = await localdb.upsert_user_source(
        db_path,
        bob["id"],
        request_id=None,
        name="别人的源",
        url="https://b.example.org/feed",
        source_type="site",
        language="en",
        weight=None,
        expires_at="2026-08-01T00:00:00+00:00",
    )

    await client.post("/api/users", json=_credentials("贺泽宇"))
    listed = await client.get("/api/sources/mine")
    assert listed.status_code == 200
    sources = listed.json()["sources"]
    assert [s["id"] for s in sources] == [mine["id"]]
    source = sources[0]
    assert source["name"] == "博客 A"
    assert source["url"] == "https://a.example.org/feed"
    assert source["sourceType"] == "rss"
    assert source["language"] == "zh"
    assert source["status"] == "active"
    assert source["expiresAt"] is None
    assert source["createdAt"]

    # 删别人的 / 不存在的 → 404
    missing = await client.delete(f"/api/sources/mine/{other['id']}")
    assert missing.status_code == 404
    assert missing.json() == {"detail": "source not found"}
    assert (await client.delete("/api/sources/mine/9999")).status_code == 404

    # 删自己的 → 200，随后列表为空（软删除被过滤）
    deleted = await client.delete(f"/api/sources/mine/{mine['id']}")
    assert deleted.status_code == 200
    assert deleted.json() == {"ok": True}
    assert (await client.get("/api/sources/mine")).json() == {"sources": []}


async def test_interests_mine_list_and_delete_is_user_scoped(client, settings):
    db_path = settings.local_web_db_path
    alice = await localdb.create_user(
        db_path, "interest-alice", token=localdb.new_user_token()
    )
    bob = await localdb.create_user(
        db_path, "interest-bob", token=localdb.new_user_token()
    )
    mine = await localdb.upsert_user_interest_subscription(
        db_path,
        alice["id"],
        request_id=None,
        kind="other",
        name="AI Agent 产品",
        raw_text="关注 AI Agent 产品，不要融资",
        query={"query": "AI Agent 产品", "exclude_terms": ["融资"]},
        query_hash="agent-product",
        topic_ids=["agi"],
        weight=1.0,
        expires_at=None,
    )
    other = await localdb.upsert_user_interest_subscription(
        db_path,
        bob["id"],
        request_id=None,
        kind="conference",
        name="NeurIPS 2026",
        raw_text="NeurIPS 2026",
        query={"query": "NeurIPS 2026", "venue": ["NeurIPS 2026"]},
        query_hash="neurips-2026",
        topic_ids=[],
        weight=1.0,
        expires_at=None,
    )

    await client.post("/api/users", json=_credentials("interest-alice"))
    response = await client.get("/api/interests/mine")
    assert response.status_code == 200
    interests = response.json()["interests"]
    assert [row["id"] for row in interests] == [mine["id"]]
    assert interests[0]["query"]["exclude_terms"] == ["融资"]
    assert interests[0]["topicIds"] == ["agi"]

    assert (await client.delete(f"/api/interests/mine/{other['id']}")).status_code == 404
    assert (await client.delete(f"/api/interests/mine/{mine['id']}")).json() == {
        "ok": True
    }
    assert (await client.get("/api/interests/mine")).json() == {"interests": []}


async def test_personal_signals_merge_user_edition_items(client, settings):
    db_path = settings.local_web_db_path
    await _seed_run(db_path, "2026-07-20", [_item("p1"), _item("p2")], "run-1")
    alice = await localdb.create_user(
        db_path, "贺泽宇", token=localdb.new_user_token()
    )
    # 个人版条目：与全局 p1 不同的新条目 u1
    personal_row = localdb.item_row_from_candidate(_item("u1"))
    personal_row["rank"] = 0
    await localdb.replace_user_edition_items(
        db_path, "2026-07-20", alice["id"], [personal_row]
    )

    await client.post("/api/users", json=_credentials("贺泽宇"))
    personal = await client.get("/api/signals", params={"sort": "personal"})
    assert personal.status_code == 200
    by_id = {item["id"]: item for item in personal.json()["items"]}
    assert set(by_id) == {"p1", "p2", "u1"}
    assert by_id["u1"]["personal"] is True
    assert by_id["p1"]["personal"] is False
    assert by_id["p2"]["personal"] is False

    # 全局排序不受个人条目影响，且 personal 字段恒存在
    global_page = await client.get("/api/signals", params={"sort": "global"})
    g_items = global_page.json()["items"]
    assert [item["id"] for item in g_items] == ["p1", "p2"]
    assert all(item["personal"] is False for item in g_items)


async def test_complete_personal_edition_is_exact_and_explainable(
    client, settings, make_client
):
    db_path = settings.local_web_db_path
    await _seed_run(
        db_path,
        "2026-07-20",
        [_item("p1"), _item("p2"), _item("p3")],
        "run-complete",
    )
    alice = await localdb.create_user(
        db_path, "complete-alice", token=localdb.new_user_token()
    )
    rows = []
    for rank, (item, origin, reasons) in enumerate(
        [
            (_item("p2"), "interest", ["命中你的保存检索：AI Agent"]),
            (_item("u1"), "source", ["来自你订阅的信息源：Example"]),
        ]
    ):
        row = localdb.item_row_from_candidate(item)
        row.update(rank=rank, origin=origin, personalization_reasons=reasons)
        rows.append(row)
    await localdb.replace_user_edition_items(
        db_path, "2026-07-20", alice["id"], rows, complete=True
    )

    await client.post("/api/users", json=_credentials("complete-alice"))
    response = await client.get("/api/signals", params={"sort": "personal"})
    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["id"] for item in items] == ["p2", "u1"]
    assert all(item["personal"] is True for item in items)
    assert [item["personalOrigin"] for item in items] == ["interest", "source"]
    assert items[0]["personalizationReasons"] == [
        "命中你的保存检索：AI Agent"
    ]
    # p1/p3 没有入选该用户的完整版，不得被全局列表重新追加。
    assert "p1" not in {item["id"] for item in items}
    assert "p3" not in {item["id"] for item in items}

    detail = await client.get("/api/signals/u1")
    assert detail.status_code == 200
    assert detail.json()["personal"] is True
    assert detail.json()["personalOrigin"] == "source"
    assert detail.json()["personalizationReasons"] == [
        "来自你订阅的信息源：Example"
    ]
    assert detail.json()["reportDate"] == "2026-07-20"
    assert (
        await client.post("/api/favorites", json={"itemId": "u1", "on": True})
    ).status_code == 200
    favorite = (await client.get("/api/favorites")).json()["items"][0]
    assert favorite["id"] == "u1"
    assert favorite["personal"] is True
    assert favorite["personalOrigin"] == "source"
    assert favorite["reportDate"] == "2026-07-20"

    anonymous = await make_client()
    bob_client = await make_client()
    await bob_client.post("/api/users", json=_credentials("马振翔"))
    assert (await anonymous.get("/api/signals/u1")).status_code == 404
    assert (
        await anonymous.get("/api/comments", params={"itemId": "u1"})
    ).status_code == 404
    assert (await bob_client.get("/api/signals/u1")).status_code == 404
    assert (
        await bob_client.post(
            "/api/feedback", json={"itemId": "u1", "signal": "like", "on": True}
        )
    ).status_code == 404
    assert (
        await bob_client.post("/api/favorites", json={"itemId": "u1", "on": True})
    ).status_code == 404
    assert (
        await bob_client.post(
            "/api/comments", json={"itemId": "u1", "body": "should stay private"}
        )
    ).status_code == 404
    # 公共日报条目仍允许匿名详情与评论读取。
    assert (await anonymous.get("/api/signals/p2")).status_code == 200
    assert (
        await anonymous.get("/api/comments", params={"itemId": "p2"})
    ).status_code == 200


async def test_personal_pagination_keeps_historical_personal_editions(client, settings):
    db_path = settings.local_web_db_path
    await _seed_run(db_path, "2026-07-18", [_item("public-old")], "run-old")
    await _seed_run(db_path, "2026-07-19", [_item("public-gap")], "run-gap")
    await _seed_run(db_path, "2026-07-20", [_item("public-new")], "run-new")
    user = await localdb.create_user(db_path, "history-user", token="history-token")
    for date, item_id in (
        ("2026-07-18", "personal-old"),
        ("2026-07-20", "personal-new"),
    ):
        row = localdb.item_row_from_candidate(_item(item_id))
        row.update(
            rank=0,
            origin="interest",
            personalization_reasons=[f"{date} 的个人检索"],
        )
        await localdb.replace_user_edition_items(
            db_path, date, user["id"], [row], complete=True
        )
    await client.post("/api/users", json=_credentials("history-user"))

    first = await client.get(
        "/api/signals", params={"sort": "personal", "limit": 1}
    )
    assert [row["id"] for row in first.json()["items"]] == ["personal-new"]
    second = await client.get(
        "/api/signals",
        params={
            "sort": "personal",
            "limit": 1,
            "cursor": first.json()["nextCursor"],
        },
    )
    assert [row["id"] for row in second.json()["items"]] == ["public-gap"]
    assert second.json()["items"][0]["reportDate"] == "2026-07-19"
    assert second.json()["items"][0]["personal"] is False

    third = await client.get(
        "/api/signals",
        params={
            "sort": "personal",
            "limit": 1,
            "cursor": second.json()["nextCursor"],
        },
    )
    assert [row["id"] for row in third.json()["items"]] == ["personal-old"]
    assert third.json()["items"][0]["reportDate"] == "2026-07-18"


async def test_empty_latest_personal_page_continues_to_older_history(client, settings):
    db_path = settings.local_web_db_path
    await _seed_run(db_path, "2026-07-26", [_item("older-item")], "run-older")
    await _seed_run(db_path, "2026-07-27", [], "run-empty")
    await client.post("/api/users", json=_credentials("贺泽宇"))

    response = await client.get("/api/signals", params={"sort": "personal"})

    assert response.status_code == 200
    assert [row["id"] for row in response.json()["items"]] == ["older-item"]
    assert response.json()["items"][0]["reportDate"] == "2026-07-26"


# ---------------------------------------------------------------------------
# 评论回复 / 评论数 / 站内通知
# ---------------------------------------------------------------------------


async def _login(client: httpx.AsyncClient, nickname: str) -> None:
    response = await client.post("/api/users", json=_credentials(nickname))
    assert response.status_code == 200


async def test_comment_reply_thread(client, settings, make_client):
    await _seed_run(settings.local_web_db_path, "2026-07-20", [_item("p1")], "run-1")
    await _login(client, "贺泽宇")
    bob = await make_client()
    await _login(bob, "马振翔")

    top = await client.post("/api/comments", json={"itemId": "p1", "body": "顶层"})
    assert top.status_code == 200
    top_comment = top.json()["comment"]
    # 顶层评论：parentId / replyToNickname 均为 null
    assert top_comment["parentId"] is None
    assert top_comment["replyToNickname"] is None

    reply = await bob.post(
        "/api/comments",
        json={"itemId": "p1", "body": "回复你", "parentId": top_comment["id"]},
    )
    assert reply.status_code == 200
    reply_comment = reply.json()["comment"]
    assert reply_comment["parentId"] == top_comment["id"]
    assert reply_comment["replyToNickname"] == "贺泽宇"

    # 匿名读取列表：回复链字段随列表下发，顺序仍按时间升序
    anonymous = await make_client()
    listed = await anonymous.get("/api/comments", params={"itemId": "p1"})
    comments = listed.json()["comments"]
    assert [row["id"] for row in comments] == [top_comment["id"], reply_comment["id"]]
    assert comments[0]["parentId"] is None
    assert comments[0]["replyToNickname"] is None
    assert comments[1]["parentId"] == top_comment["id"]
    assert comments[1]["replyToNickname"] == "贺泽宇"

    # 详情接口内嵌的评论同样带回复链字段
    detail = await anonymous.get("/api/signals/p1")
    assert detail.json()["comments"] == comments


async def test_comment_reply_rejects_invalid_parent(client, settings):
    await _seed_run(
        settings.local_web_db_path, "2026-07-20", [_item("p1"), _item("p2")], "run-1"
    )
    await _login(client, "贺泽宇")
    other = await client.post("/api/comments", json={"itemId": "p2", "body": "另一条"})

    # 父评论不存在 → 400
    missing = await client.post(
        "/api/comments", json={"itemId": "p1", "body": "x", "parentId": 9999}
    )
    assert missing.status_code == 400
    # 父评论属于其他 item → 400
    cross = await client.post(
        "/api/comments",
        json={"itemId": "p1", "body": "x", "parentId": other.json()["comment"]["id"]},
    )
    assert cross.status_code == 400
    # 非法 parentId 类型 → 422
    bad = await client.post(
        "/api/comments", json={"itemId": "p1", "body": "x", "parentId": -1}
    )
    assert bad.status_code == 422


async def test_comment_count_in_signal_payloads(client, settings):
    await _seed_run(
        settings.local_web_db_path, "2026-07-20", [_item("p1"), _item("p2")], "run-1"
    )
    await _login(client, "贺泽宇")

    # 评论前：列表与详情的统计为 0，预览为空。
    page = await client.get("/api/signals")
    assert {i["id"]: i["commentCount"] for i in page.json()["items"]} == {
        "p1": 0,
        "p2": 0,
    }
    assert {i["id"]: i["commentPreview"] for i in page.json()["items"]} == {
        "p1": [],
        "p2": [],
    }
    detail = (await client.get("/api/signals/p1")).json()
    assert detail["commentCount"] == 0
    assert detail["commentPreview"] == []

    top = (
        await client.post("/api/comments", json={"itemId": "p1", "body": "顶层"})
    ).json()["comment"]
    await client.post("/api/comments", json={"itemId": "p1", "body": "第二"})
    reply = (
        await client.post(
            "/api/comments",
            json={"itemId": "p1", "body": "第三（回复）", "parentId": top["id"]},
        )
    ).json()["comment"]
    fourth = (
        await client.post("/api/comments", json={"itemId": "p1", "body": "第四"})
    ).json()["comment"]
    newest = (
        await client.post("/api/comments", json={"itemId": "p1", "body": "最新"})
    ).json()["comment"]
    expected_preview = [reply, fourth, newest]

    # 五条评论只预览最新三条；截取后仍按时间正序，并保留回复链字段。
    page = await client.get("/api/signals")
    items = {item["id"]: item for item in page.json()["items"]}
    assert {item_id: item["commentCount"] for item_id, item in items.items()} == {
        "p1": 5,
        "p2": 0,
    }
    assert items["p1"]["commentPreview"] == expected_preview
    assert items["p2"]["commentPreview"] == []
    assert items["p1"]["commentPreview"][0]["parentId"] == top["id"]
    assert items["p1"]["commentPreview"][0]["replyToNickname"] == "贺泽宇"

    detail = (await client.get("/api/signals/p1")).json()
    assert detail["commentCount"] == 5
    assert detail["commentPreview"] == expected_preview
    assert len(detail["comments"]) == 5

    # 收藏列表的 summary 同样带 commentCount 和 commentPreview。
    await client.post("/api/favorites", json={"itemId": "p1", "on": True})
    favorites = (await client.get("/api/favorites")).json()["items"]
    assert [item["commentCount"] for item in favorites] == [5]
    assert favorites[0]["commentPreview"] == expected_preview


async def test_reply_generates_notification_for_parent_author(
    client, settings, make_client
):
    await _seed_run(settings.local_web_db_path, "2026-07-20", [_item("p1")], "run-1")
    await _login(client, "贺泽宇")
    bob = await make_client()
    await _login(bob, "马振翔")

    top = await client.post("/api/comments", json={"itemId": "p1", "body": "顶层评论"})

    # 自己回复自己：不产生通知
    await client.post(
        "/api/comments",
        json={"itemId": "p1", "body": "自回", "parentId": top.json()["comment"]["id"]},
    )
    mine = await client.get("/api/notifications")
    assert mine.json() == {"notifications": [], "unreadCount": 0}

    # bob 回复 alice：alice 收到 comment_reply 通知
    reply = await bob.post(
        "/api/comments",
        json={
            "itemId": "p1",
            "body": "同意你的看法，补充一点……",
            "parentId": top.json()["comment"]["id"],
        },
    )
    reply_comment = reply.json()["comment"]

    listed = await client.get("/api/notifications")
    assert listed.status_code == 200
    data = listed.json()
    assert data["unreadCount"] == 1
    assert len(data["notifications"]) == 1
    notification = data["notifications"][0]
    assert notification["type"] == "comment_reply"
    assert notification["itemId"] == "p1"
    assert notification["itemTitle"] == "Paper p1"
    assert notification["fromNickname"] == "马振翔"
    assert notification["excerpt"] == "同意你的看法，补充一点……"
    assert notification["commentId"] == reply_comment["id"]
    assert notification["createdAt"]
    assert notification["readAt"] is None

    # 回复者本人没有通知
    assert (await bob.get("/api/notifications")).json() == {
        "notifications": [],
        "unreadCount": 0,
    }


async def test_notifications_mark_read(client, settings, make_client):
    await _seed_run(settings.local_web_db_path, "2026-07-20", [_item("p1")], "run-1")
    await _login(client, "贺泽宇")
    bob = await make_client()
    await _login(bob, "马振翔")
    carol = await make_client()
    await _login(carol, "周元桢")

    top = (await client.post("/api/comments", json={"itemId": "p1", "body": "顶层"})).json()[
        "comment"
    ]
    for bot, text in ((bob, "回复一"), (carol, "回复二")):
        await bot.post(
            "/api/comments",
            json={"itemId": "p1", "body": text, "parentId": top["id"]},
        )

    data = (await client.get("/api/notifications")).json()
    assert data["unreadCount"] == 2
    # 最新在前
    assert [n["fromNickname"] for n in data["notifications"]] == ["周元桢", "马振翔"]

    # 按 ids 标已读其中一条
    first_id = data["notifications"][0]["id"]
    marked = await client.post("/api/notifications/read", json={"ids": [first_id]})
    assert marked.json() == {"ok": True}
    data = (await client.get("/api/notifications")).json()
    assert data["unreadCount"] == 1
    by_id = {n["id"]: n for n in data["notifications"]}
    assert by_id[first_id]["readAt"] is not None

    # 不传 ids：全部标已读
    assert (await client.post("/api/notifications/read", json={})).json() == {
        "ok": True
    }
    data = (await client.get("/api/notifications")).json()
    assert data["unreadCount"] == 0
    assert all(n["readAt"] is not None for n in data["notifications"])


async def test_notifications_require_auth(client):
    assert (await client.get("/api/notifications")).status_code == 401
    assert (await client.post("/api/notifications/read", json={})).status_code == 401


# ---------------------------------------------------------------------------
# 个人头像（一人一张，上传即覆盖）
# ---------------------------------------------------------------------------


def _png(width: int = 256, height: int = 256, *, trailing: bytes = b"") -> bytes:
    body = width.to_bytes(4, "big") + height.to_bytes(4, "big") + bytes([8, 6, 0, 0, 0])
    return (
        b"\x89PNG\r\n\x1a\n"
        + len(body).to_bytes(4, "big")
        + b"IHDR"
        + body
        + b"\x00\x00\x00\x00"
        + trailing
    )


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


async def test_avatar_upload_replaces_previous_and_updates_me(client):
    await _login(client, "贺泽宇")
    user_id = (await client.get("/api/me")).json()["user"]["id"]
    assert (await client.get("/api/me")).json()["user"]["avatarVersion"] is None

    first_bytes = _png(trailing=b"\x01")
    first = await client.post(
        "/api/profile/avatar", json={"dataBase64": _b64(first_bytes)}
    )
    assert first.status_code == 200
    first_version = first.json()["avatarVersion"]
    assert first.json()["ok"] is True
    assert (await client.get("/api/me")).json()["user"]["avatarVersion"] == first_version

    served = await client.get(f"/api/users/{user_id}/avatar")
    assert served.status_code == 200
    assert served.content == first_bytes

    # 上传新的自动覆盖旧的：版本号变化，取图返回新字节
    second_bytes = _png(trailing=b"\x02\x02")
    second = await client.post(
        "/api/profile/avatar", json={"dataBase64": _b64(second_bytes)}
    )
    assert second.status_code == 200
    second_version = second.json()["avatarVersion"]
    assert second_version != first_version
    assert (await client.get("/api/me")).json()["user"]["avatarVersion"] == (
        second_version
    )

    served = await client.get(f"/api/users/{user_id}/avatar")
    assert served.content == second_bytes


async def test_avatar_upload_is_idempotent_for_identical_bytes(client):
    await _login(client, "贺泽宇")
    payload = {"dataBase64": _b64(_png())}

    first = await client.post("/api/profile/avatar", json=payload)
    second = await client.post("/api/profile/avatar", json=payload)

    # 版本号是内容寻址的，同一份字节重复上传不会换 URL
    assert first.json()["avatarVersion"] == second.json()["avatarVersion"]


async def test_avatar_serve_is_public_and_content_type_is_sniffed(client, make_client):
    await _login(client, "贺泽宇")
    user_id = (await client.get("/api/me")).json()["user"]["id"]
    await client.post("/api/profile/avatar", json={"dataBase64": _b64(_png())})

    anonymous = await make_client()
    served = await anonymous.get(f"/api/users/{user_id}/avatar")

    assert served.status_code == 200
    # 请求从未声明过类型；这个值完全来自服务端的字节嗅探
    assert served.headers["content-type"] == "image/png"
    assert served.headers["x-content-type-options"] == "nosniff"
    assert served.headers["content-disposition"] == "inline"
    assert served.headers["etag"]


async def test_avatar_cache_headers_depend_on_the_version_query(client):
    await _login(client, "贺泽宇")
    user_id = (await client.get("/api/me")).json()["user"]["id"]
    image = _png()
    version = (
        await client.post("/api/profile/avatar", json={"dataBase64": _b64(image)})
    ).json()["avatarVersion"]

    hit = await client.get(f"/api/users/{user_id}/avatar", params={"v": version})
    assert hit.headers["cache-control"] == "public, max-age=31536000, immutable"

    # 版本不匹配（或裸地址）时绝不长缓存，但仍然返回当前字节
    for params in ({"v": "stale-version"}, None):
        response = await client.get(f"/api/users/{user_id}/avatar", params=params)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert response.content == image


@pytest.mark.parametrize("template", ['"{v}"', 'W/"{v}"', "*", '"other", "{v}"'])
async def test_avatar_if_none_match_returns_304_without_a_body(client, template):
    await _login(client, "贺泽宇")
    user_id = (await client.get("/api/me")).json()["user"]["id"]
    version = (
        await client.post("/api/profile/avatar", json={"dataBase64": _b64(_png())})
    ).json()["avatarVersion"]

    response = await client.get(
        f"/api/users/{user_id}/avatar",
        headers={"If-None-Match": template.format(v=version)},
    )

    assert response.status_code == 304
    assert response.content == b""
    assert "content-length" not in response.headers
    assert response.headers["etag"] == f'"{version}"'


async def test_avatar_if_none_match_with_a_stale_tag_serves_the_image(client):
    await _login(client, "贺泽宇")
    user_id = (await client.get("/api/me")).json()["user"]["id"]
    await client.post("/api/profile/avatar", json={"dataBase64": _b64(_png())})

    response = await client.get(
        f"/api/users/{user_id}/avatar", headers={"If-None-Match": '"stale"'}
    )

    assert response.status_code == 200


async def test_avatar_upload_rejects_scriptable_and_unsupported_payloads(client):
    await _login(client, "贺泽宇")

    svg = await client.post(
        "/api/profile/avatar",
        json={"dataBase64": _b64(b'<svg xmlns="..." onload="alert(1)"/>')},
    )
    assert svg.status_code == 400
    assert svg.json()["detail"] == AVATAR_FORMAT_MESSAGE

    bad_base64 = await client.post(
        "/api/profile/avatar", json={"dataBase64": "not base64!"}
    )
    assert bad_base64.status_code == 400
    assert bad_base64.json()["detail"] == AVATAR_DECODE_FAILED_MESSAGE

    bomb = await client.post(
        "/api/profile/avatar", json={"dataBase64": _b64(_png(30000, 30000))}
    )
    assert bomb.status_code == 400
    assert bomb.json()["detail"] == AVATAR_DIMENSION_MESSAGE

    # 上传后仍然没有头像：所有拒绝路径都不落库
    user_id = (await client.get("/api/me")).json()["user"]["id"]
    assert (await client.get("/api/me")).json()["user"]["avatarVersion"] is None
    assert (await client.get(f"/api/users/{user_id}/avatar")).status_code == 404


async def test_avatar_upload_rejects_oversize_payloads(client):
    await _login(client, "贺泽宇")

    # 超出模型 max_length：pydantic 校验失败
    too_long = await client.post(
        "/api/profile/avatar",
        json={"dataBase64": "A" * (MAX_AVATAR_BASE64_CHARS + 1)},
    )
    assert too_long.status_code == 422

    # 声明的 Content-Length 超过信封上限：在读 body 之前就 413
    huge = await client.post(
        "/api/profile/avatar",
        content=b"{}",
        headers={
            "Content-Type": "application/json",
            "Content-Length": str(MAX_AVATAR_BODY_BYTES + 1),
        },
    )
    assert huge.status_code == 413
    assert huge.json()["detail"] == AVATAR_TOO_LARGE_MESSAGE


async def test_avatar_upload_rejects_a_malformed_envelope(client):
    await _login(client, "贺泽宇")

    not_json = await client.post(
        "/api/profile/avatar",
        content=b"not json",
        headers={"Content-Type": "application/json"},
    )
    assert not_json.status_code == 422
    assert not_json.json()["detail"] == "invalid JSON body"

    missing_field = await client.post("/api/profile/avatar", json={"data": "AAAA"})
    assert missing_field.status_code == 422

    # 客户端声明的类型没有任何作用：只有 dataBase64 会被读取
    ignored = await client.post(
        "/api/profile/avatar",
        json={"dataBase64": _b64(_png()), "contentType": "image/svg+xml"},
    )
    assert ignored.status_code == 200


async def test_avatar_endpoints_require_login_except_serving(client, make_client):
    await _login(client, "贺泽宇")
    user_id = (await client.get("/api/me")).json()["user"]["id"]
    await client.post("/api/profile/avatar", json={"dataBase64": _b64(_png())})

    anonymous = await make_client()
    assert (
        await anonymous.post("/api/profile/avatar", json={"dataBase64": _b64(_png())})
    ).status_code == 401
    assert (await anonymous.delete("/api/profile/avatar")).status_code == 401
    # 取图公开：评论区作者昵称本来就对匿名访客可见
    assert (await anonymous.get(f"/api/users/{user_id}/avatar")).status_code == 200


async def test_avatar_delete_reverts_to_no_avatar_and_is_idempotent(client):
    await _login(client, "贺泽宇")
    user_id = (await client.get("/api/me")).json()["user"]["id"]
    await client.post("/api/profile/avatar", json={"dataBase64": _b64(_png())})

    first = await client.delete("/api/profile/avatar")
    assert first.status_code == 200
    assert first.json() == {"ok": True, "avatarVersion": None}
    assert (await client.get("/api/me")).json()["user"]["avatarVersion"] is None
    assert (await client.get(f"/api/users/{user_id}/avatar")).status_code == 404

    # 没有头像时再删一次也是 ok
    assert (await client.delete("/api/profile/avatar")).status_code == 200


async def test_avatar_missing_and_unknown_user_are_indistinguishable(client):
    await _login(client, "贺泽宇")
    user_id = (await client.get("/api/me")).json()["user"]["id"]

    without_avatar = await client.get(f"/api/users/{user_id}/avatar")
    unknown_user = await client.get("/api/users/999999/avatar")

    assert without_avatar.status_code == unknown_user.status_code == 404
    assert without_avatar.json() == unknown_user.json() == {"detail": "avatar not found"}


async def test_avatar_route_rejects_a_non_integer_user_id(client):
    response = await client.get("/api/users/abc/avatar")

    # 422 来自 FastAPI 的路径校验，发生在触库之前；响应体是 JSON 而不是
    # SPA 兜底路由返回的 HTML。
    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/json")


async def test_comment_payload_carries_author_id_and_avatar_version(
    client, settings, make_client
):
    await _seed_run(settings.local_web_db_path, "2026-07-20", [_item("p1")], "run-1")
    await _login(client, "贺泽宇")
    version = (
        await client.post("/api/profile/avatar", json={"dataBase64": _b64(_png())})
    ).json()["avatarVersion"]
    user_id = (await client.get("/api/me")).json()["user"]["id"]

    bob = await make_client()
    await _login(bob, "马振翔")
    bob_id = (await bob.get("/api/me")).json()["user"]["id"]

    posted = await client.post("/api/comments", json={"itemId": "p1", "body": "顶层"})
    assert posted.json()["comment"]["userId"] == user_id
    assert posted.json()["comment"]["avatarVersion"] == version

    bob_posted = await bob.post("/api/comments", json={"itemId": "p1", "body": "无头像"})
    assert bob_posted.json()["comment"]["userId"] == bob_id
    assert bob_posted.json()["comment"]["avatarVersion"] is None

    # 匿名读评论也拿到作者 id 与头像版本，才能渲染头像
    anonymous = await make_client()
    listed = (await anonymous.get("/api/comments?itemId=p1")).json()["comments"]
    assert [(c["userId"], c["avatarVersion"]) for c in listed] == [
        (user_id, version),
        (bob_id, None),
    ]


async def test_login_response_includes_avatar_version_for_a_brand_new_user(client):
    """守 _user_payload 的 .get()：首次注册走的是手工构造的 user dict。"""

    response = await client.post("/api/users", json=_credentials("贺泽宇"))

    assert response.status_code == 200
    assert response.json()["user"]["avatarVersion"] is None
