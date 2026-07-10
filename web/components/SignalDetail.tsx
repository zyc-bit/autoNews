"use client";

import { useEffect, useRef, useState } from "react";
import type { ItemView } from "@/lib/types";
import { formatDate } from "@/lib/format";
import { getTitleDisplay } from "@/lib/title";
import { getTopicLabel } from "@/lib/topics";
import { safeHttpUrl } from "@/lib/url";
import Markdown from "./Markdown";
import DataError from "./DataError";

/** 分类 → 徽章配色：浅底 + 分类色文字；深色主题下背景略深（/15）以维持对比度。六类色相与列表组 SignalRow 的 CATEGORY_DOT 对齐。 */
const CATEGORY_BADGE: Record<string, string> = {
  研究: "bg-cat-research/10 text-cat-research dark:bg-cat-research/15",
  产品: "bg-cat-product/10 text-cat-product dark:bg-cat-product/15",
  观点: "bg-cat-opinion/10 text-cat-opinion dark:bg-cat-opinion/15",
  政策: "bg-cat-policy/10 text-cat-policy dark:bg-cat-policy/15",
  行业: "bg-cat-industry/10 text-cat-industry dark:bg-cat-industry/15",
};
const CATEGORY_BADGE_DEFAULT = "bg-cat-neutral/10 text-cat-neutral dark:bg-cat-neutral/15";

/** item 可能只含列表轻量字段（详情请求还在路上，bodyLoading=true），全字段到位后自动补全。 */
export default function SignalDetail({
  item,
  bodyLoading = false,
  starred = false,
  onToggleStar,
  bodyError,
  onRetry,
}: {
  item: ItemView | null;
  bodyLoading?: boolean;
  starred?: boolean;
  onToggleStar?: () => void;
  bodyError?: string | null;
  onRetry?: () => void;
}) {
  const [lang, setLang] = useState<"zh" | "en">("zh");
  const scrollRef = useRef<HTMLElement>(null);

  // 切换条目时回到顶部（否则缓存命中的条目会停留在上一条的滚动位置）。
  useEffect(() => {
    scrollRef.current?.scrollTo(0, 0);
  }, [item?.id]);

  if (!item) {
    return (
      <div className="hidden flex-[2] items-center justify-center p-10 text-sm text-ink-3 md:flex">
        从左侧选择一条信号查看详情
      </div>
    );
  }

  const isZh = lang === "zh";
  const title = getTitleDisplay(item);
  const detailTitle = isZh ? title.primary : item.title;
  const body = isZh ? item.body_zh : null;
  const summary = isZh ? item.summary_zh || item.summary : item.summary;
  const topics = (item.topic_ids ?? [])
    .map(getTopicLabel)
    .filter((topic): topic is string => topic !== undefined);
  const evidence = (item.evidence_urls ?? [])
    .map(safeHttpUrl)
    .filter((url): url is string => url !== null);
  // 历史条目可能保留已下线主题的打分理由；与主题标签一样只展示当前目录中的主题。
  const reasons = (item.reasons ?? []).filter((reason) => {
    const topicId = /^([a-z0-9_]+):/i.exec(reason)?.[1];
    return topicId === undefined || getTopicLabel(topicId) !== undefined;
  });
  const authors = item.authors ?? [];
  const score = item.total_score ?? item.score?.total ?? null;
  const hasEn = Boolean(item.title || item.summary);
  const originalUrl = safeHttpUrl(item.url);

  return (
    <article ref={scrollRef} className="w-full overflow-y-auto p-6 md:h-full md:flex-[2] md:p-10">
      <div className="mx-auto max-w-[46rem]">
        {/* meta 头部：分类徽章 + 来源 + 日期 + 置信度迷你条一行；动作按钮右对齐 */}
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2 text-xs text-ink-2">
          {item.category && (
            <span
              className={`rounded-md px-2 py-0.5 text-xs font-medium ${
                CATEGORY_BADGE[item.category] ?? CATEGORY_BADGE_DEFAULT
              }`}
            >
              {item.category}
            </span>
          )}
          {item.source && <span className="text-ink-2">{item.source}</span>}
          {item.published_at && <span className="text-ink-3">· {formatDate(item.published_at)}</span>}
          {score != null && (
            <span
              className="flex items-center gap-1.5 text-ink-3"
              title="综合评分（0–1）：相关性 / 新颖性 / 可信度 / 影响力加权"
            >
              <span className="h-1.5 w-12 overflow-hidden rounded-full bg-surface-2">
                <span
                  className="block h-full rounded-full bg-brand"
                  style={{ width: `${Math.min(100, Math.max(0, score * 100))}%` }}
                />
              </span>
              <span className="tabular-nums">{score.toFixed(2)}</span>
            </span>
          )}
          <span className="ml-auto flex shrink-0 items-center gap-1.5">
            {onToggleStar && (
              <button
                onClick={onToggleStar}
                aria-pressed={starred}
                className={`rounded-md border px-2.5 py-1 text-xs transition-colors duration-150 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand ${
                  starred
                    ? "border-amber-300 bg-amber-50 text-amber-600 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-400"
                    : "border-line text-ink-2 hover:bg-surface-2 hover:text-ink"
                }`}
              >
                {starred ? "★ 已收藏" : "☆ 收藏"}
              </button>
            )}
            {hasEn && (
              <button
                onClick={() => setLang(isZh ? "en" : "zh")}
                className="rounded-md border border-line px-2.5 py-1 text-xs text-ink-2 transition-colors duration-150 hover:bg-surface-2 hover:text-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
              >
                {isZh ? "看英文原始摘要" : "看中文解读"}
              </button>
            )}
          </span>
        </div>

        <h1 className="mt-4 text-2xl font-semibold leading-tight tracking-tight text-ink md:text-3xl">
          {detailTitle}
        </h1>
        {isZh && title.original && (
          <p className="mt-2 text-lg font-normal leading-snug text-ink-2">原题：{title.original}</p>
        )}
        {!isZh && title.primary && title.primary !== item.title && (
          <p className="mt-2 text-sm leading-6 text-ink-3">中文标题：{title.primary}</p>
        )}

        {(authors.length > 0 || topics.length > 0) && (
          <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-xs text-ink-3">
            {authors.length > 0 && (
              <span>
                {authors.slice(0, 6).join("、")}
                {authors.length > 6 ? " 等" : ""}
              </span>
            )}
            {topics.length > 0 && (
              <span className="flex flex-wrap gap-1.5">
                {topics.map((t) => (
                  <span key={t} className="rounded-md bg-surface-2 px-1.5 py-0.5 text-xs text-ink-2">
                    #{t}
                  </span>
                ))}
              </span>
            )}
          </div>
        )}

        <hr className="my-5 border-line" />

        {bodyError && <DataError message={bodyError} onRetry={onRetry} compact />}

        {isZh && body ? (
          <Markdown>{body}</Markdown>
        ) : summary ? (
          <p className="text-ink leading-[1.75]">{summary}</p>
        ) : bodyLoading ? (
          <p className="text-sm text-ink-3">正文加载中…</p>
        ) : (
          <p className="text-sm text-ink-3">暂无正文。</p>
        )}

        {isZh && !body && summary && !bodyLoading && (
          <p className="mt-3 text-xs text-ink-3">
            （这条深度解读未通过生成或事实核查，暂时只显示摘要）
          </p>
        )}

        {reasons.length > 0 && (
          <section className="mt-8 rounded-lg border border-line bg-surface-2/40 p-3">
            <h2 className="mb-2 text-[11px] font-medium uppercase tracking-wide text-ink-3">
              入选理由
            </h2>
            <ul className="list-disc space-y-1 pl-5 text-xs text-ink-3">
              {reasons.map((r, i) => (
                <li key={i}>{r}</li>
              ))}
            </ul>
          </section>
        )}

        {evidence.length > 0 && (
          <section className="mt-6">
            <h2 className="mb-2 text-xs font-medium uppercase tracking-wide text-ink-3">溯源</h2>
            <ul className="space-y-1 text-sm">
              {evidence.map((safeUrl, i) => (
                <li key={safeUrl}>
                  <a
                    href={safeUrl}
                    target="_blank"
                    rel="noreferrer"
                    className="break-all text-brand-ink underline underline-offset-4 decoration-line-2 transition-colors duration-150 hover:decoration-brand"
                  >
                    [{i + 1}] {safeUrl}
                  </a>
                </li>
              ))}
            </ul>
          </section>
        )}

        {originalUrl && (
          <div className="mt-8">
            <a
              href={originalUrl}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center rounded-lg bg-brand px-4 py-2 text-sm font-medium text-canvas transition-colors duration-150 hover:bg-brand-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
            >
              阅读原文 →
            </a>
          </div>
        )}
      </div>
    </article>
  );
}
