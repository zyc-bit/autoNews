"use client";

import { useEffect, useState } from "react";
import { motion, type Variants } from "framer-motion";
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
  研究: "bg-cat-research/12 text-cat-research",
  产品: "bg-cat-product/12 text-cat-product",
  观点: "bg-cat-opinion/12 text-cat-opinion",
  政策: "bg-cat-policy/12 text-cat-policy",
  行业: "bg-cat-industry/12 text-cat-industry",
};
const CATEGORY_BADGE_DEFAULT = "bg-cat-neutral/12 text-cat-neutral";

/** 小节标题：kicker 样式（设计规范 §2.3）。 */
const KICKER = "text-[11px] font-medium uppercase tracking-[0.08em] text-ink-3";

/** 分数色阶徽标（设计规范 §2.1），与列表行 SignalRow 一致。 */
function scoreBadgeClass(score: number): string {
  if (score >= 0.65) return "bg-success/10 text-success";
  if (score >= 0.45) return "bg-brand/10 text-brand";
  return "bg-surface-2 text-ink-3";
}

/** 入场编排：整体交错淡入上移，缓动与设计令牌 --ease-emphasized 一致。 */
const container: Variants = {
  hidden: {},
  show: { transition: { staggerChildren: 0.12, delayChildren: 0.05 } },
};
const section: Variants = {
  hidden: { opacity: 0, y: 12 },
  show: { opacity: 1, y: 0, transition: { duration: 0.45, ease: [0.16, 1, 0.3, 1] } },
};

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
            className={`rounded-chip px-2 py-0.5 text-[11px] font-medium ${
              CATEGORY_BADGE[item.category] ?? CATEGORY_BADGE_DEFAULT
            }`}
          >
            {item.category}
          </span>
        )}
        {item.source && <span className="truncate">{item.source}</span>}
        {item.total_score != null && (
          <span
            className={`ml-auto shrink-0 rounded-md px-1.5 py-px font-data text-[11px] font-medium ${scoreBadgeClass(
              item.total_score,
            )}`}
          >
            {item.total_score.toFixed(2)}
          </span>
        )}
      </span>
      <span className="mt-1.5 block text-[15px] font-medium leading-[1.55] text-ink transition-colors duration-150 group-hover:text-brand-ink">
        {title.primary}
      </span>
      {item.summary_zh && (
        <span className="mt-1 line-clamp-2 block text-[13px] leading-[1.6] text-ink-2">
          {item.summary_zh}
        </span>
      )}
    </>
  );
}

/**
 * 每日速递阅读区。头版 hero 用 card-holo 渐变描边 + 3px 品牌条（设计规范 §3.2 头版化），
 * 与列表里 BriefCard 入口卡的视觉语言一致。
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
        {/* key 按 run 重挂：切换日期时入场编排重播一遍 */}
        <motion.div key={run.run_id} variants={container} initial="hidden" animate="show">
          {/* 头版 hero：渐变描边 + 顶部 3px 品牌条 + font-data kicker */}
          <motion.header
            variants={section}
            className="card-holo relative overflow-hidden rounded-card p-5 shadow-card"
          >
            <span aria-hidden="true" className="absolute inset-x-0 top-0 h-[3px] bg-gradient-brand" />
            <p className="font-data text-[11px] uppercase tracking-[0.3em] text-brand/70">
              Daily Uplink
            </p>
            <h1 className="mt-2 font-display text-[24px] font-bold leading-[1.35] tracking-[-0.01em] text-ink">
              每日前沿速递 · {formatDate(run.report_date)}
            </h1>
            <div className="mt-3 flex flex-wrap items-center gap-x-2.5 gap-y-2 text-xs">
              <span className="rounded-chip bg-brand-soft px-2.5 py-0.5 text-[11px] font-medium text-brand-ink">
                速递
              </span>
              {run.since && <span className="font-medium text-ink-2">窗口 近 {run.since}</span>}
              {run.generated_at && (
                <span className="text-ink-3">· 生成于 {formatDateTime(run.generated_at)}</span>
              )}
            </div>
          </motion.header>

          {hasStructuredBrief ? (
            <>
              <motion.section variants={section} className="mt-8">
                <h2 className={`mb-3 ${KICKER}`}>今日导读</h2>
                {overview.lead && (
                  <p className="mb-3 text-[15px] leading-[1.85] text-ink-2">{overview.lead}</p>
                )}
                {overview.points.length > 1 ? (
                  <ul className="list-disc space-y-2.5 pl-5 text-[15px] leading-[1.85] text-ink marker:text-brand">
                    {overview.points.map((point, i) => (
                      <li key={i} className="pl-1.5">
                        {point}
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-[15px] leading-[1.85] text-ink">
                    {overview.points[0] ?? run.brief_zh}
                  </p>
                )}
              </motion.section>

              <motion.section variants={section} className="mt-10">
                <h2 className={`mb-3 ${KICKER}`}>
                  今日精选{picks.length > 0 ? ` · ${picks.length}` : ""}
                </h2>
                {picksError ? (
                  <p className="flex flex-wrap items-center gap-2 text-xs text-ink-3">
                    <span>加载失败：{queryErrorMessage(picksError)}</span>
                    <button
                      type="button"
                      onClick={() => setRetry((v) => v + 1)}
                      className="inline-flex h-8 items-center rounded-lg border border-line-2/60 bg-surface-2/70 px-2.5 text-xs text-ink-2 transition-all duration-150 hover:border-brand/60 hover:text-brand-ink hover:glow-brand focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
                    >
                      重试
                    </button>
                  </p>
                ) : picksLoading ? (
                  <div role="status" aria-label="今日精选加载中" className="space-y-2">
                    {Array.from({ length: 3 }).map((_, i) => (
                      <div
                        key={i}
                        aria-hidden="true"
                        className="animate-shimmer rounded-card border border-line bg-surface p-3.5"
                        style={{ animationDelay: `${i * 120}ms` }}
                      >
                        <div className="h-3 w-1/3 rounded bg-surface-2" />
                        <div className="mt-2 h-4 w-5/6 rounded bg-surface-2" />
                        <div className="mt-2 h-3 w-2/3 rounded bg-surface-2" />
                      </div>
                    ))}
                  </div>
                ) : picks.length > 0 ? (
                  <ul className="space-y-2">
                    {picks.map((item) => {
                      const cardClass =
                        "group block w-full rounded-card border border-line bg-surface px-4 py-3 text-left transition-all duration-150 hover:-translate-y-px hover:border-brand/40 hover:shadow-card focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand";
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
              </motion.section>
            </>
          ) : legacyMd ? (
            <motion.section variants={section} className="mt-8">
              <Markdown>{legacyMd}</Markdown>
            </motion.section>
          ) : (
            <p className="mt-8 text-sm text-ink-3">暂无内容。</p>
          )}
        </motion.div>
      </div>
    </article>
  );
}
