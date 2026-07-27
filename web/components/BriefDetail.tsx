"use client";

import { motion, type Variants } from "framer-motion";
import type { BriefRun, ItemSummary } from "@/lib/types";
import { formatDate, formatDateTime } from "@/lib/format";
import { briefOverviewFromPicks, cleanBriefMarkdown, splitBriefOverview } from "@/lib/brief";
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
  show: { transition: { staggerChildren: 0.07, delayChildren: 0.04 } },
};
const section: Variants = {
  hidden: { opacity: 0, y: 12 },
  show: { opacity: 1, y: 0, transition: { duration: 0.45, ease: [0.16, 1, 0.3, 1] } },
};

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
        <span className="mt-1 line-clamp-2 text-[13px] leading-[1.6] text-ink-2">
          {item.summary_zh}
        </span>
      )}
    </>
  );
}

/**
 * 每日速递阅读区。头版 hero 用 card-holo 渐变描边 + 3px 品牌条（设计规范 §3.2 头版化），
 * 与列表里 BriefCard 入口卡的视觉语言一致。
 * 首页统一传入当天 picks：登录态为后端画像排序，游客为全局排序。登录版导读由前四条
 * 个性化 picks 的标题/要点组成，精选沿用同一顺序；游客版则把 brief_zh 拆成主题卡片。
 * 传入 onSelectSignal 时条目在应用内联动打开详情，否则退化为跳原文外链。
 * 旧数据没有结构化 brief_zh 时，整体回退到清洗 Markdown 导出内容展示（历史行为不变，
 * 其中「## 今日导读」小节同样会被分点，见 lib/brief.ts）。
 */
export default function BriefDetail({
  run,
  picks,
  picksLoading,
  picksError,
  onRetryPicks,
  personalizedFor,
  onSelectSignal,
}: {
  run: BriefRun;
  picks: ItemSummary[];
  picksLoading: boolean;
  picksError: string | null;
  onRetryPicks?: () => void;
  personalizedFor: string | null;
  onSelectSignal?: (id: string) => void;
}) {
  const hasStructuredBrief = Boolean(run.brief_zh);
  const globalOverview = splitBriefOverview(run.brief_zh, run.metadata);
  const overview =
    personalizedFor && picks.length > 0
      ? briefOverviewFromPicks(picks, personalizedFor, 4)
      : globalOverview;
  const personalizedReady = personalizedFor !== null && overview.mode === "personal";
  const legacyMd = hasStructuredBrief ? "" : cleanBriefMarkdown(run.summary_markdown ?? "");

  return (
    <article className="reading-cone w-full overflow-y-auto p-5 md:h-full md:flex-[2] md:p-7 xl:p-9">
      <div className="mx-auto max-w-[50rem]">
        {/* key 按 run 重挂：切换日期时入场编排重播一遍 */}
        <motion.div key={run.run_id} variants={container} initial="hidden" animate="show">
          {/* 头版 hero：渐变描边 + 顶部 3px 品牌条 + font-data kicker */}
          <motion.header
            variants={section}
            className="detail-hero card-holo relative overflow-hidden rounded-[18px] p-5 shadow-card sm:p-6"
          >
            <span aria-hidden="true" className="scan-beam pointer-events-none absolute inset-0 opacity-20" />
            <span aria-hidden="true" className="absolute -right-10 -top-12 size-36 rounded-full border border-accent/15" />
            <span aria-hidden="true" className="absolute -right-3 -top-5 size-20 rounded-full border border-brand/20" />
            <span aria-hidden="true" className="absolute inset-x-0 top-0 h-[3px] bg-gradient-brand" />
            <p className="relative font-data text-[10px] uppercase tracking-[0.3em] text-brand/80">
              Daily Uplink
            </p>
            <h1 className="relative mt-2 font-display text-[24px] font-bold leading-[1.35] tracking-[-0.015em] text-ink sm:text-[28px]">
              每日前沿速递 · {formatDate(run.report_date)}
            </h1>
            <div className="relative mt-4 flex flex-wrap items-center gap-x-2.5 gap-y-2 border-t border-line/70 pt-3 text-xs">
              <span className="rounded-chip bg-brand-soft px-2.5 py-0.5 text-[11px] font-medium text-brand-ink">
                速递
              </span>
              {personalizedReady && (
                <span className="rounded-chip border border-accent/30 bg-accent/8 px-2.5 py-0.5 text-[11px] font-medium text-accent">
                  {personalizedFor} · 专属排序
                </span>
              )}
              {personalizedFor && !personalizedReady && picksLoading && (
                <span className="rounded-chip border border-line bg-surface-2/60 px-2.5 py-0.5 text-[11px] text-ink-3">
                  画像排序接入中…
                </span>
              )}
              {run.since && <span className="font-medium text-ink-2">窗口 近 {run.since}</span>}
              {run.generated_at && (
                <span className="text-ink-3">· 生成于 {formatDateTime(run.generated_at)}</span>
              )}
            </div>
          </motion.header>

          {hasStructuredBrief || overview.mode === "personal" ? (
            <>
              <motion.section variants={section} className="mt-8">
                <div className="mb-4 flex flex-wrap items-end justify-between gap-2">
                  <div>
                    <p className="font-data text-[9px] uppercase tracking-[0.24em] text-brand/75">
                      {personalizedReady ? "Personal Briefing" : "Editorial Briefing"}
                    </p>
                    <h2 className="mt-1 text-base font-semibold text-ink">今日导读</h2>
                  </div>
                  <span className="font-data text-[10px] text-ink-3">
                    {String(overview.sections.length).padStart(2, "0")} INTEL THREADS
                  </span>
                </div>

                {overview.themes.length > 0 && (
                  <div className="mb-4 flex flex-wrap gap-1.5" aria-label="今日主题">
                    {overview.themes.map((theme) => (
                      <span
                        key={theme}
                        className="rounded-chip border border-line bg-surface-2/60 px-2.5 py-1 text-[11px] text-ink-2"
                      >
                        {theme}
                      </span>
                    ))}
                  </div>
                )}

                {overview.lead && (
                  <div className="relative mb-4 overflow-hidden rounded-[14px] border border-brand/20 bg-brand/6 px-4 py-3.5">
                    <span aria-hidden="true" className="absolute inset-y-2 left-0 w-[2px] rounded-full bg-gradient-brand" />
                    <p className="text-sm leading-[1.75] text-ink-2">{overview.lead}</p>
                  </div>
                )}

                <ol className="grid gap-3 2xl:grid-cols-2">
                  {overview.sections.map((guide, index) => {
                    const content = (
                      <>
                        <span className="flex items-center gap-2">
                          <span className="font-data text-[10px] text-brand/80">
                            {String(index + 1).padStart(2, "0")}
                          </span>
                          {guide.label && (
                            <span className="rounded-chip border border-brand/20 bg-brand/8 px-2 py-0.5 text-[10px] font-medium text-brand-ink">
                              {guide.label}
                            </span>
                          )}
                          <span aria-hidden="true" className="h-px flex-1 bg-gradient-to-r from-line-2/70 to-transparent" />
                        </span>
                        {guide.title && (
                          <span className="mt-2.5 block text-[15px] font-semibold leading-[1.55] text-ink transition-colors group-hover:text-brand-ink">
                            {guide.title}
                          </span>
                        )}
                        {guide.bullets.length > 0 ? (
                          <ul className="mt-2 space-y-1.5">
                            {guide.bullets.map((bullet, bulletIndex) => (
                              <li key={bulletIndex} className="flex items-start gap-2 text-[13px] leading-[1.65] text-ink-2">
                                <span aria-hidden="true" className="mt-[8px] size-1 shrink-0 rounded-full bg-brand shadow-[0_0_5px_var(--brand)]" />
                                <span>{bullet}</span>
                              </li>
                            ))}
                          </ul>
                        ) : guide.text ? (
                          <span className="mt-2 line-clamp-4 text-[13px] leading-[1.7] text-ink-2">
                            {guide.text}
                          </span>
                        ) : null}
                        {guide.itemId && (
                          <span className="mt-3 block font-data text-[9px] uppercase tracking-[0.18em] text-brand/70">
                            Open Intel →
                          </span>
                        )}
                      </>
                    );
                    const cardClass =
                      "group relative block h-full w-full overflow-hidden rounded-[16px] border border-line bg-surface/70 p-4 text-left shadow-card transition-all duration-200 hover:-translate-y-0.5 hover:border-brand/35 hover:bg-surface";
                    const guideItemId = guide.itemId;
                    return (
                      <li key={guideItemId ?? `${guide.topicId ?? "guide"}-${index}`}>
                        {guideItemId && onSelectSignal ? (
                          <article className={cardClass}>
                            <button
                              type="button"
                              aria-label={`打开导读条目：${guide.title ?? guide.label ?? "情报主线"}`}
                              onClick={() => onSelectSignal(guideItemId)}
                              className="peer absolute inset-0 z-10 rounded-[16px] focus-visible:outline-none"
                            />
                            <span
                              aria-hidden="true"
                              className="pointer-events-none absolute inset-0 z-30 rounded-[16px] opacity-0 ring-2 ring-inset ring-brand peer-focus-visible:opacity-100"
                            />
                            <div className="pointer-events-none relative z-20">{content}</div>
                          </article>
                        ) : (
                          <div className={cardClass}>{content}</div>
                        )}
                      </li>
                    );
                  })}
                </ol>
              </motion.section>

              <motion.section variants={section} className="mt-10">
                <div className="mb-3 flex items-center gap-2">
                  <h2 className={KICKER}>
                    今日精选{picks.length > 0 ? ` · ${picks.length}` : ""}
                  </h2>
                  {personalizedReady && (
                    <span className="rounded-chip border border-accent/25 bg-accent/8 px-2 py-0.5 text-[10px] text-accent">
                      已按画像排序
                    </span>
                  )}
                  <span aria-hidden="true" className="h-px flex-1 bg-gradient-to-r from-line to-transparent" />
                </div>
                {picksError ? (
                  <p className="flex flex-wrap items-center gap-2 text-xs text-ink-3">
                    <span>加载失败：{picksError}</span>
                    <button
                      type="button"
                      onClick={onRetryPicks}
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
            <>
              <motion.section variants={section} className="mt-8">
                <Markdown>{legacyMd}</Markdown>
              </motion.section>
              {picksError && (
                <motion.div variants={section} className="mt-6 rounded-card border border-danger/25 bg-danger/5 p-4 text-xs text-ink-2">
                  <p>{personalizedFor ? "个性化精选" : "今日精选"}加载失败：{picksError}</p>
                  <button
                    type="button"
                    onClick={onRetryPicks}
                    className="mt-3 inline-flex h-8 items-center rounded-lg border border-line bg-surface-2/70 px-3 text-xs text-ink-2 transition-colors hover:border-brand/50 hover:text-brand-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
                  >
                    重试画像排序
                  </button>
                </motion.div>
              )}
            </>
          ) : (
            <p className="mt-8 text-sm text-ink-3">暂无内容。</p>
          )}
        </motion.div>
      </div>
    </article>
  );
}
