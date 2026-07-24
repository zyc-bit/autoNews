"""订阅请求处理 agent：分析用户订阅意图并激活个人信息源或提升主题权重。

用户提交订阅请求后，本模块同步完成处理（web 端会等待返回的 reply）：
LLM 把请求路由为 add_source / watch_topic / unsupported 三种意图；
add_source 先做一次 URL 可达性校验再落库个人信息源，watch_topic 对命中的
主题做一次性正向 EMA 前推。任何 LLM / 网络 / 解析失败都退化为确定性兜底，
分析阶段之后绝不向调用方抛异常。
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import orjson

from autonews import localdb, personalize
from autonews.settings import AppSettings, build_openai_env
from autonews.topics import load_topics

logger = logging.getLogger(__name__)

LLM_TIMEOUT = 60.0
LLM_MAX_TOKENS = 2000
SOURCE_CHECK_TIMEOUT = 20.0
# 临时订阅的有效期（天）
TEMP_SOURCE_DAYS = 7
# watch_topic 一次性前推的 EMA 步数、单次最多匹配主题数
TOPIC_BOOST_STEPS = 3
MAX_TOPIC_IDS = 2

_SOURCE_TYPES = {"rss", "wechat", "html_news"}
_LANGUAGES = {"zh", "en"}

_FALLBACK_REPLY = "智能分析暂时不可用，我先按请求类型直接处理；如有偏差可以补充说明后重新提交。"
_GENERIC_PENDING_REPLY = "已收到你的订阅请求，稍后会处理。"
_UNSUPPORTED_REPLY = (
    "抱歉，这个请求暂时无法支持。目前可以订阅具体网站/RSS、微信公众号，"
    "或描述想关注的主题方向，欢迎换一种方式再试。"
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
    try:
        decision = await _analyze_request(settings, kind=kind, name=name, url=url, note=note)
        status, reply = await _apply_decision(
            settings,
            db_path,
            user_id=user_id,
            request_id=row["id"],
            name=name,
            url=url,
            duration=duration,
            decision=decision,
        )
    except Exception as exc:  # noqa: BLE001 - 同步接口不许把异常抛给 web 端
        logger.warning("source request %s handling failed: %s", row["id"], exc)
        decision = {"intent": None, "source": None, "topic_ids": []}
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
        return _fallback_decision(kind=kind, name=name, url=url)
    try:
        raw = await _call_llm(settings, kind=kind, name=name, url=url, note=note)
        decision = _parse_decision(raw) if raw else None
    except Exception as exc:  # noqa: BLE001 - LLM 网关不可用不阻塞订阅
        logger.warning("source request analysis failed, fallback routing: %s", exc)
        decision = None
    if decision is None:
        return _fallback_decision(kind=kind, name=name, url=url)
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

可选主题列表（仅供 watch_topic 意图选择）：
{topics_lines}

路由规则：
- 请求类型为 site/wechat，或任何带具体 URL 的请求 → intent 为 "add_source"；wechat 无 URL 时 source.url 填 null。
- 请求类型为 conference/topic/other，属于方向性关注且没有具体站点 URL → intent 为 "watch_topic"；topic_ids 从上面的主题列表中选最相关的，最多 2 个，选不出来就给空列表。
- 请求明显与前沿资讯无关或无法满足 → intent 为 "unsupported"，礼貌说明原因。

只输出 JSON，不要输出任何其他内容：
{{"intent": "add_source" | "watch_topic" | "unsupported",
  "source": {{"name": "...", "url": "... 或 null", "source_type": "rss" | "wechat" | "html_news", "language": "zh" | "en"}} 或 null,
  "topic_ids": ["..."],
  "reply": "给用户的 2-4 句中文回复"}}"""


def _parse_decision(text: str) -> dict[str, Any] | None:
    """从 LLM 输出提取意图 JSON 并做字段白名单归一化；不合法返回 None。"""

    payload = _try_parse_json(text)
    if payload is None:
        return None
    intent = payload.get("intent")
    if intent not in ("add_source", "watch_topic", "unsupported"):
        return None
    return {
        "intent": intent,
        "source": _normalize_source(payload.get("source")),
        "topic_ids": _normalize_topic_ids(payload.get("topic_ids")),
        "reply": str(payload.get("reply") or "").strip(),
    }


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


def _fallback_decision(*, kind: str, name: str, url: str | None) -> dict[str, Any]:
    """LLM 不可用时的确定性路由：有 URL 或站点/公众号类即 add_source。"""

    intent = "add_source" if (url or kind in ("wechat", "site")) else "watch_topic"
    source = None
    if intent == "add_source":
        source = {
            "name": name,
            "url": url,
            "source_type": "wechat" if kind == "wechat" else "rss",
            "language": "zh",
        }
    return {"intent": intent, "source": source, "topic_ids": [], "reply": _FALLBACK_REPLY}


def _load_topic_options(settings: AppSettings) -> list[tuple[str, str]]:
    """可用主题的 (id, 展示名) 列表；配置异常时为空列表。"""

    try:
        topics = load_topics(settings.topics_path).topics
    except Exception as exc:  # noqa: BLE001 - 主题配置缺失不阻塞订阅流程
        logger.warning("topics unavailable for source request: %s", exc)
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
    name: str,
    url: str | None,
    duration: str,
    decision: dict[str, Any],
) -> tuple[str, str]:
    """按意图执行落库动作，返回 (status, reply)。"""

    intent = decision["intent"]
    llm_reply = decision.get("reply") or ""
    if intent == "add_source":
        return await _apply_add_source(
            settings,
            db_path,
            user_id=user_id,
            request_id=request_id,
            name=name,
            url=url,
            duration=duration,
            source=decision.get("source"),
            llm_reply=llm_reply,
        )
    if intent == "watch_topic":
        return await _apply_watch_topic(
            settings,
            db_path,
            user_id=user_id,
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
    name: str,
    url: str | None,
    duration: str,
    source: dict[str, Any] | None,
    llm_reply: str,
) -> tuple[str, str]:
    source = source or {}
    source_url = source.get("url") or url
    source_name = source.get("name") or name
    if not source_url:
        # 公众号没有公开 RSS，需桥接后才能接入
        return (
            "pending",
            "微信公众号没有公开 RSS，需要经 RSS 桥接服务接入（参考 docs/wechat-sources.md）。"
            "已记录你的请求，桥接配置完成后即为你生效。",
        )
    if not await _check_url(settings, source_url):
        return (
            "pending",
            f"暂时无法访问「{source_name}」的链接（可达性校验未通过）。"
            "已记录你的请求，稍后会重试检查，确认可用后为你开通。",
        )
    expires_at = None
    if duration == "temp":
        expires_at = (datetime.now(UTC) + timedelta(days=TEMP_SOURCE_DAYS)).isoformat()
    await localdb.upsert_user_source(
        db_path,
        user_id,
        request_id=request_id,
        name=source_name,
        url=source_url,
        source_type=source.get("source_type") or "rss",
        language=source.get("language") or "zh",
        weight=None,
        expires_at=expires_at,
    )
    base = (llm_reply or f"已把「{source_name}」加入你的个人信息源。").strip()
    if base and not base.endswith(("。", "！", "？", ".", "!", "?")):
        base += "。"
    if duration == "temp":
        effect = f"未来 {TEMP_SOURCE_DAYS} 天内为你抓取，条目只出现在你的「为我推荐」。"
    else:
        effect = "将从下一次每日运行起为你抓取，条目只出现在你的「为我推荐」。"
    return "resolved", base + effect


async def _apply_watch_topic(
    settings: AppSettings,
    db_path: Path,
    *,
    user_id: int,
    topic_ids: list[str],
    duration: str,
) -> tuple[str, str]:
    options = dict(_load_topic_options(settings))  # id -> 展示名
    matched = [topic_id for topic_id in topic_ids if topic_id in options][:MAX_TOPIC_IDS]
    if not matched:
        return (
            "pending",
            "暂时没有与你描述相匹配的主题。已记录你的请求，开发者评估后会考虑新增相应主题。",
        )
    for topic_id in matched:
        for _ in range(TOPIC_BOOST_STEPS):
            await localdb.apply_topic_weight(
                db_path, user_id, topic_id, 1.0, ema_lambda=personalize.EMA_LAMBDA
            )
    names = "、".join(f"「{options[topic_id]}」" for topic_id in matched)
    reply = f"已提升{names}主题的推荐权重，「为我推荐」会更多出现相关内容。"
    if duration == "temp":
        reply += "这是一次临时倾斜，会随后续反馈自然调整。"
    return "resolved", reply


# ---------------------------------------------------------------------------
# URL 可达性校验
# ---------------------------------------------------------------------------


async def _check_url(settings: AppSettings, url: str) -> bool:
    """GET 校验 URL 可达（status < 400）且内容像 feed 或 HTML 页面。"""

    try:
        async with httpx.AsyncClient(
            timeout=SOURCE_CHECK_TIMEOUT,
            follow_redirects=True,
            trust_env=False,
            proxy=settings.http_proxy,
        ) as client:
            response = await client.get(url)
    except httpx.HTTPError as exc:
        logger.info("source url check failed for %s: %s", url, exc)
        return False
    if response.status_code >= 400:
        return False
    return _looks_like_feed_or_html(response)


def _looks_like_feed_or_html(response: httpx.Response) -> bool:
    """content-type 或正文头部含 xml/rss/atom/html 特征即视为可抓取内容。"""

    content_type = (response.headers.get("content-type") or "").lower()
    if any(token in content_type for token in ("xml", "rss", "atom", "html")):
        return True
    head = response.content[:4096].decode("utf-8", errors="ignore").lower()
    return any(
        token in head
        for token in ("<rss", "<feed", "<atom", "<?xml", "<html", "<!doctype html")
    )
