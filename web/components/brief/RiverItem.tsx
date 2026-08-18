"use client";

// 长河里的一条信号。折叠态没有卡片容器——只有一条底边线和 hover 时的淡底，
// 与上区头版的线条语言保持一致；点标题原地展开，页面不跳转、滚动位置不丢。

import { useEffect, useRef } from "react";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import type { Item, ItemSummary } from "@/lib/brief/types";
import { categoryChipClass, scoreTones, HOT_SCORE } from "@/lib/brief/category";
import { relativeTime } from "@/lib/shared/format";
import { getTitleDisplay } from "@/lib/brief/title";
import { useUser } from "@/lib/auth/user";
import FeedbackButtons from "./FeedbackButtons";
import RemoteImage, { imageAltForContext, remoteImageFit } from "./RemoteImage";
import SignalBody from "./SignalBody";
import CommentPreview from "./CommentPreview";

function StarIcon({ filled }: { filled: boolean }) {
  return (
    <svg
      viewBox="0 0 20 20"
      fill={filled ? "currentColor" : "none"}
      stroke="currentColor"
      strokeWidth="1.4"
      strokeLinejoin="round"
      aria-hidden="true"
      className="size-4"
    >
      <path d="m10 2.4 2.28 4.62 5.1.74-3.69 3.6.87 5.08L10 14.04l-4.56 2.4.87-5.08-3.69-3.6 5.1-.74L10 2.4Z" />
    </svg>
  );
}

function CommentIcon() {
  return (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.4" aria-hidden="true" className="size-3.5">
      <path d="M3 4.2h14v9.1H8.2L4.4 16v-2.7H3V4.2Z" strokeLinejoin="round" />
      <path d="M6.2 8.7h7.6" strokeLinecap="round" opacity=".65" />
    </svg>
  );
}

export default function RiverItem({
  item,
  detail,
  expanded,
  read,
  detailLoading = false,
  detailError = null,
  onToggle,
  onRetryDetail,
}: {
  item: ItemSummary;
  detail?: Item;
  expanded: boolean;
  read: boolean;
  detailLoading?: boolean;
  detailError?: string | null;
  onToggle: (id: string) => void;
  onRetryDetail: (id: string) => void;
}) {
  const { favorites, toggleFavorite } = useUser();
  const ref = useRef<HTMLElement>(null);
  const reduceMotion = useReducedMotion();
  const favOn = favorites.has(item.id);
  const title = getTitleDisplay(item);
  const score = item.total_score;
  const hot = score != null && score >= HOT_SCORE;

  // 展开后条目会长高很多；若标题已经被顶出视口上沿，把它拉回来再展开内容，
  // 否则读者会盯着一段不知从哪冒出来的正文。
  useEffect(() => {
    if (!expanded) return;
    const node = ref.current;
    if (!node) return;
    // 115 ≈ 吸顶报头（刊头行 + 栏目导航 + 进度线）的高度。
    const top = node.getBoundingClientRect().top;
    if (top < 115 || top > window.innerHeight - 120) {
      node.scrollIntoView({ behavior: reduceMotion ? "auto" : "smooth", block: "start" });
    }
  }, [expanded, reduceMotion]);

  // 展开态合并全字段（详情到位前先用列表的轻量字段渲染）。
  const view = detail ? { ...item, ...detail } : item;

  return (
    <article
      ref={ref}
      id={`signal-${item.id}`}
      data-expanded={expanded}
      data-hot={hot}
      data-river-item={item.id}
      className="river-item scroll-mt-[120px] px-0 py-4"
    >
      <div className="flex items-center gap-1.5 text-xs text-ink-3">
        <span
          className={`shrink-0 rounded-chip px-2 py-0.5 text-[11px] font-medium ${categoryChipClass(item.category)}`}
        >
          {item.category ?? "未分类"}
        </span>
        {item.explore && (
          <span
            className="shrink-0 rounded-chip border border-accent/40 px-1.5 py-px text-[10px] font-medium text-accent"
            title="探索位：低于阈值的随机插入，帮系统发现你的新兴趣"
          >
            ✦ 探索
          </span>
        )}
        {item.personal && (
          <span
            className="shrink-0 rounded-chip bg-brand/10 px-1.5 py-px text-[10px] font-medium text-brand"
            title={
              item.personalization_reasons.length > 0
                ? item.personalization_reasons.join("；")
                : "来自你的明确订阅，只影响你的「我的专属内容」"
            }
          >
            {item.personal_origin === "interest" ? "我的检索" : "我的订阅"}
          </span>
        )}
        {!item.personal && item.personal_origin === "profile" && (
          <span
            className="shrink-0 rounded-chip border border-brand/30 px-1.5 py-px text-[10px] font-medium text-brand"
            title={
              item.personalization_reasons.length > 0
                ? item.personalization_reasons.join("；")
                : "根据你的画像与反馈为你推荐"
            }
          >
            为我推荐
          </span>
        )}
        <span className="ml-auto shrink-0 truncate pl-2 text-[12px]">
          {item.source ? `${item.source} · ` : ""}
          {relativeTime(item.report_date)}
        </span>
      </div>

      <div className="mt-2 flex items-start gap-3.5 sm:gap-4">
        <div className="min-w-0 flex-1">
          <h3>
            <button
              type="button"
              data-river-trigger={item.id}
              aria-expanded={expanded}
              aria-controls={`signal-body-${item.id}`}
              onClick={() => onToggle(item.id)}
              className={`block w-full rounded-md text-left text-[17px] font-semibold leading-[1.45] transition-colors duration-150 hover:text-brand-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand ${
                read && !expanded ? "text-ink-2" : "text-ink"
              }`}
            >
              {!read && (
                <span
                  aria-hidden="true"
                  className="mr-2 inline-block size-1.5 -translate-y-0.5 rounded-full bg-brand shadow-[0_0_6px_var(--brand)]"
                />
              )}
              {title.primary}
            </button>
          </h3>

          {item.summary_zh && (
            <p
              className={`mt-1.5 text-[13.5px] leading-[1.7] text-ink-2 ${expanded ? "" : "line-clamp-2"}`}
            >
              {item.summary_zh}
            </p>
          )}
        </div>

        <RemoteImage
          src={item.image_url}
          alt={imageAltForContext(item.image_alt, title.primary, title.original)}
          fit={remoteImageFit(item.source_type, item.image_source)}
          className="w-[88px] sm:w-[112px]"
        />
      </div>

      {!expanded &&
        item.comment_count > 0 &&
        item.comment_preview &&
        item.comment_preview.length > 0 && (
          <CommentPreview comments={item.comment_preview} totalCount={item.comment_count} />
        )}

      <div className="mt-3 flex flex-wrap items-center gap-1.5">
        <FeedbackButtons item={item} size="sm" />
        <button
          type="button"
          aria-pressed={favOn}
          title={favOn ? "取消收藏" : "收藏"}
          onClick={() => toggleFavorite(item.id)}
          className={`inline-flex size-7 items-center justify-center rounded-md transition-colors duration-150 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand ${
            favOn ? "text-gold" : "text-ink-3 hover:bg-surface-2 hover:text-gold"
          }`}
        >
          <StarIcon filled={favOn} />
        </button>
        {item.comment_count > 0 && (
          <span
            className="inline-flex h-7 items-center gap-1 px-1 text-[11px] text-ink-3"
            title={`${item.comment_count} 条评论`}
          >
            <CommentIcon />
            <span className="font-data">{item.comment_count}</span>
          </span>
        )}
        <span className="flex-1" />
        {score != null && (
          <span className="flex items-baseline gap-1" title="综合评分（0–1）">
            <span className={`font-data text-[18px] font-bold leading-none ${scoreTones(score).text}`}>
              {score.toFixed(2)}
            </span>
            <span className="font-data text-[10px] text-ink-3">/1</span>
          </span>
        )}
        <button
          type="button"
          onClick={() => onToggle(item.id)}
          aria-hidden="true"
          tabIndex={-1}
          className="ml-2 text-[12.5px] font-medium text-ink-3 transition-colors duration-150 hover:text-brand-ink"
        >
          {expanded ? "收起 ↑" : "展开 ↓"}
        </button>
      </div>

      <AnimatePresence initial={false}>
        {expanded && (
          <motion.div
            id={`signal-body-${item.id}`}
            key="body"
            initial={reduceMotion ? false : { height: 0, opacity: 0 }}
            animate={{ height: "auto", opacity: 1 }}
            exit={reduceMotion ? undefined : { height: 0, opacity: 0 }}
            transition={{ duration: 0.32, ease: [0.16, 1, 0.3, 1] }}
            className="overflow-hidden"
          >
            <SignalBody
              item={view}
              loading={detailLoading}
              error={detailError}
              onRetry={() => onRetryDetail(item.id)}
              onCollapse={() => onToggle(item.id)}
            />
          </motion.div>
        )}
      </AnimatePresence>
    </article>
  );
}
