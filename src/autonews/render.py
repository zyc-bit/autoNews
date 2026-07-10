"""Markdown report rendering."""

from __future__ import annotations

from datetime import UTC, datetime

from autonews.models import CandidateItem, NewsRun


def _fmt_score(item: CandidateItem) -> str:
    return (
        f"总分 {item.score.total:.2f}（相关 {item.score.relevance:.2f} · "
        f"新颖 {item.score.novelty:.2f} · 可信 {item.score.credibility:.2f}）"
    )


def _fmt_authors(item: CandidateItem) -> str:
    if not item.authors:
        return "作者未知"
    if len(item.authors) <= 3:
        return ", ".join(item.authors)
    return f"{', '.join(item.authors[:3])} 等"


def _fmt_category(item: CandidateItem) -> str:
    tags = []
    if item.category:
        tags.append(item.category)
    if item.analysis_confidence:
        tags.append(f"证据置信度：{item.analysis_confidence}")
    return " · ".join(tags)


def render_report(
    *,
    generated_at: datetime,
    since: str,
    items: list[CandidateItem],
    topic_names: dict[str, str],
    dry_run: bool,
    metadata: dict[str, object] | None = None,
    brief_zh: str = "",
) -> str:
    date = generated_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        f"# 每日前沿速递 - {generated_at.astimezone(UTC).date().isoformat()}",
        "",
        f"生成时间：{date}",
        f"数据窗口：近 {since}",
        f"模式：{'dry-run 样例' if dry_run else '正式'}",
        "",
    ]
    if brief_zh.strip():
        lines.extend(["## 今日导读", "", brief_zh.strip(), ""])
    lines.extend(["## 今日精选", ""])
    if not items:
        lines.extend(
            [
                "本窗口内没有条目跨过配置的阈值。",
                "",
            ]
        )
    for index, item in enumerate(items, start=1):
        # 历史数据可能包含已下线的主题；只渲染当前配置中的主题。
        topics = ", ".join(
            topic_names[topic_id] for topic_id in item.topic_ids if topic_id in topic_names
        )
        title = item.title_zh or item.title
        summary = item.summary_zh or item.summary
        lines.append(f"### {index}. [{title}]({item.url})")
        lines.append("")
        category = _fmt_category(item)
        if category:
            lines.append(f"- 分类：{category}")
        lines.extend(
            [
                f"- 来源：{item.source}（{item.source_type}）",
                f"- 发表：{item.published_at.astimezone(UTC).date().isoformat()}",
                f"- 作者：{_fmt_authors(item)}",
                f"- 主题：{topics or '未分类'}",
                f"- 评分：{_fmt_score(item)}",
                "",
            ]
        )
        if item.title_zh and item.title_zh != item.title:
            lines.extend([f"原题：{item.title}", ""])
        if summary:
            lines.extend([summary.strip(), ""])
        if item.key_points:
            lines.extend(["要点：", *[f"- {point}" for point in item.key_points], ""])
        if item.body_zh:
            lines.extend(["#### 深度解读", "", item.body_zh.strip(), ""])
        if item.reasons:
            lines.extend(["入选理由：", *[f"- {reason}" for reason in item.reasons], ""])
        if item.evidence_urls:
            lines.extend(["证据链接：", *[f"- {url}" for url in item.evidence_urls], ""])
        if item.risk_flags:
            lines.extend(["风险提示：", *[f"- {flag}" for flag in item.risk_flags], ""])
    lines.extend(
        [
            "## 方法说明",
            "",
            "- 信源来自学术 API、Hugging Face Daily Papers、官方博客与中文科技媒体/公众号（经 RSS 桥接）。",
            "- 候选经关键词软预筛后，由 triage/cluster/analyst/writer/reviewer/editor 多智能体管线做语义筛选、跨源去重、精读、深度解读与事实核查。",
            "- 深度解读基于抓取的原文全文做 grounding，并经审校智能体核对，降低臆造。",
            "- 通过 SQLite 历史记录降低跨轮次的重复推送。",
            "",
        ]
    )
    if metadata:
        lines.extend(["## 运行元数据", ""])
        for key, value in sorted(metadata.items()):
            if key == "brief_zh":
                continue  # 已作为「今日导读」展示，footer 不再重复
            lines.append(f"- {key}: {value}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def rerender_run(run: NewsRun, topic_names: dict[str, str]) -> NewsRun:
    run.markdown = render_report(
        generated_at=run.generated_at,
        since=run.since,
        items=run.items,
        topic_names=topic_names,
        dry_run=run.dry_run,
        metadata=run.metadata,
        brief_zh=run.brief_zh,
    )
    return run
