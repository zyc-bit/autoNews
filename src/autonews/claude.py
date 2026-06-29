"""Claude Agent SDK orchestration."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any

import orjson
from claude_agent_sdk import (
    AgentDefinition,
    AssistantMessage,
    ClaudeAgentOptions,
    ResultMessage,
    TextBlock,
    query,
)

from autonews.mcp_tools import AUTONEWS_MCP_TOOL_NAMES, create_autonews_mcp_server
from autonews.models import CandidateItem, utc_now
from autonews.render import render_report
from autonews.settings import AppSettings, build_claude_env, isolated_claude_environment
from autonews.topics import TopicsConfig

QueryFunc = Callable[..., AsyncIterator[Any]]


OUTPUT_FORMAT: dict[str, Any] = {
    "type": "json_schema",
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "required": ["markdown", "selected_item_ids", "risk_flags", "items"],
        "properties": {
            "markdown": {"type": "string"},
            "selected_item_ids": {"type": "array", "items": {"type": "string"}},
            "risk_flags": {"type": "array", "items": {"type": "string"}},
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["id", "title_zh", "summary_zh", "category"],
                    "properties": {
                        "id": {"type": "string"},
                        "title_zh": {"type": "string"},
                        "summary_zh": {"type": "string"},
                        "category": {
                            "type": "string",
                            "enum": ["研究", "产品", "观点", "政策", "行业", "其他"],
                        },
                    },
                },
            },
        },
    },
}

SYSTEM_PROMPT = """You are autoNews, a careful frontier research brief agent writing for
Chinese-speaking researchers. Prioritize primary sources and academic evidence. Be concise,
mark uncertainty, and do not overclaim.

Write all prose in Simplified Chinese, but KEEP technical and academic terms in their original
English: model names, method names, datasets, metrics, and proper nouns (e.g. Transformer, RLHF,
diffusion, arXiv, Claude, GPT, DINOv2). Do not translate those.

Return only the requested structured output."""


def build_agents(model: str | None = None) -> dict[str, AgentDefinition]:
    return {
        "topic-collector": AgentDefinition(
            description="Collect candidate items for configured frontier topics.",
            prompt=(
                "Use autoNews MCP search tools to collect primary-source candidates. "
                "Prefer arXiv, OpenAlex, and Semantic Scholar over generic RSS."
            ),
            tools=[f"mcp__autonews__{name}" for name in AUTONEWS_MCP_TOOL_NAMES],
            model=model,
            maxTurns=3,
        ),
        "dedupe-scorer": AgentDefinition(
            description="Deduplicate and score candidate research items.",
            prompt=(
                "Compare candidates by DOI, arXiv id, URL, and title similarity. "
                "Score relevance, novelty, credibility, and impact."
            ),
            tools=["mcp__autonews__load_seen_items"],
            model=model,
            maxTurns=2,
        ),
        "evidence-verifier": AgentDefinition(
            description="Verify evidence URLs and flag weak or promotional claims.",
            prompt=(
                "Check whether evidence URLs support the claimed finding. "
                "Flag missing primary sources, stale material, or hype."
            ),
            tools=["mcp__autonews__fetch_url_metadata"],
            model=model,
            maxTurns=2,
        ),
        "synthesizer": AgentDefinition(
            description="Write the final Markdown frontier brief.",
            prompt=(
                "Synthesize selected items into a readable Markdown brief with "
                "evidence, scores, and risk notes."
            ),
            tools=[],
            model=model,
            maxTurns=2,
        ),
    }


def build_claude_options(settings: AppSettings, topics: TopicsConfig) -> ClaudeAgentOptions:
    server = create_autonews_mcp_server(settings, topics)
    allowed_tools = ["Agent", *[f"mcp__autonews__{name}" for name in AUTONEWS_MCP_TOOL_NAMES]]
    return ClaudeAgentOptions(
        cwd=settings.project_root,
        system_prompt=SYSTEM_PROMPT,
        model=settings.anthropic_model,
        tools=["Agent"],
        allowed_tools=allowed_tools,
        permission_mode="dontAsk",
        mcp_servers={"autonews": server},
        strict_mcp_config=True,
        setting_sources=[],
        env=build_claude_env(settings),
        agents=build_agents(settings.anthropic_model),
        max_turns=8,
        output_format=OUTPUT_FORMAT,
    )


class ClaudeNewsOrchestrator:
    def __init__(
        self,
        settings: AppSettings,
        topics: TopicsConfig,
        *,
        query_func: QueryFunc = query,
    ) -> None:
        self.settings = settings
        self.topics = topics
        self.query_func = query_func

    async def synthesize(
        self,
        *,
        items: list[CandidateItem],
        since: str,
        limit: int,
    ) -> dict[str, Any]:
        options = build_claude_options(self.settings, self.topics)
        topic_names = {topic.id: topic.name for topic in self.topics.topics}
        fallback_markdown = render_report(
            generated_at=utc_now(),
            since=since,
            items=items,
            topic_names=topic_names,
            used_claude=False,
            dry_run=False,
            metadata={"fallback": True},
        )
        prompt = self._prompt(items=items, since=since, limit=limit, topic_names=topic_names)
        text_parts: list[str] = []
        structured: dict[str, Any] | None = None

        with isolated_claude_environment(self.settings):
            async for message in self.query_func(prompt=prompt, options=options):
                if isinstance(message, AssistantMessage):
                    for block in message.content:
                        if isinstance(block, TextBlock):
                            text_parts.append(block.text)
                elif isinstance(message, ResultMessage) and message.structured_output:
                    structured = message.structured_output
                elif hasattr(message, "structured_output") and getattr(message, "structured_output"):
                    structured = getattr(message, "structured_output")

        if structured is None and text_parts:
            structured = _try_parse_json("\n".join(text_parts))
        if structured is None:
            structured = {
                "markdown": fallback_markdown,
                "selected_item_ids": [item.id for item in items],
                "risk_flags": ["Claude returned no structured output; used deterministic report."],
            }
        return structured

    def _prompt(
        self,
        *,
        items: list[CandidateItem],
        since: str,
        limit: int,
        topic_names: dict[str, str],
    ) -> str:
        payload = {
            "since": since,
            "limit": limit,
            "topics": topic_names,
            "items": [item.model_dump(mode="json") for item in items],
        }
        return (
            "Create a frontier news digest from these pre-scored candidates. "
            "You may call the autoNews MCP tools for verification if needed.\n\n"
            "Output requirements:\n"
            "- `markdown`: a compact, evidence-led brief written in Simplified Chinese; "
            "keep academic/technical terms and proper nouns in English.\n"
            "- `items`: for EACH id kept in `selected_item_ids`, return an object with `id`, "
            "`title_zh` (a concise Chinese headline), `summary_zh` (2-3 Chinese sentences), and "
            "`category` (exactly one of 研究/产品/观点/政策/行业/其他). Keep technical terms in English.\n"
            "- `risk_flags`: be explicit about uncertainty or weak evidence.\n\n"
            + orjson.dumps(payload, option=orjson.OPT_INDENT_2).decode("utf-8")
        )


def _try_parse_json(text: str) -> dict[str, Any] | None:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = stripped.strip("`").strip()
        if stripped.startswith("json"):
            stripped = stripped[4:].strip()
    try:
        value = orjson.loads(stripped)
    except orjson.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None
