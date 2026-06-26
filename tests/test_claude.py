from __future__ import annotations

from types import SimpleNamespace

import pytest

from autonews.claude import ClaudeNewsOrchestrator, build_claude_options
from autonews.models import SourceRecord
from autonews.scoring import score_and_dedupe
from autonews.settings import load_project_settings
from autonews.topics import load_topics


@pytest.mark.asyncio
async def test_claude_orchestrator_accepts_mock_structured_output(project_root):
    (project_root / ".env").write_text(
        "ANTHROPIC_API_KEY=project-key\nANTHROPIC_MODEL=sonnet\n",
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

    async def fake_query(**kwargs):
        seen["options"] = kwargs["options"]
        yield SimpleNamespace(
            structured_output={
                "markdown": "# Mock Brief\n",
                "selected_item_ids": [items[0].id],
                "risk_flags": [],
            }
        )

    result = await ClaudeNewsOrchestrator(
        settings,
        topics,
        query_func=fake_query,
    ).synthesize(items=items, since="24h", limit=5)

    assert result["markdown"] == "# Mock Brief\n"
    assert seen["options"].env["ANTHROPIC_API_KEY"] == "project-key"
    assert seen["options"].setting_sources == []
    assert seen["options"].strict_mcp_config is True


def test_claude_options_are_isolated(project_root):
    (project_root / ".env").write_text(
        "ANTHROPIC_API_KEY=project-key\nANTHROPIC_MODEL=sonnet\n",
        encoding="utf-8",
    )
    settings = load_project_settings(project_root)
    topics = load_topics(settings.topics_path)

    options = build_claude_options(settings, topics)

    assert options.env["ANTHROPIC_API_KEY"] == "project-key"
    assert options.env["CLAUDE_CONFIG_DIR"].endswith(".runtime/claude-config")
    assert options.setting_sources == []
    assert options.strict_mcp_config is True
    assert "topic-collector" in options.agents
