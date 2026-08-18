from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import agents
import orjson
import pytest

from autonews.agents import openai_agents
from autonews.core.models import CandidateItem, ScoreBreakdown
from autonews.agents.openai_agents import OpenAINewsOrchestrator
from autonews.core.settings import load_project_settings
from autonews.pipeline.topics import load_topics


class FakeAgent:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.name = kwargs.get("name", "")


def fake_function_tool(func):
    return func


def _out(payload: dict) -> SimpleNamespace:
    return SimpleNamespace(final_output=orjson.dumps(payload).decode())


def _mk(i: int, *, score: float = 0.6) -> CandidateItem:
    return CandidateItem(
        id=f"id{i}",
        title=f"Paper {i} on protein design",
        summary="A scientific discovery system for protein design." * 2,
        url=f"https://arxiv.org/abs/2606.{i}",
        source="arXiv",
        source_type="arxiv",
        published_at=datetime.now(UTC),
        arxiv_id=f"2606.{i}",
        topic_ids=["ai4s"],
        score=ScoreBreakdown(total=score),
    )


def test_build_agent_sets_max_reasoning_and_expanded_request_limits(monkeypatch):
    monkeypatch.setattr(
        openai_agents,
        "_load_agents_sdk",
        lambda: (FakeAgent, SimpleNamespace(run=None), fake_function_tool),
    )

    agent = openai_agents._build_agent(
        "kimi-test",
        "test",
        "kimi-k3",
        max_tokens=16_000,
        request_timeout=630,
    )

    model_settings = agent.kwargs["model_settings"]
    assert model_settings.reasoning.effort == "max"
    assert model_settings.max_tokens == 16_000
    assert model_settings.extra_args == {"timeout": 630}


def test_orchestrator_defaults_kimi_k3_to_max_reasoning(project_root):
    (project_root / ".env").write_text(
        "OPENAI_API_KEY=project-key\nOPENAI_MODEL=kimi-k3\n",
        encoding="utf-8",
    )
    settings = load_project_settings(project_root)
    topics = load_topics(settings.topics_path)

    orchestrator = OpenAINewsOrchestrator(settings, topics, run_func=None)

    assert orchestrator.reasoning_effort == "max"


@pytest.mark.asyncio
async def test_structured_runner_applies_timeout_multiplier(project_root, monkeypatch):
    (project_root / ".env").write_text(
        "OPENAI_API_KEY=project-key\nAUTO_NEWS_AGENT_TIMEOUT_MULTIPLIER=3\n",
        encoding="utf-8",
    )
    settings = load_project_settings(project_root)
    topics = load_topics(settings.topics_path)
    seen: dict[str, object] = {}

    async def fake_run(_agent, _prompt):
        return {"ok": True}

    async def fake_wait_for(awaitable, *, timeout):
        seen["timeout"] = timeout
        return await awaitable

    def fake_build_agent(*_args, **kwargs):
        seen["build_kwargs"] = kwargs
        return object()

    monkeypatch.setattr(openai_agents, "_build_agent", fake_build_agent)
    monkeypatch.setattr(openai_agents.asyncio, "wait_for", fake_wait_for)

    result = await OpenAINewsOrchestrator(
        settings,
        topics,
        run_func=fake_run,
    )._run_structured(
        name="timeout-test",
        instructions="test",
        prompt="test",
        timeout=10,
    )

    assert result == {"ok": True}
    assert seen["timeout"] == 30
    assert seen["build_kwargs"] == {
        "output_type": None,
        "max_tokens": 16_000,
        "reasoning_effort": None,
        "request_timeout": 60,
    }


@pytest.mark.asyncio
async def test_run_pipeline_applies_structured_output_and_validates_ids(
    project_root, monkeypatch
):
    monkeypatch.setattr(
        openai_agents,
        "_load_agents_sdk",
        lambda: (FakeAgent, SimpleNamespace(run=None), fake_function_tool),
    )

    async def fake_enrich(items, **kwargs):
        return {item.id: (f"FULLTEXT {item.title} " * 20) for item in items}

    monkeypatch.setattr(openai_agents, "enrich_items", fake_enrich)

    (project_root / ".env").write_text(
        "OPENAI_API_KEY=project-key\n"
        "OPENAI_BASE_URL=https://gateway.example/v1\n"
        "OPENAI_MODEL=gpt-5.5\n",
        encoding="utf-8",
    )
    settings = load_project_settings(project_root)
    topics = load_topics(settings.topics_path)
    items = [_mk(i, score=0.7 - 0.01 * i) for i in range(3)]

    seen: dict[str, object] = {}
    calls: dict[str, int] = {}

    async def fake_run(agent, prompt):
        name = agent.name
        stage = name.split("-")[0]
        calls[stage] = calls.get(stage, 0) + 1
        seen["model_attr"] = agent.kwargs["model"]
        seen[f"{stage}_output_type"] = agent.kwargs["output_type"]
        if stage == "triage":
            seen["triage_prompt"] = prompt
            ids = [item.id for item in items]
            return _out(
                {"items": [{"id": x, "keep": True, "importance": 0.9 - 0.1 * n, "category": "研究"} for n, x in enumerate(ids)]}
            )
        if stage == "cluster":
            # fold id2 into id0
            return _out({"clusters": [{"primary_id": "id0", "duplicate_ids": ["id2"], "theme": "同一工作"}]})
        if stage == "analyst":
            iid = orjson.loads(prompt[prompt.index("{") :])["id"]
            return _out(
                {"id": iid, "title_zh": f"中文{iid}", "summary_zh": "中文摘要。", "category": "研究",
                 "key_points": ["要点A"], "novelty": "新意", "confidence": "高", "caveats": ["注意"]}
            )
        if stage == "writer":
            return _out({"body_zh": "## 正文\n内容。"})
        if stage == "reviewer":
            return _out({"verdict": "通过", "issues": [], "corrected_body_zh": ""})
        if stage == "editor":
            seen["editor_prompt"] = prompt
            return _out({"brief_zh": "今日导读。", "themes": ["主题"], "selected_item_ids": ["ghost", "id1", "id1", "id0"], "risk_flags": ["证据有限"]})
        return _out({})

    result = await OpenAINewsOrchestrator(settings, topics, run_func=fake_run).run_pipeline(
        items=items, since="24h", limit=3
    )

    assert seen["model_attr"] == "gpt-5.5"
    assert seen["triage_output_type"] is openai_agents.TriageOutput
    assert seen["reviewer_output_type"] is openai_agents.ReviewOutput
    assert "Earth System Models (ESM)" in str(seen["triage_prompt"])
    assert "AI-HPC Convergence" in str(seen["triage_prompt"])
    assert "configured topics" in str(seen["triage_prompt"])
    assert "configured focus areas" in str(seen["editor_prompt"])

    # 六阶段都被调用
    assert calls["triage"] == 1
    assert calls["cluster"] == 1
    assert calls["editor"] == 1
    assert calls["writer"] == 2
    assert calls["reviewer"] == 2

    # id2 被聚合进 id0 -> 只剩 2 条，且 id0 拿到 id2 的证据链接
    assert len(result.items) == 2
    assert result.stage_stats["clusters_merged"] == 1
    id0 = next(it for it in result.items if it.id == "id0")
    assert "https://arxiv.org/abs/2606.2" in id0.evidence_urls
    assert id0.title_zh == "中文id0"
    assert id0.key_points == ["要点A"]
    assert id0.analysis_confidence == "高"

    # editor 的排序被采用，未知/重复 id 被过滤
    assert [it.id for it in result.items] == ["id1", "id0"]
    assert result.selected_item_ids == ["id1", "id0"]
    assert result.brief_zh == "今日导读。"
    assert result.stage_stats["deep_dive_target"] == 2
    assert result.stage_stats["deep_dives"] == 2
    assert result.stage_stats["arxiv_items_selected"] == 2
    assert result.stage_stats["arxiv_items_backfilled"] == 1
    assert all(it.body_zh for it in result.items)


def test_openai_output_parser_accepts_embedded_json():
    result = openai_agents._coerce_structured_output(
        SimpleNamespace(final_output='Here is the result:\n{"risk_flags":[],"items":[]}')
    )

    assert result == {"risk_flags": [], "items": []}


def test_openai_output_parser_reads_new_items_when_final_output_is_empty():
    result = openai_agents._coerce_structured_output(
        SimpleNamespace(
            final_output=None,
            new_items=[
                SimpleNamespace(
                    raw_item={
                        "content": [
                            {
                                "type": "output_text",
                                "text": '{"body_zh":"测试正文"}',
                            }
                        ]
                    }
                )
            ],
        )
    )

    assert result == {"body_zh": "测试正文"}


@pytest.mark.asyncio
async def test_reviewer_revision_without_corrected_body_fails_closed(project_root, monkeypatch):
    monkeypatch.setattr(
        openai_agents,
        "_load_agents_sdk",
        lambda: (FakeAgent, SimpleNamespace(run=None), fake_function_tool),
    )
    (project_root / ".env").write_text(
        "OPENAI_API_KEY=project-key\nOPENAI_BASE_URL=https://gateway.example/v1\n",
        encoding="utf-8",
    )
    settings = load_project_settings(project_root)
    topics = load_topics(settings.topics_path)

    async def fake_run(_agent, _prompt):
        return _out(
            {
                "verdict": "修订",
                "issues": ["结论缺少来源支持"],
                "corrected_body_zh": "",
            }
        )

    outcome = await OpenAINewsOrchestrator(
        settings,
        topics,
        run_func=fake_run,
    )._review_one(_mk(1), None, "UNSUPPORTED DRAFT", "source material " * 40)

    assert outcome.status == "failed"
    assert outcome.body_zh is None
    assert outcome.issues == ["结论缺少来源支持"]


@pytest.mark.asyncio
async def test_cluster_rejects_overlapping_groups(project_root, monkeypatch):
    monkeypatch.setattr(
        openai_agents,
        "_load_agents_sdk",
        lambda: (FakeAgent, SimpleNamespace(run=None), fake_function_tool),
    )
    (project_root / ".env").write_text(
        "OPENAI_API_KEY=project-key\nOPENAI_BASE_URL=https://gateway.example/v1\n",
        encoding="utf-8",
    )
    settings = load_project_settings(project_root)
    topics = load_topics(settings.topics_path)

    async def fake_run(_agent, _prompt):
        return _out(
            {
                "clusters": [
                    {"primary_id": "id0", "duplicate_ids": ["id1"], "theme": "A"},
                    {"primary_id": "id1", "duplicate_ids": ["id2"], "theme": "B"},
                ]
            }
        )

    groups = await OpenAINewsOrchestrator(
        settings,
        topics,
        run_func=fake_run,
    )._cluster([_mk(0), _mk(1), _mk(2)])

    assert [(group.primary_id, group.duplicate_ids) for group in groups] == [("id0", ["id1"])]


@pytest.mark.asyncio
async def test_run_agent_injects_project_credentials_without_global_env(project_root, monkeypatch):
    (project_root / ".env").write_text(
        "OPENAI_API_KEY=project-key\nOPENAI_BASE_URL=https://gateway.example/v1\n",
        encoding="utf-8",
    )
    settings = load_project_settings(project_root)
    topics = load_topics(settings.topics_path)
    captured: dict[str, object] = {}

    class FakeProvider:
        def __init__(self, **kwargs):
            captured["provider"] = kwargs

    class FakeRunConfig:
        def __init__(self, **kwargs):
            captured["run_config"] = kwargs

    class FakeRunner:
        @staticmethod
        async def run(_agent, _prompt, *, run_config):
            captured["used_config"] = run_config
            return _out({"ok": True})

    monkeypatch.setattr(
        openai_agents,
        "_load_agents_sdk",
        lambda: (FakeAgent, FakeRunner, fake_function_tool),
    )
    monkeypatch.setattr(agents, "OpenAIProvider", FakeProvider)
    monkeypatch.setattr(agents, "RunConfig", FakeRunConfig)
    monkeypatch.setenv("OPENAI_API_KEY", "inherited-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://inherited.example/v1")

    result = await OpenAINewsOrchestrator(settings, topics)._run_agent(FakeAgent(), "prompt")

    assert result.final_output
    assert captured["provider"] == {
        "api_key": "project-key",
        "base_url": "https://gateway.example/v1",
        "use_responses": True,
    }
