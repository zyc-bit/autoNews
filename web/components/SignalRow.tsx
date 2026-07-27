"use client";

import { useEffect, useRef } from "react";
import { motion, type Variants } from "framer-motion";
import type { ItemSummary } from "@/lib/types";
import { getTitleDisplay } from "@/lib/title";
import { relativeTime } from "@/lib/format";
import { useUser } from "@/lib/user";
import FeedbackButtons from "./FeedbackButtons";

/** 分类中文名 → 分类 chip 配色（cat 色 12% 透明度底 + cat 色字，设计规范 §3.2）；未知/未分类归中性色。 */
export const CATEGORY_CHIP: Record<string, string> = {
  研究: "bg-cat-research/12 text-cat-research",
  产品: "bg-cat-product/12 text-cat-product",
  观点: "bg-cat-opinion/12 text-cat-opinion",
  政策: "bg-cat-policy/12 text-cat-policy",
  行业: "bg-cat-industry/12 text-cat-industry",
  其他: "bg-cat-neutral/12 text-cat-neutral",
};

/** 分数色阶徽标（设计规范 §2.1）：≥0.65 success；0.45–0.65 brand；<0.45 ink-3。 */
function scoreBadgeClass(score: number): string {
  if (score >= 0.65) return "bg-success/10 text-success";
  if (score >= 0.45) return "bg-brand/10 text-brand";
  return "bg-surface-2 text-ink-3";
}

/** 行入场：opacity 0→1 + y 10→0；由 SignalList 的 stagger 容器统一编排（0.12s 交错）。 */
const rowVariants: Variants = {
  hidden: { opacity: 0, y: 10 },
  show: { opacity: 1, y: 0, transition: { duration: 0.4, ease: [0.16, 1, 0.3, 1] } },
};

function CommentIcon() {
  return (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.4" aria-hidden="true" className="size-3.5">
      <path d="M3 4.2h14v9.1H8.2L4.4 16v-2.7H3V4.2Z" strokeLinejoin="round" />
      <path d="M6.2 8.7h7.6" strokeLinecap="round" opacity=".65" />
    </svg>
  );
}

function StarIcon({ filled }: { filled: boolean }) {
  return (
    <svg viewBox="0 0 20 20" fill={filled ? "currentColor" : "none"} stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" aria-hidden="true" className="size-4">
      <path d="m10 2.4 2.28 4.62 5.1.74-3.69 3.6.87 5.08L10 14.04l-4.56 2.4.87-5.08-3.69-3.6 5.1-.74L10 2.4Z" />
    </svg>
  );
}

export default function SignalRow({
  item,
  active,
  read = false,
  onSelect,
}: {
  item: ItemSummary;
  active: boolean;
  read?: boolean;
  onSelect: (id: string) => void;
}) {
  const ref = useRef<HTMLElement>(null);
  const { favorites, toggleFavorite } = useUser();
  const favOn = favorites.has(item.id);

  // 键盘导航切换选中时，让选中行保持在可视区内（scroll-mt 避开吸顶分组头）。
  useEffect(() => {
    if (active) ref.current?.scrollIntoView({ block: "nearest" });
  }, [active]);

  const title = getTitleDisplay(item);
  const category = item.category ?? "未分类";

  return (
    // 整卡打开详情的透明 button 与反馈按钮互为兄弟，不再使用 role=button 包裹原生按钮。
    // 内容层 pointer-events:none，让点击落到整卡按钮；行尾操作重新开启 pointer-events。
    <motion.article
      ref={ref}
      variants={rowVariants}
      data-active={active}
      className={`signal-card interactive-lift relative mx-3 mb-2 block scroll-mt-10 overflow-hidden rounded-card border px-3.5 py-3 text-left transition-all duration-[180ms] ${
        active
          ? "border-brand/45 bg-brand-soft shadow-[0_0_0_1px_color-mix(in_srgb,var(--brand)_12%,transparent),0_12px_36px_-22px_var(--brand)]"
          : "border-line bg-surface/75 hover:border-brand/30 hover:shadow-card"
      }`}
    >
      <button
        type="button"
        data-signal-trigger="true"
        aria-label={`查看信号：${title.primary}`}
        aria-current={active}
        onClick={() => onSelect(item.id)}
        className="peer absolute inset-0 z-10 cursor-pointer rounded-card focus-visible:outline-none"
      />
      <span
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 z-40 rounded-card opacity-0 ring-2 ring-inset ring-brand peer-focus-visible:opacity-100"
      />
      {/* 选中态：左侧 3px 渐变指示条（设计规范 §3.2） */}
      {active && (
        <motion.span
          layoutId="active-signal-indicator"
          aria-hidden="true"
          className="absolute bottom-2.5 -left-px top-2.5 z-30 w-[3px] rounded-full bg-gradient-brand"
          transition={{ type: "spring", stiffness: 420, damping: 38 }}
        />
      )}
      <div className="pointer-events-none relative z-20">
      {/* 顶部 meta 行：分类 chip · 探索 · 来源 · 相对时间；右侧分数色阶徽标（font-data）。 */}
      <span className="flex items-center gap-1.5 text-xs text-ink-3">
        <span
          className={`shrink-0 rounded-chip px-1.5 py-px text-[11px] font-medium ${
            CATEGORY_CHIP[category] ?? "bg-cat-neutral/12 text-cat-neutral"
          }`}
        >
          {category}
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
            title="来自你订阅的信息源，只影响你的「为我推荐」"
          >
            我的订阅
          </span>
        )}
        {item.source && <span className="shrink-0 truncate text-ink-2">{item.source}</span>}
        <span className="shrink-0 font-data text-[11px]">· {relativeTime(item.report_date)}</span>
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
      {/* 标题：未读 ink/600 + 左侧 brand 小圆点（带微光）；已读 ink-3/500（§2.3 列表标题 15px）。 */}
      <span className="mt-1.5 flex items-start gap-1.5">
        {!read && (
          <span
            aria-hidden="true"
            className="mt-[9px] size-1 shrink-0 rounded-full bg-brand shadow-[0_0_6px_var(--brand)]"
          />
        )}
        <span
          className={`line-clamp-2 text-[15px] leading-[1.55] ${
            read ? "font-medium text-ink-3" : "font-semibold text-ink"
          }`}
        >
          {title.primary}
        </span>
      </span>
      {title.original && (
        <span
          className={`mt-0.5 block truncate text-[13px] leading-snug text-ink-3 ${
            read && !active ? "opacity-70" : ""
          }`}
        >
          原题：{title.original}
        </span>
      )}
      {/* 行尾：左侧评论数徽章（>0 才显示，克制弱化）；右侧 👍/👎 计数 + ⭐ 收藏 28px 图标按钮。 */}
      <span className="mt-1.5 flex items-center gap-1">
        {item.comment_count > 0 && (
          <span
            className="inline-flex h-7 items-center gap-1 rounded-md px-1.5 text-[11px] text-ink-3"
            title={`${item.comment_count} 条评论`}
          >
            <CommentIcon />
            <span className="font-data">{item.comment_count}</span>
          </span>
        )}
        <span className="pointer-events-auto ml-auto inline-flex items-center gap-1">
          <FeedbackButtons item={item} size="sm" />
          <button
            type="button"
            aria-pressed={favOn}
            title={favOn ? "取消收藏" : "收藏"}
            onClick={(e) => {
              e.stopPropagation();
              toggleFavorite(item.id);
            }}
            className={`inline-flex size-7 items-center justify-center rounded-md text-[13px] transition-colors duration-[180ms] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand ${
              favOn ? "text-gold" : "text-ink-3 hover:bg-surface-2 hover:text-gold"
            }`}
          >
            <StarIcon filled={favOn} />
          </button>
        </span>
      </span>
      </div>
    </motion.article>
  );
}
