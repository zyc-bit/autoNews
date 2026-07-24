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
  const ref = useRef<HTMLDivElement>(null);
  const { favorites, toggleFavorite } = useUser();
  const favOn = favorites.has(item.id);

  // 键盘导航切换选中时，让选中行保持在可视区内（scroll-mt 避开吸顶分组头）。
  useEffect(() => {
    if (active) ref.current?.scrollIntoView({ block: "nearest" });
  }, [active]);

  const title = getTitleDisplay(item);
  const category = item.category ?? "未分类";

  return (
    // 外层是 div[role=button] 而非 <button>：行内要嵌 👍/👎/⭐ 按钮，HTML 不允许按钮套按钮。
    // Enter/Space 选中后 stopPropagation，避免冒泡到 SignalList 的全局键 handler（Enter 会误开原文）。
    // motion.div 承接 SignalList 容器的 variants 编排，只在挂载时做入场，后续重渲染不重复动画。
    <motion.div
      ref={ref}
      variants={rowVariants}
      role="button"
      tabIndex={0}
      onClick={() => onSelect(item.id)}
      onKeyDown={(e) => {
        if (e.target !== e.currentTarget) return;
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          e.stopPropagation();
          onSelect(item.id);
        }
      }}
      aria-current={active}
      className={`relative mx-3 mb-2 block cursor-pointer scroll-mt-10 rounded-card border px-3.5 py-3 text-left transition-all duration-[180ms] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-brand ${
        active
          ? "border-brand/40 bg-brand-soft glow-brand"
          : "border-line bg-surface hover:-translate-y-px hover:border-line-2 hover:shadow-card"
      }`}
    >
      {/* 选中态：左侧 3px 渐变指示条（设计规范 §3.2） */}
      {active && (
        <span
          aria-hidden="true"
          className="absolute top-2.5 bottom-2.5 -left-px w-[3px] rounded-full bg-gradient-brand"
        />
      )}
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
            <span aria-hidden="true">💬</span>
            <span className="font-data">{item.comment_count}</span>
          </span>
        )}
        <span className="ml-auto inline-flex items-center gap-1">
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
            ⭐
          </button>
        </span>
      </span>
    </motion.div>
  );
}
