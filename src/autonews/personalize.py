"""Feedback loop engine: personal profiles, ranking, and source health digest.

Signal grading follows PaperFlow: an explicit like is a strong signal (+1.0),
a click is a conservative weak signal (+0.3), and a dislike is a strong
negative signal (-1.0). Per-user topic weights evolve with an EMA
(``w <- (1-lambda)*w + lambda*signal_value``), crowd feedback is aggregated
into a per-source health digest for the developer (read-only, never fed back
into scoring), and a daily batch pass asks the LLM gateway for a short
human-readable profile statement.
"""

from __future__ import annotations

import logging
from math import sqrt
from pathlib import Path
from typing import Any

from autonews import localdb
from autonews.settings import AppSettings, build_openai_env

logger = logging.getLogger(__name__)

SIGNAL_VALUES = {"like": 1.0, "click": 0.3, "dislike": -1.0}
EMA_LAMBDA = localdb.FEEDBACK_EMA_LAMBDA
# blended = 0.6*total_score + 0.4*profile_score
GLOBAL_SCORE_WEIGHT = 0.6
PROFILE_SCORE_WEIGHT = 0.4
# 冷启动收缩：final = (M*total + n_user*blended) / (M + n_user)，n_user=0 时即全局分。
SHRINKAGE_M = 10
# 信源健康摘要的「证据充分」门槛：至少 3 个不同用户且该 source 累计
# ≥10 条 like/dislike，才在摘要中给出降权/好评提示。
HEALTH_MIN_USERS = 3
HEALTH_MIN_FEEDBACK = 10
WILSON_Z = 1.96
# 画像文本每积累 20 条新反馈刷新一次。
PROFILE_FEEDBACK_THRESHOLD = 20
PROFILE_RECENT_FEEDBACK_LIMIT = 20
PROFILE_LLM_TIMEOUT = 60.0
PROFILE_LLM_MAX_TOKENS = 4000


async def apply_feedback(
    db_path: Path,
    user_id: int,
    item_id: str,
    signal: str,
    *,
    on: bool = True,
    recompute: bool = False,
) -> None:
    """Update the affected profile, optionally replaying surviving feedback.

    ``on=False`` is not an algebraically reversible EMA operation: applying
    the opposite signal would leave a residual bias. Replaying the user's
    current rows also handles like/dislike replacement and deleted items
    consistently. Web/API callers pass ``recompute=True`` after mutating the
    feedback table. The default incremental mode remains for older internal
    callers that use this helper as a pure EMA primitive.
    """

    if recompute:
        await localdb.rebuild_user_topic_weights(
            db_path,
            user_id,
            ema_lambda=EMA_LAMBDA,
        )
        return
    signal_value = SIGNAL_VALUES[signal]
    topic_ids = await localdb.get_item_topic_ids(db_path, item_id)
    for topic_id in topic_ids:
        await localdb.apply_topic_weight(
            db_path,
            user_id,
            topic_id,
            signal_value,
            ema_lambda=EMA_LAMBDA,
            rollback=not on,
        )


def personal_score(
    total_score: float,
    topic_ids: list[str],
    weights: dict[str, float],
    n_user: int,
) -> float:
    """Blend global and profile scores with cold-start shrinkage.

    ``profile_score`` is the mean of the item's topic weights (missing topics
    count as 0). With no feedback yet the result equals the global score.
    """

    total = float(total_score or 0.0)
    profile = (
        sum(weights.get(topic_id, 0.0) for topic_id in topic_ids) / len(topic_ids)
        if topic_ids
        else 0.0
    )
    blended = GLOBAL_SCORE_WEIGHT * total + PROFILE_SCORE_WEIGHT * profile
    return (SHRINKAGE_M * total + n_user * blended) / (SHRINKAGE_M + n_user)


def rank_items_for_user(
    items: list[dict[str, Any]],
    weights: dict[str, float],
    n_user: int,
) -> list[dict[str, Any]]:
    """Re-rank edition items by personal score (desc), rank order as tie-break."""

    scored = [
        (
            personal_score(
                item.get("total_score") or 0.0,
                item.get("topic_ids") or [],
                weights,
                n_user,
            ),
            index,
            item,
        )
        for index, item in enumerate(items)
    ]
    scored.sort(key=lambda entry: (-entry[0], entry[1]))
    return [item for _, _, item in scored]


def wilson_lower_bound(likes: int, dislikes: int, *, z: float = WILSON_Z) -> float:
    """Wilson score lower bound of the positive ratio (likes vs. dislikes)."""

    n = likes + dislikes
    if n == 0:
        return 0.0
    positive = likes / n
    denominator = 1 + z * z / n
    centre = positive + z * z / (2 * n)
    margin = z * sqrt(positive * (1 - positive) / n + z * z / (4 * n * n))
    return (centre - margin) / denominator


async def build_source_health_digest(db_path: Path) -> list[dict[str, Any]]:
    """Aggregate crowd like/dislike per source into a developer-facing digest.

    摘要只读不写，不再回流打分；开发者据此人工调整 sources.yaml 的 weight。
    每项 ``{"source", "likes", "dislikes", "users", "wilson_lower"}``；
    证据充分（≥HEALTH_MIN_USERS 个用户且 ≥HEALTH_MIN_FEEDBACK 条反馈）的
    信源补一条中文 ``hint``：wilson_lower < 0.4 提示差评集中、> 0.75 提示
    口碑良好，门槛内两者之间或门槛外不给 hint。按 wilson_lower 升序、
    反馈总数降序排列，最可疑的信源排在最前。db 不可用时抛异常，由调用方兜。
    """

    digest: list[dict[str, Any]] = []
    for row in await localdb.aggregate_source_feedback(db_path):
        source = row["source"]
        if not source:
            continue
        likes = int(row["likes"] or 0)
        dislikes = int(row["dislikes"] or 0)
        users = int(row["users"] or 0)
        total = likes + dislikes
        wilson_lower = round(wilson_lower_bound(likes, dislikes), 4)
        entry: dict[str, Any] = {
            "source": source,
            "likes": likes,
            "dislikes": dislikes,
            "users": users,
            "wilson_lower": wilson_lower,
        }
        if users >= HEALTH_MIN_USERS and total >= HEALTH_MIN_FEEDBACK:
            if wilson_lower < 0.4:
                entry["hint"] = "差评集中，建议检查该信源或下调 sources.yaml 的 weight"
            elif wilson_lower > 0.75:
                entry["hint"] = "口碑良好，可考虑上调 sources.yaml 的 weight"
        digest.append(entry)
    digest.sort(key=lambda entry: (entry["wilson_lower"], -(entry["likes"] + entry["dislikes"])))
    return digest


_PROFILE_PROMPT = """下面是某用户最近对前沿资讯条目的反馈记录（👍 表示点赞，👎 表示点踩）。

请用 100–200 字简体中文概括该用户的内容偏好画像：关注哪些主题/方向、偏好什么类型的内容（研究/产品/观点/政策/行业）、回避什么。只输出画像正文，不要标题、列表或解释。

反馈记录：
{feedback_lines}"""


async def _generate_profile_text(
    settings: AppSettings, feedback_entries: list[dict[str, Any]]
) -> str | None:
    """Summarize recent non-click feedback into a short profile statement."""

    from openai import AsyncOpenAI

    openai_env = build_openai_env(settings)
    lines = []
    for entry in feedback_entries:
        mark = "👍" if entry["signal"] == "like" else "👎"
        topics = ",".join(entry.get("topic_ids") or []) or "未分类"
        lines.append(f"{mark} [{topics}] {entry.get('title') or entry['item_id']}")
    prompt = _PROFILE_PROMPT.format(feedback_lines="\n".join(lines))
    client = AsyncOpenAI(
        api_key=openai_env["OPENAI_API_KEY"],
        base_url=openai_env.get("OPENAI_BASE_URL"),
        timeout=PROFILE_LLM_TIMEOUT,
        max_retries=0,
    )
    try:
        response = await client.chat.completions.create(
            model=openai_env["OPENAI_MODEL"],
            messages=[{"role": "user", "content": prompt}],
            max_tokens=PROFILE_LLM_MAX_TOKENS,
        )
    finally:
        await client.close()
    content = response.choices[0].message.content if response.choices else None
    text = (content or "").strip()
    return text or None


async def maybe_update_profiles(settings: AppSettings, db_path: Path) -> None:
    """Refresh LLM profile statements for users with ≥20 new feedback events.

    Runs at the end of the daily pipeline as a background batch; any failure
    (including a missing gateway or no API key) is logged and skipped so the
    run itself is never blocked.
    """

    if not settings.openai_api_key:
        logger.info("profile refresh skipped: OPENAI_API_KEY not configured")
        return
    try:
        pending = await localdb.list_users_pending_profile(
            db_path, threshold=PROFILE_FEEDBACK_THRESHOLD
        )
    except Exception as exc:  # noqa: BLE001 - 维护任务不许中断主流程
        logger.warning(
            "profile refresh skipped, web db unavailable: %s", type(exc).__name__
        )
        return
    for user in pending:
        try:
            entries = await localdb.list_recent_feedback(
                db_path,
                user["id"],
                limit=PROFILE_RECENT_FEEDBACK_LIMIT,
                exclude_clicks=True,
            )
            if not entries:
                # 全是 click：没有可用语料，只推进游标避免反复重试。
                await localdb.update_user_profile(
                    db_path,
                    user["id"],
                    profile_text=user.get("profile_text") or "",
                    cursor=user["feedback_count"],
                )
                continue
            text = await _generate_profile_text(settings, entries)
            if text is None:
                logger.warning("profile refresh for user %s returned empty text", user["id"])
                continue
            await localdb.update_user_profile(
                db_path,
                user["id"],
                profile_text=text,
                cursor=user["feedback_count"],
            )
            logger.info(
                "profile refreshed for user %s (%d feedback)",
                user["id"],
                user["feedback_count"],
            )
        except Exception as exc:  # noqa: BLE001 - 单用户失败不影响其他用户
            logger.warning(
                "profile refresh failed for user %s: %s",
                user["id"],
                type(exc).__name__,
            )
