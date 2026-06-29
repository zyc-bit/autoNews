"use client";

import { useState } from "react";
import type { Item } from "@/lib/types";
import { formatDate } from "@/lib/format";

export default function SignalDetail({ item }: { item: Item | null }) {
  const [lang, setLang] = useState<"zh" | "en">("zh");

  if (!item) {
    return (
      <div className="hidden flex-1 items-center justify-center p-10 text-sm text-slate-400 md:flex">
        从左侧选择一条信号查看详情
      </div>
    );
  }

  const title = lang === "zh" ? item.title_zh || item.title : item.title;
  const summary = lang === "zh" ? item.summary_zh || item.summary : item.summary;
  const topics = item.topic_ids ?? [];
  const evidence = item.evidence_urls ?? [];
  const reasons = item.reasons ?? [];
  const score = item.total_score ?? item.score?.total ?? null;
  const hasEn = Boolean(item.title || item.summary);

  return (
    <article className="w-full overflow-y-auto p-6 md:h-full md:flex-1 md:p-10">
      <div className="mx-auto max-w-2xl space-y-5">
        <div className="flex items-start justify-between gap-4">
          <h1 className="text-xl font-bold leading-snug">{title}</h1>
          {hasEn && (
            <button
              onClick={() => setLang(lang === "zh" ? "en" : "zh")}
              className="shrink-0 rounded-md border border-slate-200 px-2 py-1 text-xs text-slate-500 hover:bg-slate-50 dark:border-slate-700 dark:hover:bg-slate-800"
            >
              {lang === "zh" ? "EN" : "中"}
            </button>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
          {item.category && (
            <span className="rounded bg-slate-100 px-2 py-0.5 dark:bg-slate-800">{item.category}</span>
          )}
          {item.source && <span>{item.source}</span>}
          {item.published_at && <span>· {formatDate(item.published_at)}</span>}
          {score != null && (
            <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300">
              {score.toFixed(1)}
            </span>
          )}
        </div>

        {topics.length > 0 && (
          <div className="flex flex-wrap gap-1.5">
            {topics.map((t) => (
              <span
                key={t}
                className="rounded-full bg-blue-50 px-2 py-0.5 text-xs text-blue-700 dark:bg-blue-950 dark:text-blue-300"
              >
                #{t}
              </span>
            ))}
          </div>
        )}

        {summary && (
          <p className="text-sm leading-relaxed text-slate-700 dark:text-slate-200">{summary}</p>
        )}

        {reasons.length > 0 && (
          <div>
            <h2 className="mb-1 text-xs font-medium uppercase tracking-wide text-slate-400">入选理由</h2>
            <ul className="list-disc space-y-1 pl-5 text-sm text-slate-600 dark:text-slate-300">
              {reasons.map((r, i) => (
                <li key={i}>{r}</li>
              ))}
            </ul>
          </div>
        )}

        {evidence.length > 0 && (
          <div>
            <h2 className="mb-1 text-xs font-medium uppercase tracking-wide text-slate-400">溯源</h2>
            <ul className="space-y-1 text-sm">
              {evidence.map((u, i) => (
                <li key={u}>
                  <a
                    href={u}
                    target="_blank"
                    rel="noreferrer"
                    className="break-all text-blue-600 hover:underline"
                  >
                    [{i + 1}] {u}
                  </a>
                </li>
              ))}
            </ul>
          </div>
        )}

        <div className="pt-2">
          <a
            href={item.url}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center rounded-lg bg-slate-900 px-4 py-2 text-sm text-white hover:opacity-90 dark:bg-slate-100 dark:text-slate-900"
          >
            阅读原文 →
          </a>
        </div>
      </div>
    </article>
  );
}
