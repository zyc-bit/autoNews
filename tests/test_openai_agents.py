from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

from autonews import openai_agents
from autonews.models import SourceRecord
from autonews.openai_agents import BriefOutput, OpenAINewsOrchestrator
from autonews.scoring import score_and_dedupe
from autonews.settings import load_project_settings
from autonews.topics import load_topics


class FakeAgent:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.name = kwargs.get("name", "")

    def as_tool(self, *, tool_name: str, tool_description: str):
        return {
            "tool_name": tool_name,
            "tool_description": tool_description,
            "agent": self,
        }


def fake_function_tool(func):
    return func


@pytest.mark.asyncio
async def test_openai_orchestrator_uses_project_openai_env_and_structured_output(
    project_root,
    monkeypatch,
):
    monkeypatch.setattr(
        openai_agents,
        "_load_agents_sdk",
        lambda: (FakeAgent, SimpleNamespace(run=None), fake_function_tool),
    )
    (project_root / ".env").write_text(
        "OPENAI_API_KEY=project-key\n"
        "OPENAI_BASE_URL=https://gateway.example/v1\n"
        "OPENAI_MODEL=gpt-5.5\n",
        encoding="utf-8",
    )
    settings = load_project_settings(project_root)
    topics = load_topics(settings.topics_path)
    items = score_and_dedupe(
        [
            SourceRecord(
                id="1",
                title="AI for science improves protein design",
                summary="A scientific discovery system for protein design.",
                url="https://arxiv.org/abs/2606.1",
                source="arXiv",
                source_type="arxiv",
                arxiv_id="2606.1",
            )
        ],
        topics.topics,
        set(),
        limit=5,
    )
    seen = {}

    async def fake_run(agent, prompt):
        seen["agent"] = agent
        seen["prompt"] = prompt
        seen["openai_api_key"] = os.environ["OPENAI_API_KEY"]
        seen["openai_base_url"] = os.environ["OPENAI_BASE_URL"]
        seen["openai_model"] = os.environ["OPENAI_MODEL"]
        return SimpleNamespace(
            final_output=BriefOutput(
                markdown="# Mock OpenAI Brief\n",
                selected_item_ids=[items[0].id],
                risk_flags=[],
                items=[],
            )
        )

    result = await OpenAINewsOrchestrator(
        settings,
        topics,
        run_func=fake_run,
    ).synthesize(items=items, since="24h", limit=5)

    assert result["markdown"] == "# Mock OpenAI Brief\n"
    assert seen["agent"].kwargs["model"] == "gpt-5.5"
    assert seen["openai_api_key"] == "project-key"
    assert seen["openai_base_url"] == "https://gateway.example/v1"
    assert seen["openai_model"] == "gpt-5.5"
    assert "pre-scored candidates" in seen["prompt"]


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
