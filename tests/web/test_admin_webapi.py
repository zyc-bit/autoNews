from __future__ import annotations

import hashlib
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from autonews.web import admin
from autonews.db import localdb
from autonews.pipeline import storage
from autonews.core.models import CandidateItem, NewsRun, ScoreBreakdown
from autonews.core.settings import load_project_settings
from autonews.web.webapi import create_app

# 面板口令：长度合规且足够特征化，便于断言它不出现在任何响应正文里。
ADMIN_TOKEN = "panel-secret-0123456789abcdef"
USER_PASSWORD = "panel-user-password"

# 落库的 run metadata：既覆盖 _run_payload 显式建模的键，也带一个未建模的
# 新键（应出现在 extraKeys）。
_RUN_METADATA: dict[str, Any] = {
    "items_selected": 3,
    "records_collected": 42,
    "explore_items": 1,
    "arxiv_ratio": 0.25,
    "sources_total": 5,
    "sources_ok": 4,
    "sources_empty": 0,
    "sources_failed": ["broken-feed"],
    "records_by_type": {"arxiv": 3},
    "themes": ["AI for Science"],
    "risk_flags": ["单一来源"],
    "stage_stats": {"fetch": {"seconds": 1.5}},
    "seen_keys_loaded": 7,
    "pipeline_variant": "b",
}


def _item(item_id: str, *, topics: list[str] | None = None, total: float = 0.5) -> CandidateItem:
    return CandidateItem(
        id=item_id,
        title=f"Paper {item_id}",
        url=f"https://example.org/{item_id}",
        source="arxiv",
        source_type="arxiv",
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
    )


def _run(
    date: str, items: list[CandidateItem], run_id: str, metadata: dict[str, Any] | None = None
) -> NewsRun:
    return NewsRun(
        id=run_id,
        generated_at=datetime.fromisoformat(date).replace(tzinfo=UTC),
        since="24h",
        limit=len(items),
        items=items,
        markdown=f"# 每日前沿速递 - {date}",
        brief_zh=f"导读 {date}",
        metadata=dict(metadata or {"sources_total": 3}),
    )


async def _seed_run(
    db_path,
    date: str,
    items: list[CandidateItem],
    run_id: str,
    metadata: dict[str, Any] | None = None,
) -> NewsRun:
    run = _run(date, items, run_id, metadata)
    await localdb.save_run_localdb(db_path, date, run)
    return run


async def _login(client: httpx.AsyncClient, nickname: str) -> None:
    response = await client.post(
        "/api/users",
        json={
            "nickname": nickname,
            "password": USER_PASSWORD,
            "passwordConfirmation": USER_PASSWORD,
        },
    )
    assert response.status_code == 200


async def _admin_login(client: httpx.AsyncClient, token: str = ADMIN_TOKEN) -> httpx.Response:
    return await client.post("/api/admin/session", json={"token": token})


@pytest.fixture()
def base_settings(project_root):
    """未配置口令的设置：面板整体关闭。"""
    return load_project_settings(project_root, require_openai_key=False)


@pytest.fixture()
def settings(base_settings):
    return base_settings.model_copy(update={"admin_token": ADMIN_TOKEN})


@pytest.fixture()
def app(settings):
    return create_app(settings)


@pytest.fixture()
async def make_client(app):
    clients: list[httpx.AsyncClient] = []

    async def factory(target=None) -> httpx.AsyncClient:
        # 不传 target 时复用默认 app；传入则用于另一份设置构造的 app。
        transport = httpx.ASGITransport(app=target or app)
        client = httpx.AsyncClient(transport=transport, base_url="http://testserver")
        clients.append(client)
        return client

    yield factory
    for client in clients:
        await client.aclose()


@pytest.fixture()
async def client(make_client):
    return await make_client()


@pytest.fixture()
async def admin_client(client):
    assert (await _admin_login(client)).status_code == 200
    return client


async def _seed_site(settings, make_client) -> dict[str, Any]:
    """一天公共日报 + 两个活跃用户 + 一个从未互动的用户 + 一份个人版。"""

    db_path = settings.local_web_db_path
    today = datetime.now(UTC).date().isoformat()
    await _seed_run(
        db_path,
        today,
        [_item("p1"), _item("p2"), _item("p3")],
        "run-today",
        metadata=_RUN_METADATA,
    )

    alice_client = await make_client()
    await _login(alice_client, "贺泽宇")
    await alice_client.post(
        "/api/feedback", json={"itemId": "p1", "signal": "like", "on": True}
    )
    await alice_client.post("/api/click", json={"itemId": "p2"})
    # 原始事件保留真实 PV；同一条原文重复打开不会重复影响画像 click 信号。
    await alice_client.post("/api/click", json={"itemId": "p2"})
    await alice_client.post("/api/expand", json={"itemId": "p1"})
    await alice_client.post("/api/expand", json={"itemId": "p1"})
    await alice_client.post("/api/favorites", json={"itemId": "p1", "on": True})
    await alice_client.post("/api/comments", json={"itemId": "p1", "body": "值得一读"})

    bob_client = await make_client()
    await _login(bob_client, "马振翔")
    await bob_client.post(
        "/api/feedback", json={"itemId": "p1", "signal": "dislike", "on": True}
    )

    alice = await localdb.get_user_by_nickname(db_path, "贺泽宇")
    bob = await localdb.get_user_by_nickname(db_path, "马振翔")
    carol = await localdb.create_user(db_path, "周元桢", token=localdb.new_user_token())

    await localdb.update_user_profile(
        db_path, alice["id"], profile_text="关注 AI for Science 的进展。", cursor=2
    )
    await localdb.upsert_user_source(
        db_path,
        alice["id"],
        request_id=None,
        name="订阅源 A",
        url="https://a.example.org/feed",
        source_type="rss",
        language="zh",
        weight=1.0,
        expires_at=None,
    )
    await localdb.create_source_request(
        db_path,
        alice["id"],
        kind="site",
        name="待处理站点",
        url="https://pending.example.org",
        note=None,
        duration="long",
    )

    rows = []
    for rank, (item_id, origin) in enumerate(
        [("p1", "core"), ("u1", "source"), ("u2", "interest")]
    ):
        row = localdb.item_row_from_candidate(_item(item_id))
        row.update(rank=rank, origin=origin)
        rows.append(row)
    await localdb.replace_user_edition_items(
        db_path, today, alice["id"], rows, complete=True
    )

    return {
        "today": today,
        "贺泽宇": alice["id"],
        "马振翔": bob["id"],
        "周元桢": carol["id"],
        "alice_token": alice["token"],
    }


# ---------------------------------------------------------------------------
# 开关与认证
# ---------------------------------------------------------------------------


async def test_admin_endpoints_are_404_when_token_unset(base_settings, make_client):
    assert base_settings.admin_token is None
    disabled = await make_client(create_app(base_settings))

    assert (
        await disabled.post("/api/admin/session", json={"token": ADMIN_TOKEN})
    ).status_code == 404
    assert (await disabled.delete("/api/admin/session")).status_code == 404
    assert (await disabled.get("/api/admin/overview")).status_code == 404
    assert (await disabled.get("/api/admin/users")).status_code == 404
    assert (await disabled.get("/api/admin/users/1")).status_code == 404


async def test_admin_reads_require_a_valid_session_cookie(client):
    for path in ("/api/admin/overview", "/api/admin/users", "/api/admin/users/1"):
        response = await client.get(path)
        assert response.status_code == 401
        assert response.json() == {"detail": "admin authentication required"}

    # 伪造的 cookie 值（正确长度的 sha256 形状）同样不被接受
    client.cookies.set(admin.COOKIE_NAME, "0" * 64)
    assert (await client.get("/api/admin/overview")).status_code == 401


async def test_admin_login_sets_httponly_cookie_and_unlocks_reads(client, settings):
    db_path = settings.local_web_db_path
    await _seed_run(db_path, "2026-07-20", [_item("p1")], "run-1")
    user = await localdb.create_user(db_path, "dana", token=localdb.new_user_token())

    response = await _admin_login(client)
    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "expiresIn": admin.COOKIE_MAX_AGE_SECONDS,
    }
    assert client.cookies[admin.COOKIE_NAME] == admin.session_value(ADMIN_TOKEN)
    set_cookie = response.headers["set-cookie"]
    assert "HttpOnly" in set_cookie
    # 明文口令不进 cookie
    assert ADMIN_TOKEN not in set_cookie

    assert (await client.get("/api/admin/overview")).status_code == 200
    assert (await client.get("/api/admin/users")).status_code == 200
    assert (await client.get(f"/api/admin/users/{user['id']}")).status_code == 200


async def test_admin_login_rejects_wrong_password_then_throttles(client):
    for _ in range(admin.FAILURE_THRESHOLD):
        response = await _admin_login(client, "wrong-password")
        assert response.status_code == 401
        assert response.json() == {"detail": "口令不正确"}
        assert admin.COOKIE_NAME not in client.cookies

    throttled = await _admin_login(client, "wrong-password")
    assert throttled.status_code == 429
    assert int(throttled.headers["Retry-After"]) >= 1
    # 退避期内即使口令正确也不放行
    assert (await _admin_login(client)).status_code == 429


async def test_non_ascii_credentials_are_rejected_not_crashed(
    client, make_client, settings
):
    # secrets.compare_digest 对非 ASCII str 会抛 TypeError；非 ASCII 的口令或
    # 伪造 cookie 必须走到 401，而不是把请求打成 500。
    assert (await _admin_login(client, "中文口令中文口令中文口令")).status_code == 401

    forged = await client.get(
        "/api/admin/overview",
        headers={b"cookie": f"{admin.COOKIE_NAME}=é".encode("latin-1")},
    )
    assert forged.status_code == 401

    # 非 ASCII 口令本身也要能正常登录
    chinese_token = "面板口令-0123456789abcdef"
    chinese = await make_client(
        create_app(settings.model_copy(update={"admin_token": chinese_token}))
    )
    assert (await _admin_login(chinese, chinese_token)).status_code == 200
    assert (await chinese.get("/api/admin/users")).status_code == 200


async def test_admin_logout_clears_the_session(admin_client):
    assert (await admin_client.get("/api/admin/overview")).status_code == 200

    logout = await admin_client.delete("/api/admin/session")
    assert logout.status_code == 200
    assert logout.json() == {"ok": True}
    assert admin_client.cookies.get(admin.COOKIE_NAME) in (None, "")

    assert (await admin_client.get("/api/admin/overview")).status_code == 401


# ---------------------------------------------------------------------------
# overview
# ---------------------------------------------------------------------------


async def test_overview_reports_site_status_totals_activity_and_runs(
    admin_client, settings, make_client
):
    seeded = await _seed_site(settings, make_client)

    response = await admin_client.get("/api/admin/overview")
    assert response.status_code == 200
    data = response.json()

    site = data["site"]
    assert site["freshness"] == "fresh"
    assert site["todayHasRun"] is True
    assert site["latestRunAgeHours"] is not None
    assert site["latestRun"]["runId"] == "run-today"
    assert site["database"]["present"] is True
    assert site["database"]["sizeBytes"] > 0
    # web/out 未构建
    assert site["staticBuild"]["present"] is False

    totals = data["totals"]
    assert totals["users"] == 3
    assert totals["runs"] == 1
    # 公共日报 3 条 + 个人版新增 u1/u2
    assert totals["items"] == 5
    assert totals["editionItems"] == 3
    assert totals["userEditions"] == 1
    assert totals["feedbackBySignal"] == {"like": 1, "dislike": 1, "click": 1}
    assert totals["feedback"] == 3
    assert totals["interactionEvents30d"] == 4
    assert totals["interactionEventsByType30d"] == {
        "original_open": 2,
        "expand": 2,
    }
    assert totals["favorites"] == 1
    assert totals["comments"] == 1
    assert totals["userSourcesByStatus"] == {"active": 1}
    assert totals["sourceRequestsByStatus"] == {"pending": 1}
    assert totals["topicWeights"] >= 1

    activity = data["activity"]
    assert len(activity) == localdb.ADMIN_ACTIVITY_DAYS
    assert [entry["date"] for entry in activity] == sorted(
        entry["date"] for entry in activity
    )
    assert activity[-1]["date"] == seeded["today"]
    today_entry = activity[-1]
    assert today_entry["hasRun"] is True
    assert today_entry["runId"] == "run-today"
    assert today_entry["editionItems"] == 3
    assert today_entry["feedback"] == 3
    assert today_entry["activeUsers"] == 2
    assert today_entry["originalOpens"] == 2
    assert today_entry["expands"] == 2
    assert today_entry["comments"] == 1
    assert today_entry["personalEditions"] == 1
    assert today_entry["completePersonalEditions"] == 1
    assert all(entry["hasRun"] is False for entry in activity[:-1])
    assert site["missingDates"] == [entry["date"] for entry in activity[:-1]]

    assert len(data["runs"]) == 1
    run = data["runs"][0]
    assert run == site["latestRun"]
    assert run["reportDate"] == seeded["today"]
    assert run["editionItems"] == 3
    assert run["itemsSelected"] == 3
    assert run["recordsCollected"] == 42
    assert run["exploreItems"] == 1
    assert run["arxivRatio"] == pytest.approx(0.25)
    assert run["sourcesTotal"] == 5
    assert run["sourcesOk"] == 4
    assert run["sourcesFailed"] == ["broken-feed"]
    assert run["recordsByType"] == {"arxiv": 3}
    assert run["themes"] == ["AI for Science"]
    assert run["riskFlagCount"] == 1
    assert run["seenKeysLoaded"] == 7
    assert run["stageStats"] == {"fetch": {"seconds": 1.5}}
    assert run["markdownLength"] > 0
    assert run["briefLength"] > 0
    # 未建模的新元数据键会露头。
    assert run["extraKeys"] == ["pipeline_variant"]
    assert run["sync"]["fromReportJson"] is False
    assert run["sync"]["localdb"] is None
    assert run["errors"] == {}


async def test_overview_reports_engagement_aggregates(
    admin_client, settings, make_client
):
    seeded = await _seed_site(settings, make_client)

    data = (await admin_client.get("/api/admin/overview")).json()

    assert data["sourceHealth"] == [
        {
            "source": "arxiv",
            "likes": 1,
            "dislikes": 1,
            "users": 2,
            "wilsonLower": pytest.approx(0.0945, abs=1e-3),
            "hint": None,
        }
    ]

    # p3 无人互动，不进榜；p1 的互动权重高于仅有点击的 p2
    assert [row["id"] for row in data["topItems"]] == ["p1", "p2"]
    top = data["topItems"][0]
    assert top["title"] == "标题 p1"
    assert top["reportDate"] == seeded["today"]
    assert (top["likes"], top["dislikes"], top["favorites"], top["comments"]) == (
        1,
        1,
        1,
        1,
    )
    assert data["topItems"][1]["clicks"] == 1
    assert data["topItems"][0]["expands30d"] == 2
    assert data["topItems"][1]["originalOpens30d"] == 2

    assert len(data["recentComments"]) == 1
    comment = data["recentComments"][0]
    assert comment["userId"] == seeded["贺泽宇"]
    assert comment["nickname"] == "贺泽宇"
    assert comment["itemId"] == "p1"
    assert comment["itemTitle"] == "标题 p1"
    assert comment["body"] == "值得一读"
    assert comment["isReply"] is False
    assert comment["createdAt"]

    assert len(data["pendingSourceRequests"]) == 1
    request = data["pendingSourceRequests"][0]
    assert request["userId"] == seeded["贺泽宇"]
    assert request["nickname"] == "贺泽宇"
    assert request["kind"] == "site"
    assert request["name"] == "待处理站点"
    assert request["duration"] == "long"


async def test_raw_event_only_activity_is_visible_and_old_events_are_excluded(
    admin_client, settings, make_client
):
    today = datetime.now(UTC).date().isoformat()
    await _seed_run(
        settings.local_web_db_path,
        today,
        [_item("event-current"), _item("event-old")],
        "run-events",
    )

    current_client = await make_client()
    await _login(current_client, "李恒杰")
    assert (
        await current_client.post("/api/expand", json={"itemId": "event-current"})
    ).status_code == 200

    old_client = await make_client()
    await _login(old_client, "杨振宇")
    assert (
        await old_client.post("/api/expand", json={"itemId": "event-old"})
    ).status_code == 200
    old_user = await localdb.get_user_by_nickname(
        settings.local_web_db_path, "杨振宇"
    )
    old_at = (datetime.now(UTC) - timedelta(days=31)).isoformat()
    with sqlite3.connect(settings.local_web_db_path) as connection:
        connection.execute(
            "UPDATE interaction_events SET created_at = ? WHERE user_id = ?",
            (old_at, old_user["id"]),
        )
        connection.commit()

    overview = (await admin_client.get("/api/admin/overview")).json()
    assert overview["totals"]["interactionEvents30d"] == 1
    assert overview["totals"]["interactionEventsByType30d"] == {"expand": 1}
    assert overview["activity"][-1]["feedback"] == 0
    assert overview["activity"][-1]["activeUsers"] == 1
    assert overview["activity"][-1]["originalOpens"] == 0
    assert overview["activity"][-1]["expands"] == 1
    assert [row["id"] for row in overview["topItems"]] == ["event-current"]
    assert overview["topItems"][0]["expands30d"] == 1

    users = {
        row["nickname"]: row
        for row in (await admin_client.get("/api/admin/users")).json()["users"]
    }
    assert users["李恒杰"]["feedbackCount"] == 0
    assert users["李恒杰"]["expandCount30d"] == 1
    assert users["李恒杰"]["lastActiveAt"] is not None
    assert users["杨振宇"]["expandCount30d"] == 0
    assert users["杨振宇"]["lastActiveAt"] is None


async def test_overview_reads_localdb_status_from_the_report_json(
    admin_client, settings
):
    db_path = settings.local_web_db_path
    today = datetime.now(UTC).date().isoformat()
    run = _run(
        today,
        [_item("p1")],
        "run-localdb-status",
        metadata={"items_selected": 1},
    )
    # 业务库事务无法把自身结果写入同一行；最终状态只追加到磁盘报告。
    await localdb.save_run_localdb(db_path, today, run)
    run.metadata["localdb"] = "failed"
    run.metadata["localdb_error"] = "业务库写入失败"
    storage.write_run_files(run, settings.output_dir)

    latest = (await admin_client.get("/api/admin/overview")).json()["site"]["latestRun"]

    assert latest["sync"]["fromReportJson"] is True
    assert latest["sync"]["localdb"] == "failed"
    assert latest["errors"] == {"localdb": "业务库写入失败"}


async def test_overview_config_is_non_secret_only(settings, make_client):
    secrets = {
        "openai_api_key": "sk-secret-value",
        "brave_search_api_key": "brave-secret-value",
        "openai_web_search_api_key": "websearch-secret-value",
        "semantic_scholar_api_key": "scholar-secret-value",
    }
    client = await make_client(create_app(settings.model_copy(update=secrets)))
    assert (await _admin_login(client)).status_code == 200

    response = await client.get("/api/admin/overview")
    assert response.status_code == 200
    for value in secrets.values():
        assert value not in response.text
    assert ADMIN_TOKEN not in response.text

    config = response.json()["config"]
    assert set(config) == {
        "openaiModel",
        "agentReasoningEffort",
        "agentConcurrency",
        "agentMaxTokens",
        "triageCap",
        "maxArxivRatio",
        "webExploreSlots",
        "generalSearchProvider",
        "envPermissionPolicy",
        "personal",
        "configured",
    }
    assert all(isinstance(flag, bool) for flag in config["configured"].values())
    assert config["configured"]["openaiKey"] is True
    assert config["configured"]["braveKey"] is True
    assert config["configured"]["openaiWebSearchKey"] is True
    assert config["configured"]["semanticScholarKey"] is True
    assert config["configured"]["httpProxy"] is False
    assert config["personal"]["candidateLookbackHours"] == 48


# ---------------------------------------------------------------------------
# users / users/{id}
# ---------------------------------------------------------------------------


async def test_user_list_aggregates_activity_without_leaking_tokens(
    admin_client, settings, make_client
):
    seeded = await _seed_site(settings, make_client)

    response = await admin_client.get("/api/admin/users")
    assert response.status_code == 200
    users = {row["nickname"]: row for row in response.json()["users"]}
    assert list(users) == ["贺泽宇", "马振翔", "周元桢"]

    alice = users["贺泽宇"]
    assert alice["id"] == seeded["贺泽宇"]
    assert (alice["likeCount"], alice["dislikeCount"], alice["clickCount"]) == (1, 0, 1)
    assert alice["originalOpenCount30d"] == 2
    assert alice["expandCount30d"] == 2
    assert alice["favoriteCount"] == 1
    assert alice["commentCount"] == 1
    assert alice["feedbackCount"] == 2
    assert alice["lastActiveAt"] is not None
    assert alice["lastActiveAgeHours"] is not None
    assert alice["sourceCount"] == 1
    assert alice["sourceRequestCount"] == 1
    assert alice["pendingSourceRequestCount"] == 1
    assert alice["hasProfile"] is True
    assert alice["profileUpdatedAt"]
    assert alice["topicWeightCount"] >= 1
    assert alice["latestEdition"] == {
        "reportDate": seeded["today"],
        "itemCount": 3,
        "isComplete": True,
    }

    bob = users["马振翔"]
    assert (bob["likeCount"], bob["dislikeCount"], bob["clickCount"]) == (0, 1, 0)
    assert bob["originalOpenCount30d"] == 0
    assert bob["expandCount30d"] == 0
    assert bob["feedbackCount"] == 1
    assert bob["favoriteCount"] == 0
    assert bob["commentCount"] == 0
    assert bob["sourceCount"] == 0
    assert bob["pendingSourceRequestCount"] == 0
    assert bob["latestEdition"] is None

    # 从未互动的用户：lastActiveAt 归一为 null 而不是空串
    carol = users["周元桢"]
    assert carol["lastActiveAt"] is None
    assert carol["lastActiveAgeHours"] is None
    assert carol["hasProfile"] is False
    assert carol["feedbackCount"] == 0
    assert carol["originalOpenCount30d"] == 0
    assert carol["expandCount30d"] == 0

    # users.token / password_hash 是认证凭据，绝不能出现在面板响应里
    assert "token" not in response.text
    assert "passwordHash" not in response.text
    assert "password_hash" not in response.text
    assert seeded["alice_token"] not in response.text
    with sqlite3.connect(settings.local_web_db_path) as db:
        hashes = [
            row[0]
            for row in db.execute(
                "SELECT password_hash FROM users WHERE password_hash IS NOT NULL"
            )
        ]
    assert hashes
    assert all(encoded_hash not in response.text for encoded_hash in hashes)


async def test_user_detail_drills_down_into_one_user(
    admin_client, settings, make_client
):
    seeded = await _seed_site(settings, make_client)

    response = await admin_client.get(f"/api/admin/users/{seeded['贺泽宇']}")
    assert response.status_code == 200
    data = response.json()

    assert data["user"]["id"] == seeded["贺泽宇"]
    assert data["user"]["nickname"] == "贺泽宇"
    assert data["user"]["clickCount"] == 1
    assert data["user"]["originalOpenCount30d"] == 2
    assert data["user"]["expandCount30d"] == 2
    assert data["profileText"] == "关注 AI for Science 的进展。"
    assert data["profileFeedbackCursor"] == 2

    weights = {row["topicId"]: row for row in data["topicWeights"]}
    assert weights["ai4s"]["weight"] > 0
    assert weights["ai4s"]["n"] == 2
    assert weights["ai4s"]["updatedAt"]

    feedback = {row["itemId"]: row for row in data["recentFeedback"]}
    assert feedback["p1"]["signal"] == "like"
    assert feedback["p1"]["title"] == "Paper p1"
    assert feedback["p1"]["topicIds"] == ["ai4s"]
    assert feedback["p2"]["signal"] == "click"

    assert [row["name"] for row in data["sources"]] == ["订阅源 A"]
    assert data["sources"][0]["status"] == "active"
    assert data["interests"] == []
    assert [row["status"] for row in data["sourceRequests"]] == ["pending"]

    assert len(data["comments"]) == 1
    assert data["comments"][0]["itemId"] == "p1"
    assert data["comments"][0]["itemTitle"] == "标题 p1"
    assert data["comments"][0]["body"] == "值得一读"
    assert data["comments"][0]["isReply"] is False

    assert [row["id"] for row in data["favorites"]] == ["p1"]
    assert data["favorites"][0]["title"] == "标题 p1"

    assert len(data["editionHistory"]) == 1
    history = data["editionHistory"][0]
    assert history["reportDate"] == seeded["today"]
    assert history["isComplete"] is True
    assert history["itemCount"] == 3
    assert history["origins"] == {
        "core": 1,
        "profile": 0,
        "source": 1,
        "interest": 1,
        "explore": 0,
    }

    assert "token" not in response.text
    assert seeded["alice_token"] not in response.text


async def test_user_detail_404_for_unknown_id(admin_client, settings, make_client):
    seeded = await _seed_site(settings, make_client)

    response = await admin_client.get(f"/api/admin/users/{seeded['周元桢'] + 100}")

    assert response.status_code == 404
    assert response.json() == {"detail": "user not found"}


# ---------------------------------------------------------------------------
# 认证原语单测
# ---------------------------------------------------------------------------


def test_session_value_is_a_domain_separated_digest():
    value = admin.session_value(ADMIN_TOKEN)

    assert len(value) == 64
    assert all(character in "0123456789abcdef" for character in value)
    assert ADMIN_TOKEN not in value
    assert value != admin.session_value(ADMIN_TOKEN + "x")
    # 域分隔：不等于口令本身的裸 sha256
    assert value != hashlib.sha256(ADMIN_TOKEN.encode()).hexdigest()


def test_verify_token_and_session():
    assert admin.verify_token(ADMIN_TOKEN, ADMIN_TOKEN) is True
    assert admin.verify_token(ADMIN_TOKEN, ADMIN_TOKEN + " ") is False
    assert admin.verify_token(ADMIN_TOKEN, "") is False
    assert admin.verify_token(ADMIN_TOKEN, "中文口令") is False

    assert admin.verify_session(ADMIN_TOKEN, admin.session_value(ADMIN_TOKEN)) is True
    assert admin.verify_session(ADMIN_TOKEN, "0" * 64) is False
    assert admin.verify_session(ADMIN_TOKEN, ADMIN_TOKEN) is False
    assert admin.verify_session(ADMIN_TOKEN, "é") is False


def test_failure_tracker_backs_off_after_threshold_and_resets():
    tracker = admin.FailureTracker()

    assert tracker.retry_after("1.2.3.4") == 0.0
    for _ in range(admin.FAILURE_THRESHOLD - 1):
        assert tracker.record_failure("1.2.3.4") == 0.0
        assert tracker.retry_after("1.2.3.4") == 0.0

    assert tracker.record_failure("1.2.3.4") == pytest.approx(
        admin.FAILURE_BACKOFF_BASE_SECONDS
    )
    assert tracker.retry_after("1.2.3.4") > 0
    # 每多失败一次翻倍，并封顶
    assert tracker.record_failure("1.2.3.4") == pytest.approx(
        admin.FAILURE_BACKOFF_BASE_SECONDS * 2
    )
    for _ in range(20):
        delay = tracker.record_failure("1.2.3.4")
    assert delay == pytest.approx(admin.FAILURE_BACKOFF_CAP_SECONDS)

    # 计数按来源隔离，成功即清零
    assert tracker.retry_after("5.6.7.8") == 0.0
    tracker.record_success("1.2.3.4")
    assert tracker.retry_after("1.2.3.4") == 0.0
