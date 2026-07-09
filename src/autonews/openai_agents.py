"""OpenAI Agents SDK 多智能体管线。

一天一份前沿简报的生成分为六个阶段，尽量提高「智能体占比」与产出质量：

  1. triage  —— 分块并行初筛：语义判断相关性/重要性，弥补纯关键词的不足
  2. cluster —— 跨源聚合：把同一事件/论文的多源报道合并，去掉语义重复
  3. analyst —— 逐条精读：结合原文全文产出结构化中文摘要（标题/摘要/要点/分类）
  4. writer  —— 逐条深度解读：为高优先级条目撰写博客正文（强 grounding）
  5. reviewer—— 逐条事实核查：对照原文核对，发现臆造则修订
  6. editor  —— 当日导读：给出编辑视角的综述、主题与推荐顺序

每个阶段都带超时与失败回退，任何单点失败都不会让整轮崩溃。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Literal

import orjson
from pydantic import BaseModel, Field

from autonews.enrich import enrich_items
from autonews.models import CandidateItem, utc_now
from autonews.render import render_report
from autonews.settings import AppSettings, isolated_openai_environment
from autonews.topics import TopicsConfig

logger = logging.getLogger(__name__)

RunFunc = Callable[..., Awaitable[Any]]
ProgressFn = Callable[[str], None] | None

CATEGORIES = ("研究", "产品", "观点", "政策", "行业", "其他")

# 各阶段默认并发与超时（可被 settings 覆盖）。
DEFAULT_CONCURRENCY = 6
STAGE_TIMEOUT_SECONDS = 150.0
TRIAGE_CHUNK = 12


SYSTEM_PROMPT = """You are autoNews, a careful frontier-research brief agent writing for
Chinese-speaking researchers. Prioritize primary sources and academic evidence. Be concise,
mark uncertainty, and do not overclaim.

Write all prose in Simplified Chinese, but KEEP technical and academic terms in their original
English: model names, method names, datasets, metrics, and proper nouns (e.g. Transformer, RLHF,
diffusion, arXiv, GPT, DINOv2). Do not translate those.

Return only the requested JSON object, with no Markdown fences and no commentary."""


GROUNDING_PROMPT = """GROUNDING IS THE TOP PRIORITY — DO NOT FABRICATE. Every statement must be
grounded in the provided title, summary, full text, or metadata. Never invent results, numbers,
benchmarks, dates, author claims, or conclusions. When the source is thin, say less and note
原文信息有限 rather than padding with guesses."""


def _has_chinese_text(value: str | None) -> bool:
    return bool(value and any("\u3400" <= char <= "\u9fff" for char in value))


class TriageVerdict(BaseModel):
    id: str
    keep: bool = True
    importance: float = 0.5
    category: Literal["研究", "产品", "观点", "政策", "行业", "其他"] = "其他"
    reason: str = ""


class TriageOutput(BaseModel):
    items: list[TriageVerdict] = Field(default_factory=list)


class ClusterGroup(BaseModel):
    primary_id: str
    duplicate_ids: list[str] = Field(default_factory=list)
    theme: str = ""


class ClusterOutput(BaseModel):
    clusters: list[ClusterGroup] = Field(default_factory=list)


class AnalystOutput(BaseModel):
    id: str
    title_zh: str = ""
    summary_zh: str = ""
    category: Literal["研究", "产品", "观点", "政策", "行业", "其他"] = "其他"
    key_points: list[str] = Field(default_factory=list)
    novelty: str = ""
    confidence: Literal["高", "中", "低"] = "中"
    caveats: list[str] = Field(default_factory=list)


class TitleTranslationItem(BaseModel):
    id: str
    title_zh: str = ""


class TitleTranslationOutput(BaseModel):
    items: list[TitleTranslationItem] = Field(default_factory=list)


class BlogOutput(BaseModel):
    body_zh: str


class ReviewOutput(BaseModel):
    verdict: Literal["通过", "修订"] = "通过"
    issues: list[str] = Field(default_factory=list)
    corrected_body_zh: str = ""


class DigestOutput(BaseModel):
    brief_zh: str = ""
    selected_item_ids: list[str] = Field(default_factory=list)
    risk_flags: list[str] = Field(default_factory=list)
    themes: list[str] = Field(default_factory=list)


# 兼容旧接口/测试：整轮综合的结构化输出。
class BriefOutput(BaseModel):
    markdown: str = ""
    selected_item_ids: list[str] = Field(default_factory=list)
    risk_flags: list[str] = Field(default_factory=list)
    items: list[dict[str, Any]] = Field(default_factory=list)


class PipelineResult(BaseModel):
    items: list[CandidateItem] = Field(default_factory=list)
    brief_zh: str = ""
    selected_item_ids: list[str] = Field(default_factory=list)
    risk_flags: list[str] = Field(default_factory=list)
    themes: list[str] = Field(default_factory=list)
    stage_stats: dict[str, Any] = Field(default_factory=dict)


def _load_agents_sdk() -> tuple[Any, Any, Any]:
    try:
        from agents import Agent, Runner, function_tool
    except ModuleNotFoundError as exc:  # pragma: no cover - import guard
        from autonews.exceptions import AutoNewsError

        raise AutoNewsError(
            "openai-agents is not installed. Run `uv add openai-agents` or "
            "`uv sync` after the lock file is updated."
        ) from exc
    return Agent, Runner, function_tool


def _build_agent(name: str, instructions: str, model: str) -> Any:
    Agent, _, _ = _load_agents_sdk()
    return Agent(name=name, instructions=instructions, model=model)


def _dumps(payload: Any) -> str:
    return orjson.dumps(payload, option=orjson.OPT_INDENT_2).decode("utf-8")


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
        self.model = settings.openai_model
        self.concurrency = int(getattr(settings, "agent_concurrency", DEFAULT_CONCURRENCY) or DEFAULT_CONCURRENCY)

    # ---- low-level agent runner -------------------------------------------------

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

    async def _run_structured(
        self,
        *,
        name: str,
        instructions: str,
        prompt: str,
        timeout: float = STAGE_TIMEOUT_SECONDS,
    ) -> dict[str, Any] | None:
        agent = _build_agent(name, instructions, self.model)
        try:
            result = await asyncio.wait_for(self._run_agent(agent, prompt), timeout=timeout)
        except (TimeoutError, asyncio.TimeoutError):
            logger.warning("agent %s timed out", name)
            return None
        except Exception as exc:  # noqa: BLE001 - 单智能体失败不应中断整轮
            logger.warning("agent %s failed: %s", name, exc)
            return None
        return _coerce_structured_output(result)

    async def _gather_limited(self, coros: list[Awaitable[Any]]) -> list[Any]:
        sem = asyncio.Semaphore(self.concurrency)

        async def guarded(coro: Awaitable[Any]) -> Any:
            async with sem:
                return await coro

        return await asyncio.gather(*(guarded(c) for c in coros), return_exceptions=True)

    # ---- stage 1: triage --------------------------------------------------------

    async def _triage(
        self, candidates: list[CandidateItem], topic_names: dict[str, str]
    ) -> dict[str, TriageVerdict]:
        chunks = [candidates[i : i + TRIAGE_CHUNK] for i in range(0, len(candidates), TRIAGE_CHUNK)]
        instructions = (
            f"{SYSTEM_PROMPT}\n\nYou are the triage editor. Judge each candidate's relevance and "
            "importance to the brief's topics."
        )

        async def one(chunk: list[CandidateItem], index: int) -> dict[str, Any] | None:
            payload = {
                "topics": topic_names,
                "candidates": [
                    {
                        "id": item.id,
                        "title": item.title,
                        "summary": item.summary[:600],
                        "source": item.source,
                        "source_type": item.source_type,
                        "topic_ids": item.topic_ids,
                    }
                    for item in chunk
                ],
            }
            prompt = (
                "Triage these frontier-news candidates. For EACH candidate return an object with "
                "`id`, `keep` (bool — false for off-topic/marketing/spam/pure listicles), "
                "`importance` (0-1 float; higher = more consequential for AI4S/AGI/scientific "
                "discovery/superintelligent compute/frontier labs), `category` (one of "
                f"{'/'.join(CATEGORIES)}), and a short Chinese `reason`.\n"
                "Return ONLY JSON: {\"items\": [ ... ]}.\n\n" + _dumps(payload)
            )
            return await self._run_structured(
                name=f"triage-{index}", instructions=instructions, prompt=prompt, timeout=90.0
            )

        results = await self._gather_limited([one(chunk, i) for i, chunk in enumerate(chunks)])
        verdicts: dict[str, TriageVerdict] = {}
        for raw in results:
            if not isinstance(raw, dict):
                continue
            try:
                parsed = TriageOutput.model_validate(raw)
            except Exception:  # noqa: BLE001
                continue
            for verdict in parsed.items:
                verdicts[verdict.id] = verdict
        return verdicts

    # ---- stage 2: cluster -------------------------------------------------------

    async def _cluster(self, items: list[CandidateItem]) -> list[ClusterGroup]:
        if len(items) < 3:
            return []
        instructions = (
            f"{SYSTEM_PROMPT}\n\nYou de-duplicate coverage: group items that describe the SAME "
            "underlying paper, release, or event (possibly across different sources/languages)."
        )
        payload = [
            {"id": item.id, "title": item.title, "source": item.source, "url": item.url}
            for item in items
        ]
        prompt = (
            "Cluster items that report the SAME underlying story. Only group items you are "
            "confident are the same; keep distinct work separate. For each cluster with 2+ members "
            "return `primary_id` (the most authoritative/primary source, prefer arXiv/official), "
            "`duplicate_ids` (the others), and a short Chinese `theme`. Singletons need NOT be "
            "returned.\nReturn ONLY JSON: {\"clusters\": [ ... ]}.\n\n" + _dumps(payload)
        )
        raw = await self._run_structured(
            name="cluster", instructions=instructions, prompt=prompt, timeout=90.0
        )
        if not isinstance(raw, dict):
            return []
        try:
            return ClusterOutput.model_validate(raw).clusters
        except Exception:  # noqa: BLE001
            return []

    # ---- stage 3: analyst -------------------------------------------------------

    async def _analyze_one(
        self, item: CandidateItem, fulltext: str, topic_names: dict[str, str]
    ) -> AnalystOutput | None:
        instructions = f"{SYSTEM_PROMPT}\n\n{GROUNDING_PROMPT}\n\nYou are a research analyst."
        payload = {
            "id": item.id,
            "title": item.title,
            "summary": item.summary,
            "full_text": fulltext[:6000],
            "url": item.url,
            "source": item.source,
            "authors": item.authors[:8],
            "topics": [topic_names.get(t, t) for t in item.topic_ids],
        }
        prompt = (
            "Read the item and produce a grounded structured analysis. Return ONLY JSON with: "
            "`id`, `title_zh` (required concise Simplified Chinese headline: if the original "
            "title is already Chinese, reuse/polish that Chinese title; otherwise translate/localize "
            "the title into Chinese while keeping technical names in English), "
            "`summary_zh` (2-3 Chinese sentences), "
            f"`category` (one of {'/'.join(CATEGORIES)}), `key_points` (2-4 Chinese bullet strings, "
            "each grounded), `novelty` (one Chinese sentence on what is new), `confidence` "
            "(高/中/低 for evidence strength), `caveats` (0-3 Chinese strings). Keep technical "
            "terms in English.\n\n" + _dumps(payload)
        )
        raw = await self._run_structured(
            name=f"analyst-{item.id[:8]}", instructions=instructions, prompt=prompt, timeout=120.0
        )
        if not isinstance(raw, dict):
            return None
        try:
            return AnalystOutput.model_validate({**raw, "id": raw.get("id") or item.id})
        except Exception:  # noqa: BLE001
            return None

    async def _translate_missing_titles(self, items: list[CandidateItem]) -> dict[str, str]:
        if not items:
            return {}
        instructions = (
            f"{SYSTEM_PROMPT}\n\nYou are a headline translator for a Chinese research brief."
        )
        payload = [{"id": item.id, "title": item.title} for item in items]
        prompt = (
            "Translate/localize each title into a concise Simplified Chinese headline. If the "
            "original title is already Chinese, return that Chinese title unchanged or lightly "
            "polished. Keep technical terms, model names, datasets, organization names, and product "
            "names in English. Return ONLY JSON: {\"items\":[{\"id\":\"...\",\"title_zh\":\"...\"}]}.\n\n"
            + _dumps(payload)
        )
        raw = await self._run_structured(
            name="title-translator", instructions=instructions, prompt=prompt, timeout=90.0
        )
        if not isinstance(raw, dict):
            return {}
        try:
            parsed = TitleTranslationOutput.model_validate(raw)
        except Exception:  # noqa: BLE001
            return {}
        return {item.id: item.title_zh.strip() for item in parsed.items if item.title_zh.strip()}

    # ---- stage 4: writer --------------------------------------------------------

    async def _write_one(
        self, item: CandidateItem, note: AnalystOutput | None, fulltext: str
    ) -> str | None:
        instructions = (
            f"{SYSTEM_PROMPT}\n\n{GROUNDING_PROMPT}\n\nYou write a frontier-research deep-dive blog "
            "post in Simplified Chinese. This is a TRANSLATE-AND-EXPLAIN task, not free writing."
        )
        payload = {
            "title": item.title,
            "title_zh": (note.title_zh if note else None) or item.title_zh,
            "summary": item.summary,
            "analysis": note.model_dump() if note else None,
            "full_text": fulltext[:6000],
            "url": item.url,
            "source": item.source,
            "authors": item.authors[:8],
            "evidence_urls": item.evidence_urls,
        }
        prompt = (
            "Write a Chinese deep-dive using ONLY the supplied analysis, summary, full text, and "
            "metadata. Return ONLY JSON shaped like {\"body_zh\": \"...\"}.\n"
            "- Markdown with 2-4 short `##` sections; ~450-750 Chinese characters (fewer if the "
            "source is thin — then note 原文信息有限).\n"
            "- Ground every claim; never invent numbers or results. Keep technical/method/model/"
            "dataset names in English.\n\n" + _dumps(payload)
        )
        raw = await self._run_structured(
            name=f"writer-{item.id[:8]}", instructions=instructions, prompt=prompt, timeout=150.0
        )
        if isinstance(raw, dict) and isinstance(raw.get("body_zh"), str) and raw["body_zh"].strip():
            return raw["body_zh"].strip()
        return None

    # ---- stage 5: reviewer ------------------------------------------------------

    async def _review_one(self, item: CandidateItem, body_zh: str, fulltext: str) -> str:
        instructions = (
            f"{SYSTEM_PROMPT}\n\nYou are a strict fact-checker. Compare the draft against the source "
            "and flag any claim NOT supported by the provided material (fabricated numbers, results, "
            "dates, or over-claims)."
        )
        payload = {
            "title": item.title,
            "summary": item.summary,
            "full_text": fulltext[:6000],
            "draft_body_zh": body_zh,
        }
        prompt = (
            "Fact-check the draft against the source material. Return ONLY JSON with `verdict` "
            "(通过 if fully grounded, 修订 if any unsupported claim), `issues` (Chinese strings "
            "naming each problem), and `corrected_body_zh` (ONLY when 修订: the corrected Markdown "
            "post that removes/fixes unsupported claims while keeping grounded content; otherwise "
            "empty string). Do NOT add new facts.\n\n" + _dumps(payload)
        )
        raw = await self._run_structured(
            name=f"reviewer-{item.id[:8]}", instructions=instructions, prompt=prompt, timeout=120.0
        )
        if not isinstance(raw, dict):
            return body_zh
        try:
            review = ReviewOutput.model_validate(raw)
        except Exception:  # noqa: BLE001
            return body_zh
        if review.verdict == "修订" and review.corrected_body_zh.strip():
            return review.corrected_body_zh.strip()
        return body_zh

    # ---- stage 6: editor --------------------------------------------------------

    async def _edit(
        self, items: list[CandidateItem], since: str, topic_names: dict[str, str]
    ) -> DigestOutput:
        instructions = (
            f"{SYSTEM_PROMPT}\n\nYou are the managing editor writing the day's opening note."
        )
        payload = {
            "since": since,
            "topics": topic_names,
            "items": [
                {
                    "id": item.id,
                    "title_zh": item.title_zh or item.title,
                    "summary_zh": item.summary_zh or item.summary[:200],
                    "category": item.category,
                    "topic_ids": item.topic_ids,
                    "score": item.score.total,
                }
                for item in items
            ],
        }
        prompt = (
            "Write the daily editor's note. Return ONLY JSON with `brief_zh` (a 180-360 Chinese "
            "character overview highlighting the 3-5 most important developments and the day's "
            "themes; keep technical terms in English), `themes` (2-4 short Chinese theme strings), "
            "`selected_item_ids` (ALL item ids in your recommended reading order, most important "
            "first), and `risk_flags` (Chinese strings on weak evidence or caveats).\n\n"
            + _dumps(payload)
        )
        raw = await self._run_structured(
            name="editor", instructions=instructions, prompt=prompt, timeout=120.0
        )
        if not isinstance(raw, dict):
            return DigestOutput(selected_item_ids=[item.id for item in items])
        try:
            return DigestOutput.model_validate(raw)
        except Exception:  # noqa: BLE001
            return DigestOutput(selected_item_ids=[item.id for item in items])

    # ---- orchestration ----------------------------------------------------------

    async def run_pipeline(
        self,
        *,
        items: list[CandidateItem],
        since: str,
        limit: int,
        deep_dive_limit: int,
        on_progress: ProgressFn = None,
    ) -> PipelineResult:
        def progress(message: str) -> None:
            if on_progress is not None:
                on_progress(message)

        topic_names = {topic.id: topic.name for topic in self.topics.topics}
        stage_stats: dict[str, Any] = {}

        with isolated_openai_environment(self.settings):
            # Stage 1: triage —— 语义初筛所有候选
            progress(f"① 初筛 {len(items)} 条候选(多智能体分块并行)…")
            verdicts = await self._triage(items, topic_names)
            stage_stats["triage_scored"] = len(verdicts)

            def rank_key(item: CandidateItem) -> tuple[float, float]:
                verdict = verdicts.get(item.id)
                imp = verdict.importance if verdict else 0.4
                return (imp, item.score.total)

            kept = [
                item
                for item in items
                if (verdicts.get(item.id).keep if item.id in verdicts else True)
            ]
            kept.sort(key=rank_key, reverse=True)
            report_items = kept[:limit]
            for item in report_items:
                verdict = verdicts.get(item.id)
                if verdict and verdict.category:
                    item.category = verdict.category
            progress(f"初筛保留 {len(report_items)}/{len(items)} 条进入精读")

            # Stage 2: cluster —— 跨源语义去重
            progress("② 跨源聚合去重…")
            clusters = await self._cluster(report_items)
            by_id = {item.id: item for item in report_items}
            duplicate_ids: set[str] = set()
            for group in clusters:
                primary = by_id.get(group.primary_id)
                if not primary:
                    continue
                for dup_id in group.duplicate_ids:
                    dup = by_id.get(dup_id)
                    if not dup or dup.id == primary.id:
                        continue
                    duplicate_ids.add(dup.id)
                    primary.evidence_urls = sorted(set(primary.evidence_urls) | {dup.url})
                    primary.reasons = sorted(set(primary.reasons) | {f"另见:{dup.source}"})
            primaries = [item for item in report_items if item.id not in duplicate_ids]
            stage_stats["clusters_merged"] = len(duplicate_ids)
            progress(f"聚合后剩 {len(primaries)} 条独立信号(合并 {len(duplicate_ids)} 条重复)")

            # 富文本：为进入精读的条目抓原文全文（httpx，非 LLM）
            progress(f"③ 抓取 {len(primaries)} 条原文全文用于 grounding…")
            fulltext = await enrich_items(primaries, proxy=None)
            stage_stats["enriched"] = len(fulltext)
            progress(f"成功获取全文 {len(fulltext)}/{len(primaries)} 条")

            # Stage 3: analyst —— 逐条精读（全部进报告的条目）
            progress(f"④ 精读分析 {len(primaries)} 条(逐条智能体并行)…")
            notes_list = await self._gather_limited(
                [self._analyze_one(item, fulltext.get(item.id, ""), topic_names) for item in primaries]
            )
            notes: dict[str, AnalystOutput] = {}
            for item, note in zip(primaries, notes_list, strict=False):
                if isinstance(note, AnalystOutput):
                    notes[item.id] = note
                    item.title_zh = note.title_zh or item.title_zh
                    item.summary_zh = note.summary_zh or item.summary_zh
                    item.category = note.category or item.category
                    item.key_points = note.key_points
                    item.analysis_confidence = note.confidence
                    if note.caveats:
                        item.risk_flags = sorted(set(item.risk_flags) | set(note.caveats))
                if not item.title_zh and _has_chinese_text(item.title):
                    item.title_zh = item.title
            stage_stats["analyzed"] = len(notes)
            missing_title_items = [item for item in primaries if not item.title_zh]
            if missing_title_items:
                progress(f"补全 {len(missing_title_items)} 条中文标题…")
                translations = await self._translate_missing_titles(missing_title_items)
                for item in missing_title_items:
                    item.title_zh = translations.get(item.id) or item.title_zh
                    if not item.title_zh and _has_chinese_text(item.title):
                        item.title_zh = item.title
                stage_stats["titles_backfilled"] = sum(1 for item in missing_title_items if item.title_zh)

            # Stage 4+5: writer + reviewer —— 高优先级条目深度解读并核查
            deep_items = primaries[: max(0, deep_dive_limit)]
            progress(f"⑤ 为 top {len(deep_items)} 条撰写深度解读并事实核查…")

            async def write_and_review(item: CandidateItem) -> tuple[str, str | None]:
                body = await self._write_one(item, notes.get(item.id), fulltext.get(item.id, ""))
                if not body:
                    return item.id, None
                reviewed = await self._review_one(item, body, fulltext.get(item.id, ""))
                return item.id, reviewed

            deep_results = await self._gather_limited([write_and_review(item) for item in deep_items])
            body_by_id: dict[str, str] = {}
            for outcome in deep_results:
                if isinstance(outcome, tuple):
                    item_id, body = outcome
                    if body:
                        body_by_id[item_id] = body
            for item in primaries:
                if item.id in body_by_id:
                    item.body_zh = body_by_id[item.id]
            stage_stats["deep_dives"] = len(body_by_id)

            # Stage 6: editor —— 当日导读与排序
            progress("⑥ 生成当日导读与编辑排序…")
            digest = await self._edit(primaries, since, topic_names)

        order = {item_id: rank for rank, item_id in enumerate(digest.selected_item_ids)}
        primaries.sort(key=lambda it: order.get(it.id, len(order) + 1))

        progress("多智能体管线完成")
        return PipelineResult(
            items=primaries,
            brief_zh=digest.brief_zh,
            selected_item_ids=digest.selected_item_ids or [item.id for item in primaries],
            risk_flags=digest.risk_flags,
            themes=digest.themes,
            stage_stats=stage_stats,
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
