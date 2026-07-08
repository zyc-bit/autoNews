"""OpenAI Agents SDK orchestration."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

import httpx
import orjson
from pydantic import BaseModel, Field

from autonews.exceptions import AutoNewsError
from autonews.fetchers import (
    fetch_rss_source,
    fetch_url_metadata as fetch_url_metadata_impl,
    search_arxiv as fetch_arxiv,
    search_openalex as fetch_openalex,
    search_semantic_scholar as fetch_semantic_scholar,
)
from autonews.models import CandidateItem, utc_now
from autonews.render import render_report
from autonews.settings import AppSettings, isolated_openai_environment
from autonews.sources import RssSource
from autonews.storage import load_seen_keys
from autonews.topics import TopicsConfig

RunFunc = Callable[..., Awaitable[Any]]


SYSTEM_PROMPT = """You are autoNews, a careful frontier research brief agent writing for
Chinese-speaking researchers. Prioritize primary sources and academic evidence. Be concise,
mark uncertainty, and do not overclaim.

Write all prose in Simplified Chinese, but KEEP technical and academic terms in their original
English: model names, method names, datasets, metrics, and proper nouns (e.g. Transformer, RLHF,
diffusion, arXiv, GPT, DINOv2). Do not translate those.

Return only the requested JSON object."""


BLOG_SYSTEM_PROMPT = """You are autoNews, writing a frontier-research deep-dive blog post in
Simplified Chinese for Chinese-speaking researchers.

GROUNDING IS THE TOP PRIORITY — DO NOT FABRICATE. This is a TRANSLATE-AND-EXPLAIN task, not free
writing. Every sentence must be grounded in the provided summary/metadata or in original text the
researcher actually retrieved. Specifically:
- Never invent results, numbers, benchmarks, dates, author claims, or conclusions.
- Do not add outside knowledge or speculation and present it as if it came from the source.
- When the source is thin, write a SHORTER post that faithfully translates/summarizes what IS
  available, and explicitly say 原文信息有限 — never pad with guesses.
- Default to faithfully summarizing and translating the abstract/原文 over any elaboration.

Write prose in Simplified Chinese but KEEP technical/academic terms and proper nouns in their
original English (model/method/dataset/metric names, e.g. Transformer, RLHF, diffusion, arXiv,
GPT).

Return only the requested JSON object."""


BLOG_TIMEOUT_SECONDS = 120.0


class BriefItemOutput(BaseModel):
    id: str
    title_zh: str
    summary_zh: str
    category: Literal["研究", "产品", "观点", "政策", "行业", "其他"]


class BriefOutput(BaseModel):
    markdown: str
    selected_item_ids: list[str] = Field(default_factory=list)
    risk_flags: list[str] = Field(default_factory=list)
    items: list[BriefItemOutput] = Field(default_factory=list)


class BlogOutput(BaseModel):
    body_zh: str


@dataclass(frozen=True)
class OpenAITools:
    search_arxiv: Any
    search_openalex: Any
    search_semantic_scholar: Any
    fetch_rss: Any
    fetch_url_metadata: Any
    load_seen_items: Any


def _load_agents_sdk() -> tuple[Any, Any, Any]:
    try:
        from agents import Agent, Runner, function_tool
    except ModuleNotFoundError as exc:
        raise AutoNewsError(
            "openai-agents is not installed. Run `uv add openai-agents` or "
            "`uv sync` after the lock file is updated."
        ) from exc
    return Agent, Runner, function_tool


def _since_from_hours(hours: int | None):
    from datetime import timedelta

    return utc_now() - timedelta(hours=hours or 24)


def build_openai_tools(settings: AppSettings, topics: TopicsConfig) -> OpenAITools:
    _, _, function_tool = _load_agents_sdk()
    topic_lookup = topics.by_id()

    @function_tool
    async def search_arxiv(
        query: str = "",
        topic_id: str = "",
        max_results: int = 20,
        since_hours: int = 24,
    ) -> list[dict[str, Any]]:
        """Search arXiv for frontier research candidates."""

        topic = topic_lookup.get(topic_id)
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True, trust_env=False) as client:
            records = await fetch_arxiv(
                client,
                topic or query or topic_id,
                since=_since_from_hours(since_hours),
                limit=max_results or 20,
            )
        return [record.model_dump(mode="json") for record in records]

    @function_tool
    async def search_openalex(
        query: str = "",
        topic_id: str = "",
        max_results: int = 20,
        since_hours: int = 24,
    ) -> list[dict[str, Any]]:
        """Search OpenAlex for research candidates."""

        topic = topic_lookup.get(topic_id)
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True, trust_env=False) as client:
            records = await fetch_openalex(
                client,
                topic or query or topic_id,
                since=_since_from_hours(since_hours),
                limit=max_results or 20,
            )
        return [record.model_dump(mode="json") for record in records]

    @function_tool
    async def search_semantic_scholar(
        query: str = "",
        topic_id: str = "",
        max_results: int = 20,
        since_hours: int = 24,
    ) -> list[dict[str, Any]]:
        """Search Semantic Scholar for research candidates."""

        topic = topic_lookup.get(topic_id)
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True, trust_env=False) as client:
            records = await fetch_semantic_scholar(
                client,
                topic or query or topic_id,
                since=_since_from_hours(since_hours),
                limit=max_results or 20,
            )
        return [record.model_dump(mode="json") for record in records]

    @function_tool
    async def fetch_rss(
        url: str,
        name: str = "RSS",
        source_type: str = "rss",
        limit: int = 30,
        since_hours: int = 24,
    ) -> list[dict[str, Any]]:
        """Fetch an RSS feed and return recent records."""

        source = RssSource(name=name or url or "RSS", url=url, source_type=source_type or "rss")
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True, trust_env=False) as client:
            records = await fetch_rss_source(
                client,
                source,
                since=_since_from_hours(since_hours),
                limit=limit or 30,
            )
        return [record.model_dump(mode="json") for record in records]

    @function_tool
    async def fetch_url_metadata(url: str) -> dict[str, Any]:
        """Fetch page title and description metadata for a URL."""

        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True, trust_env=False) as client:
            return await fetch_url_metadata_impl(client, url)

    @function_tool
    async def load_seen_items(limit: int = 5000) -> dict[str, list[str]]:
        """Load recently seen dedupe keys from local autoNews history."""

        keys = sorted(await load_seen_keys(settings.database_path, limit=limit or 5000))
        return {"keys": keys}

    return OpenAITools(
        search_arxiv=search_arxiv,
        search_openalex=search_openalex,
        search_semantic_scholar=search_semantic_scholar,
        fetch_rss=fetch_rss,
        fetch_url_metadata=fetch_url_metadata,
        load_seen_items=load_seen_items,
    )


def build_openai_brief_agent(settings: AppSettings, topics: TopicsConfig):
    Agent, _, _ = _load_agents_sdk()
    model = settings.openai_model

    return Agent(
        name="autoNews brief writer",
        instructions=(
            f"{SYSTEM_PROMPT}\n\n"
            "Write directly from the provided pre-scored candidates. Keep ownership of the final "
            "structured output, and return only valid JSON."
        ),
        model=model,
    )


def build_openai_blog_agent(settings: AppSettings, topics: TopicsConfig):
    Agent, _, _ = _load_agents_sdk()
    model = settings.openai_model

    return Agent(
        name="autoNews blog writer",
        instructions=(
            f"{BLOG_SYSTEM_PROMPT}\n\n"
            "Write directly from the provided metadata and summaries. Keep ownership of the final "
            "structured output, and return only valid JSON."
        ),
        model=model,
    )


class OpenAINewsOrchestrator:
    def __init__(
        self,
        settings: AppSettings,
        topics: TopicsConfig,
        *,
        run_func: RunFunc | None = None,
    ) -> None:
        self.settings = settings
        self.topics = topics
        self.run_func = run_func

    async def _run_agent(self, agent: Any, prompt: str) -> Any:
        if self.run_func is not None:
            return await self.run_func(agent, prompt)
        _, Runner, _ = _load_agents_sdk()
        from agents import OpenAIProvider, RunConfig

        run_config = RunConfig(
            model_provider=OpenAIProvider(use_responses=False),
            tracing_disabled=True,
        )
        return await Runner.run(agent, prompt, run_config=run_config)

    async def synthesize(
        self,
        *,
        items: list[CandidateItem],
        since: str,
        limit: int,
    ) -> dict[str, Any]:
        agent = build_openai_brief_agent(self.settings, self.topics)
        topic_names = {topic.id: topic.name for topic in self.topics.topics}
        fallback_markdown = render_report(
            generated_at=utc_now(),
            since=since,
            items=items,
            topic_names=topic_names,
            dry_run=False,
            metadata={"fallback": True},
        )
        prompt = self._prompt(items=items, since=since, limit=limit, topic_names=topic_names)

        with isolated_openai_environment(self.settings):
            result = await self._run_agent(agent, prompt)
        structured = _coerce_structured_output(result)
        if structured is None:
            structured = {
                "markdown": fallback_markdown,
                "selected_item_ids": [item.id for item in items],
                "risk_flags": ["Structured synthesis returned no parseable output; used deterministic report."],
                "items": [],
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
            "Use only the supplied titles, summaries, URLs, scores, and evidence metadata.\n\n"
            "Output requirements:\n"
            "- Return ONLY one valid JSON object, with no Markdown fences and no commentary.\n"
            "- `markdown`: a compact, evidence-led brief written in Simplified Chinese; "
            "keep academic/technical terms and proper nouns in English.\n"
            "- `items`: for EACH id kept in `selected_item_ids`, return an object with `id`, "
            "`title_zh` (a concise Chinese headline), `summary_zh` (2-3 Chinese sentences), and "
            "`category` (exactly one of 研究/产品/观点/政策/行业/其他). Keep technical terms in English.\n"
            "- `risk_flags`: be explicit about uncertainty or weak evidence.\n\n"
            + orjson.dumps(payload, option=orjson.OPT_INDENT_2).decode("utf-8")
        )

    async def write_blogs(
        self,
        *,
        items: list[CandidateItem],
        topic_names: dict[str, str],
        concurrency: int = 4,
        on_item: Callable[[str], None] | None = None,
    ) -> dict[str, str]:
        if not items:
            return {}
        results: dict[str, str] = {}
        sem = asyncio.Semaphore(concurrency)
        total = len(items)
        done = 0

        async def one(item: CandidateItem) -> None:
            nonlocal done
            async with sem:
                body = await self._write_one_blog(item=item, topic_names=topic_names)
            done += 1
            if on_item is not None:
                on_item(f"撰写博客 {done}/{total}:{item.title_zh or item.title}")
            if body:
                results[item.id] = body

        with isolated_openai_environment(self.settings):
            await asyncio.gather(*(one(item) for item in items), return_exceptions=True)
        return results

    async def _write_one_blog(
        self,
        *,
        item: CandidateItem,
        topic_names: dict[str, str],
    ) -> str | None:
        agent = build_openai_blog_agent(self.settings, self.topics)
        prompt = self._blog_prompt(item, topic_names)
        try:
            result = await asyncio.wait_for(
                self._run_agent(agent, prompt),
                timeout=BLOG_TIMEOUT_SECONDS,
            )
        except TimeoutError:
            return None
        structured = _coerce_structured_output(result)
        if structured and isinstance(structured.get("body_zh"), str) and structured["body_zh"].strip():
            return structured["body_zh"].strip()
        return None

    def _blog_prompt(self, item: CandidateItem, topic_names: dict[str, str]) -> str:
        payload = {
            "id": item.id,
            "title": item.title,
            "title_zh": item.title_zh,
            "summary": item.summary,
            "summary_zh": item.summary_zh,
            "url": item.url,
            "source": item.source,
            "authors": item.authors,
            "topics": [topic_names.get(t, t) for t in item.topic_ids],
            "evidence_urls": item.evidence_urls,
            "reasons": item.reasons,
        }
        return (
            "Write a Chinese deep-dive blog post for ONE frontier item using only the supplied "
            "metadata, summaries, evidence URLs, and scoring reasons. Then return the final post "
            "as `body_zh`.\n\n"
            "Requirements for `body_zh`:\n"
            "- Return ONLY one valid JSON object shaped like {\"body_zh\": \"...\"}; no Markdown fences.\n"
            "- Ground EVERY statement in the provided summary/metadata/evidence URLs; this is a "
            "translate-and-explain task, NOT free writing. Never fabricate results, numbers, or "
            "claims; if the source is thin, write less and note 原文信息有限.\n"
            "- Simplified Chinese prose; KEEP technical/academic terms and proper nouns in "
            "English (model/method/dataset/metric names).\n"
            "- Markdown with 2-4 short `##` sections; about 400-700 Chinese characters (fewer if "
            "the source is limited).\n"
            "- Evidence-led; mark uncertainty; never invent results or numbers.\n\n"
            + orjson.dumps(payload, option=orjson.OPT_INDENT_2).decode("utf-8")
        )


def _coerce_structured_output(result: Any) -> dict[str, Any] | None:
    value = getattr(result, "final_output", result)
    parsed = _coerce_value(value)
    if parsed is not None:
        return parsed
    for text in _extract_result_texts(result):
        parsed = _try_parse_json(text)
        if parsed is not None:
            return parsed
    return None


def _coerce_value(value: Any) -> dict[str, Any] | None:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        return _try_parse_json(value)
    return None


def _extract_result_texts(result: Any) -> list[str]:
    texts: list[str] = []
    for attr in ("new_items", "raw_responses"):
        values = getattr(result, attr, None)
        if not values:
            continue
        for value in reversed(values):
            text = _extract_text(value)
            if text:
                texts.append(text)
    return texts


def _extract_text(value: Any) -> str | None:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return _extract_text_from_mapping(value)
    raw_item = getattr(value, "raw_item", None)
    if raw_item is not None:
        return _extract_text(raw_item)
    if isinstance(value, BaseModel):
        return _extract_text_from_mapping(value.model_dump(mode="json", exclude_unset=True))
    content = getattr(value, "content", None)
    if content is not None:
        return _extract_text_from_content(content)
    output = getattr(value, "output", None)
    if output is not None:
        return _extract_text(output)
    return None


def _extract_text_from_mapping(value: dict[str, Any]) -> str | None:
    if isinstance(value.get("text"), str):
        return value["text"]
    if isinstance(value.get("content"), str):
        return value["content"]
    if "content" in value:
        text = _extract_text_from_content(value["content"])
        if text:
            return text
    if "output" in value:
        return _extract_text(value["output"])
    return None


def _extract_text_from_content(content: Any) -> str | None:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return None
    parts: list[str] = []
    for item in content:
        if isinstance(item, str):
            parts.append(item)
        elif isinstance(item, dict) and isinstance(item.get("text"), str):
            parts.append(item["text"])
        elif isinstance(item, BaseModel):
            text = _extract_text_from_mapping(item.model_dump(mode="json", exclude_unset=True))
            if text:
                parts.append(text)
        else:
            text = getattr(item, "text", None)
            if isinstance(text, str):
                parts.append(text)
    return "".join(parts) or None


def _try_parse_json(text: str) -> dict[str, Any] | None:
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        stripped = "\n".join(lines).strip()
    try:
        value = orjson.loads(stripped)
    except orjson.JSONDecodeError:
        value = _try_parse_embedded_json(stripped)
    return value if isinstance(value, dict) else None


def _try_parse_embedded_json(text: str) -> Any | None:
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    in_string = False
    escape = False
    for index, char in enumerate(text[start:], start=start):
        if escape:
            escape = False
            continue
        if char == "\\" and in_string:
            escape = True
            continue
        if char == '"':
            in_string = not in_string
            continue
        if in_string:
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                try:
                    return orjson.loads(text[start : index + 1])
                except orjson.JSONDecodeError:
                    return None
    return None
