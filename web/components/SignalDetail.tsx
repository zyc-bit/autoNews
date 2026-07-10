"use client";

import { useEffect, useRef, useState } from "react";
import type { ItemView } from "@/lib/types";
import { formatDate } from "@/lib/format";
import { getTitleDisplay } from "@/lib/title";
import { safeHttpUrl } from "@/lib/url";
import Markdown from "./Markdown";
import DataError from "./DataError";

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
      <div className="hidden flex-[2] items-center justify-center p-10 text-sm text-slate-400 md:flex">
        从左侧选择一条信号查看详情
      </div>
    );
  }

  const isZh = lang === "zh";
  const title = getTitleDisplay(item);
  const detailTitle = isZh ? title.primary : item.title;
  const body = isZh ? item.body_zh : null;
  const summary = isZh ? item.summary_zh || item.summary : item.summary;
  const topics = item.topic_ids ?? [];
  const evidence = (item.evidence_urls ?? [])
    .map(safeHttpUrl)
    .filter((url): url is string => url !== null);
  const reasons = item.reasons ?? [];
  const authors = item.authors ?? [];
  const score = item.total_score ?? item.score?.total ?? null;
  const hasEn = Boolean(item.title || item.summary);
  const originalUrl = safeHttpUrl(item.url);

  return (
    <article ref={scrollRef} className="w-full overflow-y-auto p-6 md:h-full md:flex-[2] md:p-10">
      <div className="mx-auto max-w-3xl">
        <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
          {item.category && (
            <span className="rounded bg-slate-100 px-2 py-0.5 dark:bg-slate-800">{item.category}</span>
          )}
          {item.source && <span>{item.source}</span>}
          {item.published_at && <span>· {formatDate(item.published_at)}</span>}
          {score != null && (
            <span
              className="flex items-center gap-1.5"
              title="综合评分（0–1）：相关性 / 新颖性 / 可信度 / 影响力加权"
            >
              <span className="h-1.5 w-12 overflow-hidden rounded-full bg-slate-200 dark:bg-slate-700">
                <span
                  className="block h-full rounded-full bg-indigo-500"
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
                className={`rounded-md border px-2 py-1 text-xs transition-colors ${
                  starred
                    ? "border-amber-300 bg-amber-50 text-amber-600 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-400"
                    : "border-slate-200 text-slate-500 hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800"
                }`}
              >
                {starred ? "★ 已收藏" : "☆ 收藏"}
              </button>
            )}
            {hasEn && (
              <button
                onClick={() => setLang(isZh ? "en" : "zh")}
                className="rounded-md border border-slate-200 px-2 py-1 text-xs text-slate-500 hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800"
              >
                {isZh ? "看英文原始摘要" : "看中文解读"}
              </button>
            )}
          </span>
        </div>

        <h1 className="mt-3 text-2xl font-bold leading-tight text-slate-900 dark:text-slate-50">
          {detailTitle}
        </h1>
        {isZh && title.original && (
          <p className="mt-2 text-2xl font-bold leading-tight text-slate-500 dark:text-slate-400">
            原题：{title.original}
          </p>
        )}
        {!isZh && title.primary && title.primary !== item.title && (
          <p className="mt-2 text-sm leading-6 text-slate-500 dark:text-slate-400">
            中文标题：{title.primary}
          </p>
        )}

        {(authors.length > 0 || topics.length > 0) && (
          <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-400">
            {authors.length > 0 && (
              <span>
                {authors.slice(0, 6).join("、")}
                {authors.length > 6 ? " 等" : ""}
              </span>
            )}
            {topics.map((t) => (
              <span key={t} className="text-indigo-500 dark:text-indigo-400">
                #{t}
              </span>
            ))}
          </div>
        )}

        <hr className="my-5 border-slate-100 dark:border-slate-800" />

        {bodyError && <DataError message={bodyError} onRetry={onRetry} compact />}

        {isZh && body ? (
          <Markdown>{body}</Markdown>
        ) : summary ? (
          <div className="prose prose-slate max-w-none dark:prose-invert">
            <p>{summary}</p>
          </div>
        ) : bodyLoading ? (
          <p className="text-sm text-slate-400">正文加载中…</p>
        ) : (
          <p className="text-sm text-slate-400">暂无正文。</p>
        )}

        {isZh && !body && summary && !bodyLoading && (
          <p className="mt-3 text-xs text-slate-400">
            （这条深度解读未通过生成或事实核查，暂时只显示摘要）
          </p>
        )}

        {reasons.length > 0 && (
          <section className="mt-8">
            <h2 className="mb-2 text-xs font-medium uppercase tracking-wide text-slate-400">
              入选理由
            </h2>
            <ul className="list-disc space-y-1 pl-5 text-sm text-slate-600 dark:text-slate-300">
              {reasons.map((r, i) => (
                <li key={i}>{r}</li>
              ))}
            </ul>
          </section>
        )}

        {evidence.length > 0 && (
          <section className="mt-6">
            <h2 className="mb-2 text-xs font-medium uppercase tracking-wide text-slate-400">
              溯源
            </h2>
            <ul className="space-y-1 text-sm">
              {evidence.map((safeUrl, i) => (
                <li key={safeUrl}>
                  <a
                    href={safeUrl}
                    target="_blank"
                    rel="noreferrer"
                    className="break-all text-indigo-600 hover:underline dark:text-indigo-400"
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
              className="inline-flex items-center rounded-lg bg-indigo-600 px-4 py-2 text-sm text-white transition-colors hover:bg-indigo-500 dark:bg-indigo-500 dark:hover:bg-indigo-400"
            >
              阅读原文 →
            </a>
          </div>
        )}
      </div>
    </article>
  );
}
