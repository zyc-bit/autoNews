"use client";

import { useEffect, useState } from "react";
import type { BriefRun, ItemSummary } from "@/lib/types";
import { formatDate, formatDateTime } from "@/lib/format";
import { cleanBriefMarkdown, splitBriefOverview } from "@/lib/brief";
import {
  DataQueryError,
  getBriefPicks,
  normalizeQueryError,
  queryErrorMessage,
} from "@/lib/queries";
import { getTitleDisplay } from "@/lib/title";
import { safeHttpUrl } from "@/lib/url";
import Markdown from "./Markdown";

/** 分类 → 徽章配色，与 SignalDetail 的映射保持一致（未抽共享文件，按约定各组件自持一份）。 */
const CATEGORY_BADGE: Record<string, string> = {
  研究: "bg-cat-research/10 text-cat-research dark:bg-cat-research/15",
  产品: "bg-cat-product/10 text-cat-product dark:bg-cat-product/15",
  观点: "bg-cat-opinion/10 text-cat-opinion dark:bg-cat-opinion/15",
  政策: "bg-cat-policy/10 text-cat-policy dark:bg-cat-policy/15",
  行业: "bg-cat-industry/10 text-cat-industry dark:bg-cat-industry/15",
};
const CATEGORY_BADGE_DEFAULT = "bg-cat-neutral/10 text-cat-neutral dark:bg-cat-neutral/15";

// 模块级缓存：同一个 report_date 的「今日精选」列表只查一次；移动端「返回列表」之类的
// 交互会反复卸载/挂载这个组件，缓存能避免重复请求同一天的内容。
const picksCache = new Map<string, ItemSummary[]>();

/** 精选条目卡片内部内容（标题/分类/来源/评分/摘要行），button 与外链 <a> 两种壳共用。 */
function PickCardBody({ item }: { item: ItemSummary }) {
  const title = getTitleDisplay(item);
  return (
    <>
      <span className="flex items-center gap-2 text-xs text-ink-3">
        {item.category && (
          <span
            className={`rounded-md px-1.5 py-0.5 text-[11px] font-medium ${
              CATEGORY_BADGE[item.category] ?? CATEGORY_BADGE_DEFAULT
            }`}
          >
            {item.category}
          </span>
        )}
        {item.source && <span className="truncate">{item.source}</span>}
        {item.total_score != null && (
          <span className="ml-auto shrink-0 tabular-nums">{item.total_score.toFixed(2)}</span>
        )}
      </span>
      <span className="mt-1 block text-sm font-medium leading-snug text-ink">{title.primary}</span>
      {item.summary_zh && (
        <span className="mt-1 block line-clamp-2 text-sm leading-snug text-ink-2">
          {item.summary_zh}
        </span>
      )}
    </>
  );
}

/**
 * 每日速递阅读区。
 * 「今日导读」（brief_zh）随速递元信息一起 eager 到位，挂载即可直接按语篇标记分点展示，
 * 不需要等待任何网络请求。「今日精选」体量更大（当天全部入选条目），挂载后才按 report_date
 * 懒加载一次；传入 onSelectSignal 时条目在应用内联动打开对应信号详情，否则退化为跳原文外链。
 * 旧数据没有结构化 brief_zh 时，整体回退到清洗 Markdown 导出内容展示（历史行为不变，
 * 其中「## 今日导读」小节同样会被分点，见 lib/brief.ts）。
 */
export default function BriefDetail({
  run,
  onSelectSignal,
}: {
  run: BriefRun;
  onSelectSignal?: (id: string) => void;
}) {
  const [picks, setPicks] = useState<ItemSummary[]>([]);
  const [picksLoading, setPicksLoading] = useState(true);
  const [picksError, setPicksError] = useState<DataQueryError | null>(null);
  const [retry, setRetry] = useState(0);

  const hasStructuredBrief = Boolean(run.brief_zh);

  // report_date（或重试）变化时显式重置三个状态，避免复用上一天残留的 loading/error/内容。
  useEffect(() => {
    if (!hasStructuredBrief) {
      setPicks([]);
      setPicksLoading(false);
      setPicksError(null);
      return;
    }
    const cached = picksCache.get(run.report_date);
    if (cached) {
      setPicks(cached);
      setPicksLoading(false);
      setPicksError(null);
      return;
    }
    let active = true;
    setPicks([]);
    setPicksLoading(true);
    setPicksError(null);
    getBriefPicks(run.report_date)
      .then((items) => {
        picksCache.set(run.report_date, items);
        if (active) setPicks(items);
      })
      .catch((cause) => {
        if (active) setPicksError(normalizeQueryError(cause, "加载今日精选"));
      })
      .finally(() => {
        if (active) setPicksLoading(false);
      });
    return () => {
      active = false;
    };
  }, [run.report_date, hasStructuredBrief, retry]);

  const overview = splitBriefOverview(run.brief_zh);
  const legacyMd = hasStructuredBrief ? "" : cleanBriefMarkdown(run.summary_markdown ?? "");

  return (
    <article className="w-full overflow-y-auto p-6 md:h-full md:flex-[2] md:p-10">
      <div className="mx-auto max-w-[46rem]">
        {/* meta 头部：与信号详情一致的排版语言——徽章 + 窗口/生成时间一行 */}
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2 text-xs text-ink-2">
          <span className="rounded-md bg-brand-soft px-2 py-0.5 text-xs font-medium text-brand-ink">
            速递
          </span>
          {run.since && <span className="text-ink-2">窗口 近 {run.since}</span>}
          {run.generated_at && (
            <span className="text-ink-3">· 生成于 {formatDateTime(run.generated_at)}</span>
          )}
        </div>
        <h1 className="mt-4 text-2xl font-semibold leading-tight tracking-tight text-ink md:text-3xl">
          每日前沿速递 · {formatDate(run.report_date)}
        </h1>
        <hr className="my-5 border-line" />

        {hasStructuredBrief ? (
          <>
            <section>
              <h2 className="mb-3 text-xs font-medium uppercase tracking-wide text-ink-3">
                今日导读
              </h2>
              {overview.lead && (
                <p className="mb-3 text-[15px] leading-[1.75] text-ink-2">{overview.lead}</p>
              )}
              {overview.points.length > 1 ? (
                <ul className="list-disc space-y-2.5 pl-5 text-[15px] leading-[1.75] text-ink marker:text-brand">
                  {overview.points.map((point, i) => (
                    <li key={i} className="pl-1.5">
                      {point}
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-[15px] leading-[1.75] text-ink">
                  {overview.points[0] ?? run.brief_zh}
                </p>
              )}
            </section>

            <section className="mt-8">
              <h2 className="mb-3 text-xs font-medium uppercase tracking-wide text-ink-3">
                今日精选{picks.length > 0 ? ` · ${picks.length}` : ""}
              </h2>
              {picksError ? (
                <p className="flex flex-wrap items-center gap-2 text-xs text-ink-3">
                  <span>加载失败：{queryErrorMessage(picksError)}</span>
                  <button
                    type="button"
                    onClick={() => setRetry((v) => v + 1)}
                    className="rounded-md border border-line px-2 py-1 text-xs text-ink-2 transition-colors duration-150 hover:bg-surface-2"
                  >
                    重试
                  </button>
                </p>
              ) : picksLoading ? (
                <div className="animate-pulse space-y-2" aria-hidden="true">
                  {Array.from({ length: 3 }).map((_, i) => (
                    <div key={i} className="h-16 rounded-lg bg-surface-2" />
                  ))}
                </div>
              ) : picks.length > 0 ? (
                <ul className="space-y-2">
                  {picks.map((item) => {
                    const cardClass =
                      "block w-full rounded-lg border border-line bg-surface px-3 py-2.5 text-left transition-colors duration-150 hover:border-line-2 hover:bg-surface-2 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand";
                    return (
                      <li key={item.id}>
                        {onSelectSignal ? (
                          <button
                            type="button"
                            onClick={() => onSelectSignal(item.id)}
                            className={`${cardClass} cursor-pointer`}
                          >
                            <PickCardBody item={item} />
                          </button>
                        ) : (
                          <a
                            href={safeHttpUrl(item.url) ?? undefined}
                            target="_blank"
                            rel="noreferrer"
                            className={cardClass}
                          >
                            <PickCardBody item={item} />
                          </a>
                        )}
                      </li>
                    );
                  })}
                </ul>
              ) : (
                <p className="text-sm text-ink-3">今日没有入选条目。</p>
              )}
            </section>
          </>
        ) : legacyMd ? (
          <Markdown>{legacyMd}</Markdown>
        ) : (
          <p className="text-sm text-ink-3">暂无内容。</p>
        )}
      </div>
    </article>
  );
}
