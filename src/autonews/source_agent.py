"""订阅请求处理 agent：激活个人信息源或建立持续的兴趣检索。

用户提交订阅请求后，本模块同步完成处理（web 端会等待返回的 reply）：
LLM 把请求路由为 add_source / watch_query / unsupported 三种意图；旧版
watch_topic 输出仍兼容。add_source 会识别真实 feed 或可抓取的 HTML 新闻页，
watch_query 则把自然语言归一化为可复用的持久检索。任何 LLM / 网络 / 解析
失败都退化为确定性兜底，分析阶段之后绝不向调用方抛异常。
"""

from __future__ import annotations

import asyncio
import logging
import weakref
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import feedparser
import httpx
import orjson

from autonews import localdb
from autonews.fetchers import parse_html_news_records
from autonews.interests import InterestSpec, build_search_query, normalize_interest_payload
from autonews.networking import DEFAULT_HTTP_HEADERS
from autonews.settings import AppSettings, build_openai_env
from autonews.topics import load_topics
from autonews.url_safety import UnsafeUrlError, get_public_http_url

logger = logging.getLogger(__name__)

LLM_TIMEOUT = 60.0
LLM_MAX_TOKENS = 2000
SOURCE_CHECK_TIMEOUT = 20.0
# One request may probe a homepage and several ``alternate`` feed links. The
# per-request httpx timeout is deliberately shorter, but the whole discovery
# operation must also have a hard wall-clock bound.
SOURCE_CHECK_TOTAL_TIMEOUT = 60.0
# 临时订阅的有效期（天）
TEMP_SOURCE_DAYS = 7
# 单次最多关联的共享主题数。显式订阅单独存储，不污染行为 EMA。
MAX_TOPIC_IDS = 2
MAX_ALTERNATE_FEEDS = 8
MAX_INTEREST_RAW_TEXT = 1000
_SOURCE_LOCKS_BY_LOOP: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[int, asyncio.Lock]
] = weakref.WeakKeyDictionary()
_SOURCE_LLM_SEMAPHORES_BY_LOOP: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, asyncio.Semaphore
] = weakref.WeakKeyDictionary()
SOURCE_REQUEST_LLM_CONCURRENCY = 4

_SOURCE_TYPES = {"rss", "wechat", "html_news"}
_LANGUAGES = {"zh", "en"}
_SOURCE_KINDS = {"site", "wechat"}
_INTEREST_KINDS = {"conference", "topic", "other"}

_FALLBACK_REPLY = "智能分析暂时不可用，我先按请求类型直接处理；如有偏差可以补充说明后重新提交。"
_GENERIC_PENDING_REPLY = "已收到你的订阅请求，稍后会处理。"
_UNSUPPORTED_REPLY = (
    "抱歉，这个请求暂时无法支持。目前可以订阅具体网站/RSS、微信公众号，"
    "或描述想关注的主题方向，欢迎换一种方式再试。"
)


def _url_log_label(value: str) -> str:
    """Log only a hostname, never URL credentials or query tokens."""

    try:
        return urlsplit(value).hostname or "<invalid-url>"
    except ValueError:
        return "<invalid-url>"


def _source_user_lock(user_id: int) -> asyncio.Lock:
    """Return a per-user lock without coupling locks across event loops."""

    loop = asyncio.get_running_loop()
    locks = _SOURCE_LOCKS_BY_LOOP.setdefault(loop, {})
    return locks.setdefault(user_id, asyncio.Lock())


def _source_llm_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    semaphore = _SOURCE_LLM_SEMAPHORES_BY_LOOP.get(loop)
    if semaphore is None:
        semaphore = asyncio.Semaphore(SOURCE_REQUEST_LLM_CONCURRENCY)
        _SOURCE_LLM_SEMAPHORES_BY_LOOP[loop] = semaphore
    return semaphore


async def _source_capacity_rejection(
    settings: AppSettings,
    db_path: Path,
    *,
    user_id: int,
    source_url: str,
) -> str | None:
    """Fast, read-only cap check used before any network/LLM work.

    The authoritative check remains the ``BEGIN IMMEDIATE`` transaction in
    ``localdb.upsert_user_source``. This preflight only avoids probing an
    obviously full account; comparing the submitted URL against all stored
    identities preserves idempotent updates for the common case.
    """

    limit = settings.personal_sources_per_user
    if limit < 0:
        return None
    now_iso = datetime.now(UTC).isoformat()
    rows = await localdb.list_user_sources(db_path, user_id)
    active = [
        row
        for row in rows
        if row.get("status") == "active"
        and (not row.get("expires_at") or str(row["expires_at"]) > now_iso)
    ]
    if len(active) < limit:
        return None
    requested_identity = localdb.canonicalize_source_url(source_url)
    for row in active:
        for value in (
            row.get("url"),
            row.get("canonical_url"),
            row.get("canonical_fetch_url"),
        ):
            if value and localdb.canonicalize_source_url(str(value)) == requested_identity:
                return None
    return (
        f"你当前最多可保留 {limit} 个具体信息源；"
        "请先在「我的订阅」中移除一个再添加。"
    )


async def handle_source_request(
    settings: AppSettings,
    db_path: Path,
    *,
    user_id: int,
    kind: str,
    name: str,
    url: str | None,
    note: str | None,
    duration: str,
) -> dict[str, Any]:
    """处理一条订阅请求并返回 resolve 后的 source_requests 行。

    分析/执行阶段的任何意外都被兜住：请求置 pending 并附通用回复，
    保证 web 端总能同步拿到 reply。
    """

    row = await localdb.create_source_request(
        db_path, user_id, kind=kind, name=name, url=url, note=note, duration=duration
    )
    # Reject a clearly full account before invoking the LLM or doing DNS/HTTP
    # work. The final SQLite transaction below remains authoritative for races.
    if url or kind in _SOURCE_KINDS:
        source_url_for_cap = (url or "").strip()
        if source_url_for_cap:
            try:
                rejection = await _source_capacity_rejection(
                    settings,
                    db_path,
                    user_id=user_id,
                    source_url=source_url_for_cap,
                )
            except Exception as exc:  # noqa: BLE001 - preflight is advisory
                logger.warning("source capacity preflight failed: %s", type(exc).__name__)
                rejection = None
            if rejection is not None:
                return await localdb.resolve_source_request(
                    db_path,
                    row["id"],
                    status="rejected",
                    reply=rejection,
                    resolution={"intent": "add_source", "source": None, "topic_ids": []},
                )
    try:
        async with _source_llm_semaphore():
            decision = await _analyze_request(
                settings, kind=kind, name=name, url=url, note=note
            )
        # 用户明确提交的 URL 是事实输入，不能被模型改写或替换。
        if url and isinstance(decision.get("source"), dict):
            decision["source"]["url"] = url
        status, reply = await _apply_decision(
            settings,
            db_path,
            user_id=user_id,
            request_id=row["id"],
            kind=kind,
            name=name,
            url=url,
            note=note,
            duration=duration,
            decision=decision,
        )
    except Exception as exc:  # noqa: BLE001 - 同步接口不许把异常抛给 web 端
        logger.warning(
            "source request %s handling failed: %s", row["id"], type(exc).__name__
        )
        decision = {"intent": None, "source": None, "topic_ids": [], "interest": None}
        status, reply = "pending", _GENERIC_PENDING_REPLY
    return await localdb.resolve_source_request(
        db_path,
        row["id"],
        status=status,
        reply=reply,
        resolution={
            "intent": decision.get("intent"),
            "source": decision.get("source"),
            "topic_ids": decision.get("topic_ids") or [],
            "interest": decision.get("interest"),
        },
    )


# ---------------------------------------------------------------------------
# 意图分析（LLM + 确定性兜底）
# ---------------------------------------------------------------------------


async def _analyze_request(
    settings: AppSettings,
    *,
    kind: str,
    name: str,
    url: str | None,
    note: str | None,
) -> dict[str, Any]:
    """LLM 路由订阅意图；无 API key 或任何失败都走确定性兜底。"""

    if not settings.openai_api_key:
        logger.info("OPENAI_API_KEY not configured, source request uses fallback routing")
        return _fallback_decision(kind=kind, name=name, url=url, note=note)
    try:
        raw = await _call_llm(settings, kind=kind, name=name, url=url, note=note)
        decision = _parse_decision(raw) if raw else None
    except Exception as exc:  # noqa: BLE001 - LLM 网关不可用不阻塞订阅
        logger.warning(
            "source request analysis failed, fallback routing: %s",
            type(exc).__name__,
        )
        decision = None
    if decision is None:
        return _fallback_decision(kind=kind, name=name, url=url, note=note)
    return decision


async def _call_llm(
    settings: AppSettings,
    *,
    kind: str,
    name: str,
    url: str | None,
    note: str | None,
) -> str | None:
    """让 LLM 输出意图 JSON，返回原始文本（仿 personalize._generate_profile_text）。"""

    from openai import AsyncOpenAI

    openai_env = build_openai_env(settings)
    prompt = _build_prompt(
        kind=kind,
        name=name,
        url=url,
        note=note,
        topics=_load_topic_options(settings),
    )
    client = AsyncOpenAI(
        api_key=openai_env["OPENAI_API_KEY"],
        base_url=openai_env.get("OPENAI_BASE_URL"),
        timeout=LLM_TIMEOUT,
        max_retries=0,
    )
    try:
        response = await client.chat.completions.create(
            model=openai_env["OPENAI_MODEL"],
            messages=[{"role": "user", "content": prompt}],
            max_tokens=LLM_MAX_TOKENS,
        )
    finally:
        await client.close()
    content = response.choices[0].message.content if response.choices else None
    text = (content or "").strip()
    return text or None


def _build_prompt(
    *,
    kind: str,
    name: str,
    url: str | None,
    note: str | None,
    topics: list[tuple[str, str]],
) -> str:
    topics_lines = (
        "\n".join(f"- {topic_id}：{label}" for topic_id, label in topics)
        or "（当前无可用主题）"
    )
    return f"""你是 autoNews 的订阅请求处理助手。用户提交了一条订阅请求，请判断意图并给用户回复。

请求类型：{kind}
名称：{name}
URL：{url or "（无）"}
备注：{note or "（无）"}

可选主题列表（仅供 watch_query 意图选择）：
{topics_lines}

路由规则：
- 请求类型为 site/wechat，或任何带具体 URL 的请求 → intent 为 "add_source"；wechat 无 URL 时 source.url 填 null。
- 请求类型为 conference/topic/other，属于方向性关注且没有具体站点 URL → intent 为 "watch_query"。把用户原话转换成 interest，并保留明确的排除条件；topic_ids 从上面的主题列表中选最相关的，最多 2 个，选不出来可为空。
- 请求明显与前沿资讯无关或无法满足 → intent 为 "unsupported"，礼貌说明原因。

只输出 JSON，不要输出任何其他内容：
{{"intent": "add_source" | "watch_query" | "unsupported",
  "source": {{"name": "...", "url": "... 或 null", "source_type": "rss" | "wechat" | "html_news", "language": "zh" | "en"}} 或 null,
  "topic_ids": ["..."],
  "interest": {{
    "query": "简洁的核心检索描述",
    "external_query": "面向外部搜索引擎的简洁英文检索词；即使用户用中文描述也要填写",
    "include_terms": ["必须关注的词或短语"],
    "exclude_terms": ["明确不想看的词或短语"],
    "entities": ["公司、人物、项目等实体"],
    "aliases": {{"实体": ["别名"]}},
    "topic_ids": ["可选主题 id"],
    "content_types": ["paper/news/blog/product/conference/journal 等"],
    "language": "zh" | "en" | "any" | null,
    "academic": true | false | null,
    "venue": ["会议或期刊名，可带年份"],
    "year": 2026 或 null
  }} 或 null,
  "reply": "给用户的 2-4 句中文回复"}}"""


def _parse_decision(text: str) -> dict[str, Any] | None:
    """从 LLM 输出提取意图 JSON 并做字段白名单归一化；不合法返回 None。"""

    payload = _try_parse_json(text)
    if payload is None:
        return None
    intent = payload.get("intent")
    if intent not in ("add_source", "watch_query", "watch_topic", "unsupported"):
        return None
    interest = _normalize_interest(payload)
    topic_ids = _normalize_topic_ids(payload.get("topic_ids"))
    if not topic_ids and interest is not None:
        topic_ids = interest.get("topic_ids", [])[:MAX_TOPIC_IDS]
    return {
        "intent": intent,
        "source": _normalize_source(payload.get("source")),
        "topic_ids": topic_ids,
        "interest": interest,
        "reply": str(payload.get("reply") or "").strip(),
    }


def _normalize_interest(payload: dict[str, Any]) -> dict[str, Any] | None:
    """提取并约束新版 interest；也接受把字段直接放在顶层的输出。"""

    value = payload.get("interest")
    if value is None:
        field_names = {
            "query",
            "external_query",
            "include_terms",
            "exclude_terms",
            "entities",
            "aliases",
            "topic_ids",
            "content_types",
            "language",
            "academic",
            "venue",
            "year",
        }
        value = {key: payload.get(key) for key in field_names if key in payload}
    try:
        spec = normalize_interest_payload(value)
    except Exception as exc:  # noqa: BLE001 - 模型字段永远不可信
        logger.info("invalid structured interest ignored: %s", type(exc).__name__)
        return None
    dumped = spec.model_dump(exclude={"query_hash"})
    return dumped if any(_interest_has_value(item) for item in dumped.values()) else None


def _interest_has_value(value: Any) -> bool:
    return value is not None and value != "" and value != [] and value != {}


def _try_parse_json(text: str) -> dict[str, Any] | None:
    """宽容地从文本中提取第一个 JSON 对象（思路同 openai_agents._try_parse_json）。"""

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
        start = stripped.find("{")
        end = stripped.rfind("}")
        if start < 0 or end <= start:
            return None
        try:
            value = orjson.loads(stripped[start : end + 1])
        except orjson.JSONDecodeError:
            return None
    return value if isinstance(value, dict) else None


def _normalize_source(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    name = str(value.get("name") or "").strip() or None
    url = str(value.get("url") or "").strip() or None
    source_type = str(value.get("source_type") or "").strip()
    if source_type not in _SOURCE_TYPES:
        source_type = "rss"
    language = str(value.get("language") or "").strip()
    if language not in _LANGUAGES:
        language = "zh"
    return {"name": name, "url": url, "source_type": source_type, "language": language}


def _normalize_topic_ids(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    topic_ids: list[str] = []
    for item in value:
        if isinstance(item, str) and item.strip() and item.strip() not in topic_ids:
            topic_ids.append(item.strip())
    return topic_ids[:MAX_TOPIC_IDS]


def _fallback_decision(
    *, kind: str, name: str, url: str | None, note: str | None = None
) -> dict[str, Any]:
    """LLM 不可用时的确定性路由：有 URL 或站点/公众号类即 add_source。"""

    intent = "add_source" if (url or kind in _SOURCE_KINDS) else "watch_query"
    source = None
    interest = None
    if intent == "add_source":
        source = {
            "name": name,
            "url": url,
            "source_type": "wechat" if kind == "wechat" else "rss",
            "language": "zh",
        }
    else:
        interest = _build_interest_spec(
            kind=kind,
            name=name,
            note=note,
            interest=None,
            topic_ids=[],
        ).model_dump(exclude={"query_hash"})
    return {
        "intent": intent,
        "source": source,
        "topic_ids": [],
        "interest": interest,
        "reply": _FALLBACK_REPLY,
    }


def _load_topic_options(settings: AppSettings) -> list[tuple[str, str]]:
    """可用主题的 (id, 展示名) 列表；配置异常时为空列表。"""

    try:
        topics = load_topics(settings.topics_path).topics
    except Exception as exc:  # noqa: BLE001 - 主题配置缺失不阻塞订阅流程
        logger.warning("topics unavailable for source request: %s", type(exc).__name__)
        return []
    return [(topic.id, topic.display_name) for topic in topics]


# ---------------------------------------------------------------------------
# 按意图执行
# ---------------------------------------------------------------------------


async def _apply_decision(
    settings: AppSettings,
    db_path: Path,
    *,
    user_id: int,
    request_id: int,
    kind: str,
    name: str,
    url: str | None,
    note: str | None,
    duration: str,
    decision: dict[str, Any],
) -> tuple[str, str]:
    """按意图执行落库动作，返回 (status, reply)。"""

    intent = decision["intent"]
    llm_reply = decision.get("reply") or ""
    # 方向类表单在没有用户 URL 时永远表示一个检索条件。模型不能凭空补一个
    # URL 把它变成来源，也不能让一个合法的自然语言关注请求空转为 pending。
    if kind in _INTEREST_KINDS and not url:
        intent = "watch_query"
        decision["intent"] = intent
    # 反过来，来源类表单若被旧模型误判为 watch_topic，仍按来源表单处理。
    elif (url or kind in _SOURCE_KINDS) and intent in ("watch_query", "watch_topic"):
        intent = "add_source"
        decision["intent"] = intent
    if intent == "add_source":
        # Serialize capacity preflight + discovery per user. This prevents a
        # burst racing for the last slot from launching one network probe per
        # request; the database transaction still protects multi-process races.
        async with _source_user_lock(user_id):
            return await _apply_add_source(
                settings,
                db_path,
                user_id=user_id,
                request_id=request_id,
                kind=kind,
                name=name,
                url=url,
                duration=duration,
                source=decision.get("source"),
                llm_reply=llm_reply,
                decision=decision,
            )
    if intent in ("watch_query", "watch_topic"):
        spec = _build_interest_spec(
            kind=kind,
            name=name,
            note=note,
            interest=decision.get("interest"),
            topic_ids=decision.get("topic_ids") or [],
        )
        decision["interest"] = spec.model_dump(exclude={"query_hash"})
        return await _apply_watch_query(
            settings,
            db_path,
            user_id=user_id,
            request_id=request_id,
            kind=kind,
            name=name,
            note=note,
            spec=spec,
            topic_ids=decision.get("topic_ids") or [],
            duration=duration,
        )
    # unsupported：礼貌拒绝
    return "rejected", llm_reply or _UNSUPPORTED_REPLY


async def _apply_add_source(
    settings: AppSettings,
    db_path: Path,
    *,
    user_id: int,
    request_id: int,
    kind: str,
    name: str,
    url: str | None,
    duration: str,
    source: dict[str, Any] | None,
    llm_reply: str,
    decision: dict[str, Any],
) -> tuple[str, str]:
    source = source or {}
    # 明确的用户 URL 优先于模型建议，避免模型把用户订阅悄悄导向别处。
    source_url = url or source.get("url")
    source_name = source.get("name") or name
    if not source_url:
        if kind == "wechat":
            # 公众号没有公开 RSS，需桥接后才能接入。
            return (
                "pending",
                "微信公众号没有公开 RSS，需要经 RSS 桥接服务接入（参考 docs/wechat-sources.md）。"
                "已记录你的请求，桥接配置完成后即为你生效。",
            )
        return (
            "pending",
            "网站或博客订阅需要提供可访问的网址（主页或 RSS/Atom 地址均可）。"
            "已记录你的请求；补充 URL 后我会自动发现它的订阅源。",
        )
    rejection = await _source_capacity_rejection(
        settings,
        db_path,
        user_id=user_id,
        source_url=source_url,
    )
    if rejection is not None:
        return "rejected", rejection
    resolved = await _resolve_source_url(settings, source_url)
    if resolved is None:
        return (
            "pending",
            f"暂时无法访问「{source_name}」的链接（可达性校验未通过）。"
            "已记录你的请求；请确认或更换为可访问的官网、RSS 或 Atom 地址后重新提交。",
        )
    resolved_url, detected_type = resolved
    if kind == "wechat" and detected_type == "html_news":
        return (
            "pending",
            f"「{source_name}」当前链接是普通网页，不是可解析的微信公众号 RSS/Atom 桥接源。"
            "已记录你的请求，配置桥接地址后即可接入。",
        )
    source_type = "wechat" if kind == "wechat" else detected_type
    now = datetime.now(UTC)
    expires_at = None
    if duration == "temp":
        expires_at = (now + timedelta(days=TEMP_SOURCE_DAYS)).isoformat()
    try:
        await localdb.upsert_user_source(
            db_path,
            user_id,
            request_id=request_id,
            name=source_name,
            url=resolved_url,
            source_type=source_type,
            language=source.get("language") or "zh",
            weight=None,
            expires_at=expires_at,
            max_active=settings.personal_sources_per_user,
            now_iso=now.isoformat(),
        )
    except localdb.SourceSubscriptionLimitError:
        return (
            "rejected",
            f"你当前最多可保留 {settings.personal_sources_per_user} 个具体信息源；"
            "请先在「我的订阅」中移除一个再添加。",
        )
    decision["source"] = {
        "name": source_name,
        "url": resolved_url,
        "source_type": source_type,
        "language": source.get("language") or "zh",
    }
    base = (llm_reply or f"已把「{source_name}」加入你的个人信息源。").strip()
    if base and not base.endswith(("。", "！", "？", ".", "!", "?")):
        base += "。"
    if duration == "temp":
        effect = f"未来 {TEMP_SOURCE_DAYS} 天内为你抓取，条目只出现在你的「我的专属内容」。"
    else:
        effect = "将从下一次每日运行起为你抓取，条目只出现在你的「我的专属内容」。"
    return "resolved", base + effect


def _raw_interest_text(name: str, note: str | None) -> str:
    parts: list[str] = []
    for value in (name, note):
        text = (value or "").strip()
        if text and text not in parts:
            parts.append(text)
    return "；".join(parts)[:MAX_INTEREST_RAW_TEXT]


def _build_interest_spec(
    *,
    kind: str,
    name: str,
    note: str | None,
    interest: Any,
    topic_ids: list[str],
) -> InterestSpec:
    """把模型字段与用户原话合并；明确负词与会议属性不会因模型遗漏而丢失。"""

    raw_text = _raw_interest_text(name, note)
    fallback_payload: dict[str, Any] = {"query": raw_text, "topic_ids": topic_ids}
    if kind == "conference":
        fallback_payload.update(
            {
                "academic": True,
                "venue": [name],
                "content_types": ["conference", "paper"],
            }
        )
    fallback = normalize_interest_payload(fallback_payload)
    parsed = normalize_interest_payload(interest)
    payload = parsed.model_dump(exclude={"query_hash"})

    if not payload["query"]:
        payload["query"] = fallback.query
    payload["exclude_terms"] = [*payload["exclude_terms"], *fallback.exclude_terms]
    payload["topic_ids"] = [*payload["topic_ids"], *fallback.topic_ids]
    if kind == "conference":
        if not payload["venue"]:
            payload["venue"] = fallback.venue
        if payload["academic"] is None:
            payload["academic"] = True
        if not payload["content_types"]:
            payload["content_types"] = fallback.content_types

    spec = normalize_interest_payload(payload)
    # Topic-only specs can rank existing candidates but cannot drive external
    # retrieval. Always retain a bounded textual query for a saved search.
    if not build_search_query(spec):
        spec = fallback
    return spec


async def _apply_watch_query(
    settings: AppSettings,
    db_path: Path,
    *,
    user_id: int,
    request_id: int | None,
    kind: str,
    name: str,
    note: str | None,
    spec: InterestSpec,
    topic_ids: list[str],
    duration: str,
) -> tuple[str, str]:
    now = datetime.now(UTC)
    options = dict(_load_topic_options(settings))  # id -> 展示名
    requested_topics = [*topic_ids, *spec.topic_ids]
    matched: list[str] = []
    for topic_id in requested_topics:
        if topic_id in options and topic_id not in matched:
            matched.append(topic_id)
        if len(matched) >= MAX_TOPIC_IDS:
            break
    expires_at = None
    if duration == "temp":
        expires_at = (now + timedelta(days=TEMP_SOURCE_DAYS)).isoformat()
    raw_text = _raw_interest_text(name, note)
    try:
        await localdb.upsert_user_interest_subscription(
            db_path,
            user_id,
            request_id=request_id,
            kind=kind,
            name=name,
            raw_text=raw_text,
            query=spec.model_dump(exclude={"query_hash"}),
            query_hash=spec.query_hash,
            topic_ids=matched,
            weight=1.0,
            expires_at=expires_at,
            max_active=settings.personal_queries_per_user,
            now_iso=now.isoformat(),
        )
    except localdb.InterestSubscriptionLimitError:
        return (
            "rejected",
            f"你当前最多可保留 {settings.personal_queries_per_user} 条持续检索；"
            "请先在「我的订阅」中移除一条再添加。",
        )

    reply = f"已为「{name}」建立持续检索，每日运行会搜索相关内容并纳入你的个人候选池。"
    if matched:
        names = "、".join(f"「{options[topic_id]}」" for topic_id in matched)
        reply += f"该检索已关联{names}主题，作为立即生效的显式兴趣。"
    if duration == "temp":
        reply += f"该检索将在未来 {TEMP_SOURCE_DAYS} 天内有效，之后自动到期。"
    else:
        reply += "该检索会持续生效，可随时从个人订阅中移除。"
    return "resolved", reply


async def _apply_watch_topic(
    settings: AppSettings,
    db_path: Path,
    *,
    user_id: int,
    topic_ids: list[str],
    duration: str,
) -> tuple[str, str]:
    """旧的内部调用兼容层；新请求统一走 :func:`_apply_watch_query`。"""

    name = "、".join(topic_ids) or "自定义主题"
    spec = _build_interest_spec(
        kind="topic", name=name, note=None, interest=None, topic_ids=topic_ids
    )
    return await _apply_watch_query(
        settings,
        db_path,
        user_id=user_id,
        request_id=None,
        kind="topic",
        name=name,
        note=None,
        spec=spec,
        topic_ids=topic_ids,
        duration=duration,
    )


# ---------------------------------------------------------------------------
# URL 可达性校验
# ---------------------------------------------------------------------------


async def _check_url(settings: AppSettings, url: str) -> bool:
    """向后兼容的布尔校验；实际接入还会返回发现后的 URL 与来源类型。"""

    return await _resolve_source_url(settings, url) is not None


async def _resolve_source_url(
    settings: AppSettings, url: str
) -> tuple[str, str] | None:
    """Resolve one user-supplied source within a bounded total time."""

    try:
        async with asyncio.timeout(SOURCE_CHECK_TOTAL_TIMEOUT):
            return await _resolve_source_url_unbounded(settings, url)
    except TimeoutError:
        logger.info(
            "source url check exceeded total deadline for %s",
            _url_log_label(url),
        )
        return None


async def _resolve_source_url_unbounded(
    settings: AppSettings, url: str
) -> tuple[str, str] | None:
    """识别 feed/HTML，并从 HTML 的 ``alternate`` link 自动发现 RSS/Atom。

    返回 ``(最终 URL, source_type)``。只有 feedparser 确认能解析的响应才会被
    标为 ``rss``；可读 HTML 在找不到有效 feed 时明确降级为 ``html_news``。
    """

    try:
        async with httpx.AsyncClient(
            timeout=SOURCE_CHECK_TIMEOUT,
            follow_redirects=False,
            trust_env=False,
            headers=DEFAULT_HTTP_HEADERS,
            # A forward proxy would resolve the target itself and bypass our
            # checked-IP pin. User-submitted sources therefore validate over a
            # direct connection; trusted configured sources may still proxy.
            proxy=None,
        ) as client:
            response = await get_public_http_url(client, url)
            if response.status_code >= 400:
                return None
            response_url = str(getattr(response, "url", "") or url)
            content_kind = _response_content_kind(response)
            if content_kind == "feed":
                return (
                    (response_url, "rss")
                    if _is_parseable_feed(response.content)
                    else None
                )
            if content_kind != "html":
                return None

            for candidate in _discover_alternate_feeds(response.content, response_url):
                try:
                    feed_response = await get_public_http_url(client, candidate)
                except (httpx.HTTPError, UnsafeUrlError) as exc:
                    logger.info(
                        "alternate feed check failed for %s: %s",
                        _url_log_label(candidate),
                        type(exc).__name__,
                    )
                    continue
                if feed_response.status_code >= 400:
                    continue
                if (
                    _response_content_kind(feed_response) == "feed"
                    and _is_parseable_feed(feed_response.content)
                ):
                    return str(getattr(feed_response, "url", "") or candidate), "rss"
            # A reachable homepage is not necessarily a usable news source.
            # Activate HTML mode only when the current parser can actually
            # recover at least one dated article; JS shells stay pending.
            extracted = parse_html_news_records(
                response.text,
                source_name="Source validation",
                source_url=response_url,
                since=datetime.now(UTC) - timedelta(days=366),
                limit=1,
            )
            return (response_url, "html_news") if extracted else None
    except (httpx.HTTPError, UnsafeUrlError) as exc:
        logger.info(
            "source url check failed for %s: %s",
            _url_log_label(url),
            type(exc).__name__,
        )
        return None


def _response_content_kind(response: httpx.Response) -> str | None:
    """根据响应头和正文区分 feed、HTML 与不可处理内容。"""

    content_type = (response.headers.get("content-type") or "").lower()
    head = response.content[:16_384].decode("utf-8", errors="ignore").lower()
    if "html" in content_type or any(
        token in head for token in ("<html", "<!doctype html")
    ):
        return "html"
    if any(token in content_type for token in ("xml", "rss", "atom")) or any(
        token in head for token in ("<rss", "<feed", "<rdf:rdf")
    ):
        return "feed"
    return None


def _is_parseable_feed(content: bytes) -> bool:
    """要求 feedparser 识别格式，且不存在让空 feed 无法解析的 XML 错误。"""

    try:
        parsed = feedparser.parse(content)
    except Exception as exc:  # noqa: BLE001 - 第三方解析器不能阻断请求流程
        logger.info("feed parsing failed: %s", type(exc).__name__)
        return False
    if not parsed.get("version"):
        return False
    # 某些真实 feed 会因单条内容的 HTML 小瑕疵置 bozo，但只要成功解析出条目
    # 仍可消费；空 feed 则必须是完整、合法的 XML。
    return not bool(parsed.get("bozo")) or bool(parsed.get("entries"))


class _AlternateFeedParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.casefold() != "link" or len(self.hrefs) >= MAX_ALTERNATE_FEEDS:
            return
        values = {key.casefold(): (value or "") for key, value in attrs}
        rels = {part.casefold() for part in values.get("rel", "").split()}
        media_type = values.get("type", "").casefold()
        title = values.get("title", "").casefold()
        if "alternate" not in rels:
            return
        if not any(token in media_type or token in title for token in ("rss", "atom")):
            return
        href = values.get("href", "").strip()
        if href:
            self.hrefs.append(href)


def _discover_alternate_feeds(content: bytes, base_url: str) -> list[str]:
    parser = _AlternateFeedParser()
    try:
        parser.feed(content[:512_000].decode("utf-8", errors="ignore"))
    except Exception as exc:  # noqa: BLE001 - 畸形 HTML 应安全降级到 html_news
        logger.info(
            "alternate feed discovery failed for %s: %s",
            _url_log_label(base_url),
            type(exc).__name__,
        )
        return []
    result: list[str] = []
    for href in parser.hrefs:
        candidate = urljoin(base_url, href)
        if candidate.startswith(("http://", "https://")) and candidate not in result:
            result.append(candidate)
    return result[:MAX_ALTERNATE_FEEDS]


def _looks_like_feed_or_html(response: httpx.Response) -> bool:
    """旧辅助函数保留给调用方；feed 必须真实可解析，HTML 必须可识别。"""

    kind = _response_content_kind(response)
    return kind == "html" or (kind == "feed" and _is_parseable_feed(response.content))
