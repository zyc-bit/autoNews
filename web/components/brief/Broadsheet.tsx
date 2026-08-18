"use client";

// 上区「头版」（B1）：一份每天出刊的报纸的第一屏——编辑导读领衔，下面是头条位，
// 配大号编辑评级。全区没有卡片，只有分隔线、留白和字号阶梯：字号本身就是排序，
// 读者不用看分数也知道该先读哪条。
//
// 头条位是一个轮播：今天最值得读的几条轮流上头版，默认每 7 秒换一条，
// 悬停、聚焦、展开阅读时都会暂停（正在读的东西不能被抽走）。
// 轮播里的条目全部从下面的长河中剔除，两区不重复同一条信号。

import { useEffect, useMemo, useState } from "react";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import type { BriefRun, ItemSummary } from "@/lib/brief/types";
import type { SignalDetails } from "@/lib/brief/useSignalDetails";
import { briefOverviewFromPicks, cleanBriefMarkdown, splitBriefOverview } from "@/lib/brief/brief";
import { categoryChipClass, scoreTones } from "@/lib/brief/category";
import { formatDate } from "@/lib/shared/format";
import { getTitleDisplay } from "@/lib/brief/title";
import { useUser } from "@/lib/auth/user";
import DataError from "../ui/DataError";
import FeedbackButtons from "./FeedbackButtons";
import CommentPreview from "./CommentPreview";
import Markdown from "../ui/Markdown";
import RemoteImage, {
  imageAltForContext,
  remoteImageFit,
  safeRemoteImageUrl,
} from "./RemoteImage";
import SignalBody from "./SignalBody";

const LATIN = "font-data text-[10px] uppercase tracking-[0.2em] text-ink-3";

/** 头条轮播的停留时长。 */
const ROTATE_MS = 4000;

/** 头版大标题：优先用编辑器给出的今日主题，退到日期刊头。
    最多取两个主题——报纸大标题超过两行就不再是标题了。 */
function frontPageTitle(themes: string[], reportDate: string | null): string {
  if (themes.length > 0) return `今日主线：${themes.slice(0, 2).join(" · ")}`;
  return reportDate ? `每日前沿速递 · ${formatDate(reportDate)}` : "每日前沿速递";
}

/** 导读要点行：一句话即可，取标题或正文首句。 */
function pointText(title: string | null, text: string): string {
  if (title) return title;
  const first = text.match(/[^。！？\n]+[。！？]?/)?.[0]?.trim();
  return first || text;
}

function BriefSkeleton() {
  return (
    <div aria-hidden="true" className="animate-shimmer py-4">
      <div className="h-3 w-28 rounded bg-surface-2" />
      <div className="mt-4 h-9 w-4/5 rounded bg-surface-2" />
      <div className="mt-3 h-9 w-3/5 rounded bg-surface-2" />
      <div className="mt-5 h-3.5 w-full rounded bg-surface-2" />
      <div className="mt-2 h-3.5 w-11/12 rounded bg-surface-2" />
    </div>
  );
}

export default function Broadsheet({
  brief,
  briefLoading,
  briefError,
  onRetryBrief,
  picks,
  personalizedFor,
  briefOpen,
  onToggleBrief,
  leads,
  details,
  expandedIds,
  readIds,
  onToggleSignal,
  onOpenSignal,
}: {
  brief: BriefRun | null;
  briefLoading: boolean;
  briefError: string | null;
  onRetryBrief: () => void;
  picks: ItemSummary[];
  personalizedFor: string | null;
  briefOpen: boolean;
  onToggleBrief: () => void;
  /** 头条轮播的条目（已按今日排序取前几条）。 */
  leads: ItemSummary[];
  details: SignalDetails;
  expandedIds: Set<string>;
  readIds: Set<string>;
  onToggleSignal: (id: string) => void;
  /** 点击导读要点：滚到长河里对应条目并展开。 */
  onOpenSignal: (id: string) => void;
}) {
  const { favorites, toggleFavorite } = useUser();
  const reduceMotion = useReducedMotion();
  const [index, setIndex] = useState(0);
  const [paused, setPaused] = useState(false);
  const [failedImageUrls, setFailedImageUrls] = useState<Set<string>>(() => new Set());

  // 排序/账号切换后 leads 会整体换掉，索引必须回到第一条，否则会停在越界位置。
  const leadKey = leads.map((item) => item.id).join(",");
  useEffect(() => {
    setIndex(0);
    setFailedImageUrls(new Set());
  }, [leadKey]);

  const active = leads[Math.min(index, Math.max(0, leads.length - 1))] ?? null;
  const activeExpanded = active ? expandedIds.has(active.id) : false;
  // 正在读（展开）、鼠标停在头条上、焦点落在头条里时都不换条。
  const autoplay = leads.length > 1 && !paused && !activeExpanded && !reduceMotion;

  useEffect(() => {
    if (!autoplay) return;
    const timer = window.setInterval(
      () => setIndex((prev) => (prev + 1) % leads.length),
      ROTATE_MS,
    );
    return () => window.clearInterval(timer);
  }, [autoplay, leads.length]);

  // 头版的四维评级藏在详情里。当前头条一上位就预取，并顺手预取下一条——
  // 3 秒一换，等切过去再拉的话右栏会先缺一块再补上，移动端还会带着页面抖一下。
  useEffect(() => {
    if (!active) return;
    details.load(active.id);
    const next = leads[(index + 1) % leads.length];
    if (next && next.id !== active.id) details.load(next.id);
  }, [active, index, leads, details]);

  const globalOverview = splitBriefOverview(brief?.brief_zh, brief?.metadata);
  const overview =
    personalizedFor && picks.length > 0
      ? briefOverviewFromPicks(picks, personalizedFor, 4)
      : globalOverview;
  const personalizedReady = personalizedFor !== null && overview.mode === "personal";
  const themes = overview.themes.length > 0 ? overview.themes : globalOverview.themes;
  const lede = globalOverview.lead ?? globalOverview.sections[0]?.text ?? null;
  const points = overview.sections.slice(0, 3);
  const legacyMd = brief && !brief.brief_zh ? cleanBriefMarkdown(brief.summary_markdown ?? "") : "";
  const hasBriefContent = overview.sections.length > 0 || Boolean(legacyMd);

  const topScore = useMemo(
    () =>
      picks.reduce<number | null>(
        (max, item) =>
          item.total_score != null && (max == null || item.total_score > max)
            ? item.total_score
            : max,
        null,
      ),
    [picks],
  );

  const activeTitle = active ? getTitleDisplay(active) : null;
  const activeDetail = active ? details.get(active.id) : undefined;
  const activeScore = active?.total_score ?? null;
  const imageCandidateUrl = active ? safeRemoteImageUrl(active.image_url) : null;
  const activeImageUrl =
    imageCandidateUrl && !failedImageUrls.has(imageCandidateUrl) ? imageCandidateUrl : null;
  const activeCommentPreview =
    active && active.comment_count > 0 ? (active.comment_preview ?? []) : [];
  const hasActiveCommentPreview = activeCommentPreview.length > 0;
  const hasLeadImage = activeImageUrl != null;
  const hasLeadScore = activeScore != null;
  const headlineGridClass =
    hasLeadImage && hasLeadScore
      ? "lg:grid-cols-[minmax(0,2.6fr)_minmax(230px,1.35fr)_minmax(200px,1fr)]"
      : hasLeadImage
        ? "lg:grid-cols-[minmax(0,3fr)_minmax(260px,1.45fr)]"
        : hasLeadScore
          ? "lg:grid-cols-[minmax(0,3fr)_minmax(220px,1.25fr)]"
          : "lg:grid-cols-1";
  const activeIsTop = activeScore != null && topScore != null && activeScore >= topScore;
  const activeView = active ? (activeDetail ? { ...active, ...activeDetail } : active) : null;
  // 四维只在详情里，没到位时这一格先不画。
  const dims = (
    [
      ["相关性", activeDetail?.score?.relevance],
      ["新颖性", activeDetail?.score?.novelty],
      ["可信度", activeDetail?.score?.credibility],
      ["影响力", activeDetail?.score?.impact],
    ] as Array<[string, number | undefined]>
  )
    .filter((dim): dim is [string, number] => dim[1] !== undefined)
    .map(([label, value]) => ({ label, value }));

  return (
    <section aria-label="今日头版">
      {/* ================= 今日导读 ================= */}
      <div className="pb-5 pt-6">
        {briefLoading && !brief ? (
          <BriefSkeleton />
        ) : briefError && !brief ? (
          <DataError message={briefError} onRetry={onRetryBrief} compact />
        ) : brief ? (
          <>
            <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
              <span className="rounded-chip bg-brand-soft px-2.5 py-0.5 text-[11px] font-medium text-brand-ink">
                每日速递
              </span>
              <span className={LATIN}>
                Daily Brief · {brief.report_date.slice(5)}
                {personalizedReady ? " · For You" : ""}
              </span>
              {personalizedReady && (
                <span className="rounded-chip border border-accent/30 bg-accent/8 px-2 py-0.5 text-[10px] font-medium text-accent">
                  {personalizedFor} · 专属排序
                </span>
              )}
            </div>

            <h1 className="mt-3.5 font-serif text-[30px] font-bold leading-[1.28] tracking-[0.01em] text-ink sm:text-[38px]">
              {frontPageTitle(themes, brief.report_date)}
            </h1>

            {lede && (
              <p className="mt-3 max-w-[62ch] text-[14.5px] leading-[1.8] text-ink-2">{lede}</p>
            )}

            {/* 导读要点 = 头版的「本期内容索引」：一条一行，超出即截断，
                真正的全文在下面「阅读本期导读」里。 */}
            {points.length > 0 && (
              <ul className="mt-3.5 max-w-[92ch] space-y-1.5">
                {points.map((point, pointIndex) => (
                  <li
                    key={point.itemId ?? `${point.topicId ?? "point"}-${pointIndex}`}
                    className="flex items-baseline gap-2.5 text-[12.5px] leading-[1.7] text-ink-3"
                  >
                    <span
                      aria-hidden="true"
                      className="size-[5px] shrink-0 translate-y-[-1px] rotate-45 bg-brand"
                    />
                    {point.itemId ? (
                      <button
                        type="button"
                        onClick={() => onOpenSignal(point.itemId!)}
                        className="line-clamp-1 text-left transition-colors duration-150 hover:text-brand-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
                      >
                        {pointText(point.title, point.text)}
                      </button>
                    ) : (
                      <span className="line-clamp-1">{pointText(point.title, point.text)}</span>
                    )}
                  </li>
                ))}
              </ul>
            )}

            {hasBriefContent && (
              <button
                type="button"
                onClick={onToggleBrief}
                aria-expanded={briefOpen}
                className="mt-4 text-[13px] font-semibold text-brand transition-colors duration-150 hover:text-brand-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
              >
                {briefOpen ? "收起本期导读 ↑" : "阅读本期导读 →"}
              </button>
            )}

            <AnimatePresence initial={false}>
              {briefOpen && (
                <motion.div
                  key="brief-body"
                  initial={reduceMotion ? false : { height: 0, opacity: 0 }}
                  animate={{ height: "auto", opacity: 1 }}
                  exit={reduceMotion ? undefined : { height: 0, opacity: 0 }}
                  transition={{ duration: 0.32, ease: [0.16, 1, 0.3, 1] }}
                  className="overflow-hidden"
                >
                  <div className="mt-4 max-w-[760px] border-t border-line pt-4">
                    {overview.sections.length > 0 ? (
                      <ol className="space-y-4">
                        {overview.sections.map((sectionItem, sectionIndex) => (
                          <li key={sectionItem.itemId ?? `${sectionItem.topicId ?? "s"}-${sectionIndex}`}>
                            <div className="flex items-center gap-2">
                              <span className="font-data text-[10px] text-brand/80">
                                {String(sectionIndex + 1).padStart(2, "0")}
                              </span>
                              {sectionItem.label && (
                                <span className="rounded-chip border border-brand/20 bg-brand/8 px-2 py-0.5 text-[10px] font-medium text-brand-ink">
                                  {sectionItem.label}
                                </span>
                              )}
                              <span aria-hidden="true" className="section-rule flex-1" />
                            </div>
                            {sectionItem.title && (
                              <p className="mt-2 text-[15px] font-semibold leading-[1.55] text-ink">
                                {sectionItem.itemId ? (
                                  <button
                                    type="button"
                                    onClick={() => onOpenSignal(sectionItem.itemId!)}
                                    className="text-left transition-colors duration-150 hover:text-brand-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
                                  >
                                    {sectionItem.title}
                                  </button>
                                ) : (
                                  sectionItem.title
                                )}
                              </p>
                            )}
                            {sectionItem.bullets.length > 0 ? (
                              <ul className="mt-1.5 space-y-1.5">
                                {sectionItem.bullets.map((bullet, bulletIndex) => (
                                  <li
                                    key={bulletIndex}
                                    className="flex items-start gap-2 text-[13px] leading-[1.7] text-ink-2"
                                  >
                                    <span
                                      aria-hidden="true"
                                      className="mt-[8px] size-1 shrink-0 rounded-full bg-brand"
                                    />
                                    <span>{bullet}</span>
                                  </li>
                                ))}
                              </ul>
                            ) : (
                              sectionItem.text && (
                                <p className="mt-1.5 text-[13px] leading-[1.75] text-ink-2">
                                  {sectionItem.text}
                                </p>
                              )
                            )}
                          </li>
                        ))}
                      </ol>
                    ) : (
                      <Markdown compact>{legacyMd}</Markdown>
                    )}
                  </div>
                </motion.div>
              )}
            </AnimatePresence>
          </>
        ) : (
          <p className="py-6 text-sm text-ink-3">今天还没有生成速递。</p>
        )}
      </div>

      {/* ================= 头条轮播 ================= */}
      {active && activeTitle && activeView && (
        <>
          <div className="rule-heavy" aria-hidden="true" />
          <div
            onMouseEnter={() => setPaused(true)}
            onMouseLeave={() => setPaused(false)}
            onFocusCapture={() => setPaused(true)}
            onBlurCapture={() => setPaused(false)}
          >
            <div
              className={`grid items-start gap-x-6 gap-y-5 pb-5 pt-4 xl:gap-x-8 ${headlineGridClass}`}
            >
              <div className="lg:pr-1">
                {/* kicker 行：分类 + TOP STORY + 轮播控制 */}
                <div className="flex flex-wrap items-center gap-x-2.5 gap-y-2">
                  <span
                    className={`rounded-chip px-2.5 py-0.5 text-[11px] font-medium ${categoryChipClass(active.category)}`}
                  >
                    {active.category ?? "未分类"}
                  </span>
                  <span className={LATIN}>Top Story · 头条</span>

                  {leads.length > 1 && (
                    <div className="ml-auto flex items-center gap-2">
                      <button
                        type="button"
                        aria-label="上一条头条"
                        onClick={() =>
                          setIndex((prev) => (prev - 1 + leads.length) % leads.length)
                        }
                        className="inline-flex size-6 items-center justify-center rounded-md border border-line text-[12px] text-ink-3 transition-colors duration-150 hover:border-brand/50 hover:text-brand-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
                      >
                        ‹
                      </button>
                      <div className="flex items-center gap-1.5" role="tablist" aria-label="头条切换">
                        {leads.map((item, dotIndex) => {
                          const current = dotIndex === index;
                          return (
                            <button
                              key={item.id}
                              type="button"
                              role="tab"
                              aria-selected={current}
                              aria-label={`第 ${dotIndex + 1} 条：${getTitleDisplay(item).primary}`}
                              title={getTitleDisplay(item).primary}
                              onClick={() => setIndex(dotIndex)}
                              className="group py-2 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
                            >
                              <span
                                className={`block h-[3px] w-7 overflow-hidden rounded-full transition-colors duration-150 ${
                                  current ? "bg-line-2" : "bg-line group-hover:bg-line-2"
                                }`}
                              >
                                {current && (
                                  <motion.span
                                    // key 里带上 autoplay：暂停时直接停在满格，不再跑进度
                                    key={`${index}-${autoplay ? "run" : "hold"}`}
                                    className="block h-full bg-gradient-brand"
                                    initial={{ width: autoplay ? "0%" : "100%" }}
                                    animate={{ width: "100%" }}
                                    transition={{
                                      duration: autoplay ? ROTATE_MS / 1000 : 0,
                                      ease: "linear",
                                    }}
                                  />
                                )}
                              </span>
                            </button>
                          );
                        })}
                      </div>
                      <button
                        type="button"
                        aria-label="下一条头条"
                        onClick={() => setIndex((prev) => (prev + 1) % leads.length)}
                        className="inline-flex size-6 items-center justify-center rounded-md border border-line text-[12px] text-ink-3 transition-colors duration-150 hover:border-brand/50 hover:text-brand-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
                      >
                        ›
                      </button>
                      <span className="font-data text-[10px] text-ink-3">
                        {String(index + 1).padStart(2, "0")}/{String(leads.length).padStart(2, "0")}
                      </span>
                    </div>
                  )}
                </div>

                {/* 切换时整块淡入上移；min-h 让换条不至于把下面的长河顶来顶去 */}
                <AnimatePresence mode="wait" initial={false}>
                  <motion.div
                    key={active.id}
                    initial={reduceMotion ? false : { opacity: 0, y: 8 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={reduceMotion ? undefined : { opacity: 0, y: -6 }}
                    transition={{ duration: 0.3, ease: [0.16, 1, 0.3, 1] }}
                    className={
                      // 折叠态锁死高度：无评论显示 3 行摘要；有评论改为 1 行摘要 + 2 行最新评论。
                      // 换条时版面不重排，下面的长河不会被顶来顶去。
                      activeExpanded ? "" : "h-[276px] sm:h-[256px]"
                    }
                  >
                    <h2 className="mt-2.5">
                      <button
                        type="button"
                        data-river-trigger={active.id}
                        aria-expanded={activeExpanded}
                        aria-controls={`lead-body-${active.id}`}
                        onClick={() => onToggleSignal(active.id)}
                        className={`block text-left font-serif text-[24px] font-bold leading-[1.38] text-ink transition-colors duration-150 hover:text-brand-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand sm:text-[28px] ${
                          activeExpanded ? "" : "line-clamp-2"
                        }`}
                      >
                        {activeTitle.primary}
                      </button>
                    </h2>

                    {active.summary_zh && (
                      <p
                        className={`mt-2.5 text-[14.5px] leading-[1.75] text-ink-2 ${
                          activeExpanded
                            ? ""
                            : hasActiveCommentPreview
                              ? "line-clamp-1"
                              : "line-clamp-3"
                        }`}
                      >
                        {active.summary_zh}
                      </p>
                    )}

                    <div className="mt-3.5 flex flex-wrap items-center gap-x-2 gap-y-2 text-[12.5px] text-ink-3">
                      {active.source && (
                        <span className="font-semibold text-ink-2">{active.source}</span>
                      )}
                      <span>· {formatDate(active.report_date)}</span>
                      <span className="ml-1 inline-flex items-center gap-1.5">
                        <FeedbackButtons item={active} size="sm" />
                        <button
                          type="button"
                          onClick={() => toggleFavorite(active.id)}
                          aria-pressed={favorites.has(active.id)}
                          title={favorites.has(active.id) ? "取消收藏" : "收藏"}
                          className={`inline-flex h-7 items-center rounded-md px-1.5 text-[13px] transition-colors duration-150 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand ${
                            favorites.has(active.id) ? "text-gold" : "text-ink-3 hover:text-gold"
                          }`}
                        >
                          {favorites.has(active.id) ? "★" : "☆"}
                        </button>
                      </span>
                      {!readIds.has(active.id) && (
                        <span className="inline-flex items-center gap-1.5 font-semibold text-brand">
                          <span
                            aria-hidden="true"
                            className="size-1.5 rounded-full bg-brand shadow-[0_0_6px_var(--brand)]"
                          />
                          未读
                        </span>
                      )}
                    </div>

                    {!activeExpanded && hasActiveCommentPreview && (
                      <CommentPreview
                        comments={activeCommentPreview}
                        totalCount={active.comment_count}
                        variant="headline"
                      />
                    )}

                    <button
                      type="button"
                      onClick={() => onToggleSignal(active.id)}
                      className={`${!activeExpanded && hasActiveCommentPreview ? "mt-2.5" : "mt-3.5"} text-[13px] font-semibold text-brand transition-colors duration-150 hover:text-brand-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand`}
                    >
                      {activeExpanded ? "收起头条 ↑" : "展开深度解读 ↓"}
                    </button>
                  </motion.div>
                </AnimatePresence>
              </div>

              {/* 窄屏时图片与评级并排放在正文下方；桌面端用 contents 提升为
                  独立的第二、三列，避免二者上下堆叠把整行撑高。 */}
              {(hasLeadImage || hasLeadScore) && (
                <div
                  className={`grid items-start gap-5 lg:contents ${
                    hasLeadImage && hasLeadScore ? "sm:grid-cols-2" : "sm:grid-cols-1"
                  }`}
                >
                  {activeImageUrl && (
                    <aside className="border-line-2 lg:border-l lg:pl-6 xl:pl-8">
                      <AnimatePresence mode="wait" initial={false}>
                        <motion.div
                          key={active.id}
                          initial={reduceMotion ? false : { opacity: 0 }}
                          animate={{ opacity: 1 }}
                          exit={reduceMotion ? undefined : { opacity: 0 }}
                          transition={{ duration: 0.25 }}
                        >
                          <RemoteImage
                            src={activeImageUrl}
                            alt={imageAltForContext(
                              active.image_alt,
                              activeTitle.primary,
                              activeTitle.original,
                            )}
                            variant="lead"
                            fit={remoteImageFit(active.source_type, active.image_source)}
                            className="w-full max-w-[520px] lg:max-w-none"
                            onUnavailable={() => {
                              setFailedImageUrls((previous) => {
                                if (previous.has(activeImageUrl)) return previous;
                                const next = new Set(previous);
                                next.add(activeImageUrl);
                                return next;
                              });
                            }}
                          />
                        </motion.div>
                      </AnimatePresence>
                    </aside>
                  )}

                  {activeScore != null && (
                    <aside className="min-h-[168px] border-line-2 sm:border-l sm:pl-5 lg:pl-6 xl:pl-8">
                      <AnimatePresence mode="wait" initial={false}>
                        <motion.div
                          key={active.id}
                          initial={reduceMotion ? false : { opacity: 0 }}
                          animate={{ opacity: 1 }}
                          exit={reduceMotion ? undefined : { opacity: 0 }}
                          transition={{ duration: 0.25 }}
                        >
                          <div className={LATIN}>编辑评级 · Editor Rating</div>
                          <div
                            className={`mt-1.5 font-data text-[46px] font-bold leading-none sm:text-[54px] ${scoreTones(activeScore).text}`}
                          >
                            {activeScore.toFixed(2)}
                          </div>
                          <p className="mt-1.5 text-[11.5px] text-ink-3">
                            {activeIsTop
                              ? "今日综合评分最高"
                              : personalizedReady
                                ? "为你精选"
                                : "今日头条"}
                            <span className="ml-1 font-data">· 满分 1.00</span>
                          </p>
                          {dims.length > 0 && (
                            <div className="mt-4 grid grid-cols-2 gap-x-4 gap-y-3 xl:gap-x-6">
                              {dims.map((dim) => (
                                <div key={dim.label}>
                                  <div className="flex items-baseline justify-between gap-2">
                                    <span className="text-[12px] text-ink-2">{dim.label}</span>
                                    <span
                                      className={`font-data text-[12px] font-bold ${scoreTones(dim.value).text}`}
                                    >
                                      {dim.value.toFixed(2)}
                                    </span>
                                  </div>
                                  <div className="mt-1.5 h-1 overflow-hidden rounded-full bg-surface-2">
                                    <motion.div
                                      className={`h-full rounded-full ${scoreTones(dim.value).bar}`}
                                      initial={reduceMotion ? false : { width: 0 }}
                                      animate={{
                                        width: `${Math.min(100, Math.max(0, dim.value * 100))}%`,
                                      }}
                                      transition={{ duration: 0.6, delay: 0.1 }}
                                    />
                                  </div>
                                </div>
                              ))}
                            </div>
                          )}
                        </motion.div>
                      </AnimatePresence>
                    </aside>
                  )}
                </div>
              )}
            </div>

            <AnimatePresence initial={false}>
              {activeExpanded && (
                <motion.div
                  id={`lead-body-${active.id}`}
                  key={`lead-body-${active.id}`}
                  initial={reduceMotion ? false : { height: 0, opacity: 0 }}
                  animate={{ height: "auto", opacity: 1 }}
                  exit={reduceMotion ? undefined : { height: 0, opacity: 0 }}
                  transition={{ duration: 0.32, ease: [0.16, 1, 0.3, 1] }}
                  className="overflow-hidden"
                >
                  {/* 展开后正文收窄到与下面长河同宽：头版一展开，就已经进入长河的阅读栏宽 */}
                  <div className="max-w-[720px] pb-6">
                    <SignalBody
                      item={activeView}
                      loading={details.isLoading(active.id)}
                      error={details.errorOf(active.id)}
                      onRetry={() => details.retry(active.id)}
                      onCollapse={() => onToggleSignal(active.id)}
                      hideScores
                    />
                  </div>
                </motion.div>
              )}
            </AnimatePresence>
          </div>
        </>
      )}
    </section>
  );
}
