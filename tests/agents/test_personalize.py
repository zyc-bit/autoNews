from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import openai
import pytest

from autonews.db import localdb
from autonews.agents import personalize
from autonews.core.models import CandidateItem, NewsRun, ScoreBreakdown, SourceRecord
from autonews.pipeline.scoring import score_record
from autonews.core.settings import load_project_settings
from autonews.pipeline.topics import TopicConfig


def _item(item_id: str, topics: list[str], *, source: str = "arxiv") -> CandidateItem:
    return CandidateItem(
        id=item_id,
        title=f"Paper {item_id}",
        url=f"https://example.org/{item_id}",
        source=source,
        source_type="arxiv",
        published_at=datetime(2026, 7, 20, 8, 0, tzinfo=UTC),
        topic_ids=topics,
        score=ScoreBreakdown(
            relevance=0.8, novelty=1.0, credibility=0.9, impact=0.7, total=0.85
        ),
    )


async def _seed_items(db, items: list[CandidateItem]) -> None:
    run = NewsRun(
        id="run-1",
        generated_at=datetime(2026, 7, 20, 8, 0, tzinfo=UTC),
        since="24h",
        limit=len(items),
        items=items,
        markdown="# 每日前沿速递",
    )
    await localdb.save_run_localdb(db, "2026-07-20", run)


async def _topic_weight(db, user_id: int, topic_id: str) -> dict:
    weights = await localdb.list_user_topic_weights(db, user_id)
    return next(row for row in weights if row["topic_id"] == topic_id)


async def test_generate_profile_text_uses_responses_api(project_root, monkeypatch):
    (project_root / ".env").write_text(
        "OPENAI_API_KEY=test-key\n"
        "OPENAI_BASE_URL=https://gateway.example/v1\n"
        "OPENAI_MODEL=test-responses-model\n",
        encoding="utf-8",
    )
    settings = load_project_settings(project_root)
    calls: list[tuple[str, dict]] = []

    class FakeResponses:
        async def create(self, **kwargs):
            calls.append(("create", kwargs))
            return SimpleNamespace(output_text="  关注 AI for Science。  ")

    class FakeOpenAI:
        def __init__(self, **kwargs):
            calls.append(("init", kwargs))
            self.responses = FakeResponses()

        async def close(self):
            calls.append(("close", {}))

    monkeypatch.setattr(openai, "AsyncOpenAI", FakeOpenAI)

    text = await personalize._generate_profile_text(
        settings,
        [
            {
                "signal": "like",
                "topic_ids": ["ai4s"],
                "title": "Protein design",
                "item_id": "paper-1",
            }
        ],
    )

    assert text == "关注 AI for Science。"
    assert calls[1][0] == "create"
    assert calls[1][1]["model"] == "test-responses-model"
    assert "Protein design" in calls[1][1]["input"]
    assert calls[1][1]["max_output_tokens"] == personalize.PROFILE_LLM_MAX_TOKENS
    assert "messages" not in calls[1][1]
    assert "max_tokens" not in calls[1][1]


async def test_ema_update_and_rollback(tmp_path):
    db = tmp_path / "web.sqlite3"
    await _seed_items(db, [_item("p1", ["ai4s"])])
    user = await localdb.create_user(db, "u1", token="t1")

    await personalize.apply_feedback(db, user["id"], "p1", "like", on=True)
    row = await _topic_weight(db, user["id"], "ai4s")
    assert row["weight"] == pytest.approx(0.2)  # 0.8*0 + 0.2*1.0
    assert row["n"] == 1

    await personalize.apply_feedback(db, user["id"], "p1", "like", on=True)
    row = await _topic_weight(db, user["id"], "ai4s")
    assert row["weight"] == pytest.approx(0.36)  # 0.8*0.2 + 0.2*1.0
    assert row["n"] == 2

    # 取消反馈：反向信号走同一 EMA，n 递减
    await personalize.apply_feedback(db, user["id"], "p1", "like", on=False)
    row = await _topic_weight(db, user["id"], "ai4s")
    assert row["weight"] == pytest.approx(0.088)  # 0.8*0.36 + 0.2*(-1.0)
    assert row["n"] == 1


async def test_signal_grading(tmp_path):
    db = tmp_path / "web.sqlite3"
    await _seed_items(db, [_item("p1", ["ai4s"])])
    user = await localdb.create_user(db, "u1", token="t1")

    await personalize.apply_feedback(db, user["id"], "p1", "click", on=True)
    row = await _topic_weight(db, user["id"], "ai4s")
    assert row["weight"] == pytest.approx(0.06)  # 弱信号：0.2*0.3

    await personalize.apply_feedback(db, user["id"], "p1", "dislike", on=True)
    row = await _topic_weight(db, user["id"], "ai4s")
    assert row["weight"] == pytest.approx(-0.152)  # 0.8*0.06 + 0.2*(-1.0)


async def test_rollback_floor_at_zero_evidence(tmp_path):
    db = tmp_path / "web.sqlite3"
    await _seed_items(db, [_item("p1", ["ai4s"])])
    user = await localdb.create_user(db, "u1", token="t1")

    await personalize.apply_feedback(db, user["id"], "p1", "like", on=True)
    await personalize.apply_feedback(db, user["id"], "p1", "like", on=False)
    await personalize.apply_feedback(db, user["id"], "p1", "like", on=False)
    row = await _topic_weight(db, user["id"], "ai4s")
    assert row["n"] == 0  # n 下限为 0，不回退成负数


async def test_recompute_feedback_profile_uses_surviving_rows(tmp_path):
    db = tmp_path / "web.sqlite3"
    item = _item("p1", ["ai4s"])
    await _seed_items(db, [item])
    user = await localdb.create_user(db, "recompute", token="recompute-token")

    await localdb.add_feedback(db, user["id"], "p1", "like")
    await personalize.apply_feedback(
        db, user["id"], "p1", "like", recompute=True
    )
    assert (await _topic_weight(db, user["id"], "ai4s"))["weight"] == pytest.approx(0.2)

    await localdb.set_user_feedback(db, user["id"], "p1", "dislike", on=True)
    await personalize.apply_feedback(
        db, user["id"], "p1", "dislike", recompute=True
    )
    row = await _topic_weight(db, user["id"], "ai4s")
    assert row["weight"] == pytest.approx(-0.2)
    assert row["n"] == 1


def test_personal_score_shrinkage():
    weights = {"ai4s": 1.0}
    # n_user=0 时即全局分
    assert personalize.personal_score(0.8, ["ai4s"], weights, 0) == pytest.approx(0.8)
    # n_user=10 时全局与个人各占一半
    assert personalize.personal_score(0.8, ["ai4s"], weights, 10) == pytest.approx(0.84)
    # 无权重主题按 0 计
    assert personalize.personal_score(0.8, ["ai4s"], {}, 10) == pytest.approx(0.64)
    # 无主题时 profile 按 0 计
    assert personalize.personal_score(0.8, [], weights, 10) == pytest.approx(0.64)


def test_wilson_lower_bound():
    assert personalize.wilson_lower_bound(0, 0) == 0.0
    # 2 赞 0 踩的下界远低于 10 赞 0 踩
    assert personalize.wilson_lower_bound(2, 0) < personalize.wilson_lower_bound(10, 0)
    assert personalize.wilson_lower_bound(10, 0) > 0.5
    assert personalize.wilson_lower_bound(0, 10) < 0.5


async def test_health_digest_empty_db(tmp_path):
    db = tmp_path / "web.sqlite3"
    await localdb.init_web_db(db)
    assert await personalize.build_source_health_digest(db) == []


async def test_health_digest_aggregates_and_hints(tmp_path):
    db = tmp_path / "web.sqlite3"
    users = [await localdb.create_user(db, f"u{i}", token=f"t{i}") for i in range(3)]
    # good: 20 赞 0 踩 → wilson ≈ 0.8389 > 0.75 → 好评提示
    # ok:   10 赞 0 踩 → wilson ≈ 0.7225 ∈ [0.4, 0.75] → 无提示
    # bad:   0 赞 10 踩 → wilson = 0.0 < 0.4 → 差评提示
    items = (
        [_item(f"g{i}", ["ai4s"], source="good") for i in range(20)]
        + [_item(f"o{i}", ["ai4s"], source="ok") for i in range(10)]
        + [_item(f"b{i}", ["ai4s"], source="bad") for i in range(10)]
    )
    await _seed_items(db, items)
    for i in range(20):
        assert await localdb.add_feedback(db, users[i % 3]["id"], f"g{i}", "like")
    for i in range(10):
        assert await localdb.add_feedback(db, users[i % 3]["id"], f"o{i}", "like")
        assert await localdb.add_feedback(db, users[i % 3]["id"], f"b{i}", "dislike")

    digest = await personalize.build_source_health_digest(db)
    by_source = {entry["source"]: entry for entry in digest}

    assert by_source["good"] == {
        "source": "good",
        "likes": 20,
        "dislikes": 0,
        "users": 3,
        "wilson_lower": round(personalize.wilson_lower_bound(20, 0), 4),
        "hint": "口碑良好，可考虑上调 sources.yaml 的 weight",
    }
    assert by_source["bad"] == {
        "source": "bad",
        "likes": 0,
        "dislikes": 10,
        "users": 3,
        "wilson_lower": round(personalize.wilson_lower_bound(0, 10), 4),
        "hint": "差评集中，建议检查该信源或下调 sources.yaml 的 weight",
    }
    # 门槛内但 wilson 落在 [0.4, 0.75]：无提示
    assert by_source["ok"]["wilson_lower"] == round(
        personalize.wilson_lower_bound(10, 0), 4
    )
    assert "hint" not in by_source["ok"]
    # wilson_lower 升序：bad(0.0) < ok(≈0.7225) < good(≈0.8389)
    assert [entry["source"] for entry in digest] == ["bad", "ok", "good"]


async def test_health_digest_below_threshold_has_no_hint(tmp_path):
    db = tmp_path / "web.sqlite3"
    users = [await localdb.create_user(db, f"u{i}", token=f"t{i}") for i in range(2)]
    items = [_item(f"p{i}", ["ai4s"], source="quiet") for i in range(4)]
    await _seed_items(db, items)
    # 只有 2 个用户、4 条反馈：证据不足，wilson 再低也不给提示
    for i in range(4):
        assert await localdb.add_feedback(db, users[i % 2]["id"], f"p{i}", "dislike")

    digest = await personalize.build_source_health_digest(db)
    assert len(digest) == 1
    entry = digest[0]
    assert entry["source"] == "quiet"
    assert entry["users"] == 2
    assert entry["wilson_lower"] == 0.0
    assert "hint" not in entry


async def test_health_digest_sorts_wilson_then_total(monkeypatch, tmp_path):
    rows = [
        {"source": "good", "likes": 20, "dislikes": 0, "users": 3},
        {"source": "few-bad", "likes": 0, "dislikes": 4, "users": 2},
        {"source": "bad", "likes": 0, "dislikes": 10, "users": 3},
        {"source": None, "likes": 5, "dislikes": 0, "users": 3},
    ]

    async def fake_aggregate(_db):
        return rows

    monkeypatch.setattr(localdb, "aggregate_source_feedback", fake_aggregate)
    digest = await personalize.build_source_health_digest(tmp_path / "web.sqlite3")
    # bad 与 few-bad 的 wilson 同为 0.0，反馈总数多者在前；空 source 跳过
    assert [entry["source"] for entry in digest] == ["bad", "few-bad", "good"]


def test_score_record_applies_source_adjustment():
    topic = TopicConfig(
        id="ai4s",
        name="AI4S",
        keywords=["alpha fold"],
        source_weights={"arxiv": 0.9},
        min_score=0.0,
    )
    record = SourceRecord(
        id="r1",
        title="Alpha fold variant improves docking",
        url="https://example.org/a",
        source="arxiv",
        source_type="arxiv",
        published_at=datetime(2026, 7, 20, tzinfo=UTC),
    )

    baseline = score_record(record, [topic], set())
    boosted = score_record(
        record, [topic], set(), source_adjustments={"source:arxiv": 0.1}
    )
    penalized = score_record(
        record, [topic], set(), source_adjustments={"source:arxiv": -0.3}
    )

    assert baseline is not None and boosted is not None and penalized is not None
    assert boosted.score.credibility > baseline.score.credibility
    assert boosted.score.total > baseline.score.total
    assert penalized.score.credibility < baseline.score.credibility
    assert penalized.score.credibility >= 0.0
