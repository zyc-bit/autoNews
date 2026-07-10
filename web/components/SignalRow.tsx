"use client";

import { useEffect, useRef } from "react";
import type { ItemSummary } from "@/lib/types";
import { getTitleDisplay } from "@/lib/title";

/** 分类中文名 → 分类色令牌类名。按设计规范 §3 六类色相映射，与筛选 chips 共用一套语义色；未知/未分类归中性色。 */
export const CATEGORY_DOT: Record<string, string> = {
  研究: "bg-cat-research",
  产品: "bg-cat-product",
  观点: "bg-cat-opinion",
  政策: "bg-cat-policy",
  行业: "bg-cat-industry",
  其他: "bg-cat-neutral",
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
  const ref = useRef<HTMLButtonElement>(null);

  // 键盘导航切换选中时，让选中行保持在可视区内（scroll-mt 避开吸顶分组头）。
  useEffect(() => {
    if (active) ref.current?.scrollIntoView({ block: "nearest" });
  }, [active]);

  const title = getTitleDisplay(item);
  const category = item.category ?? "未分类";

  return (
    <button
      ref={ref}
      onClick={() => onSelect(item.id)}
      aria-current={active}
      className={`block w-full scroll-mt-9 border-b border-l-2 border-line px-4 py-3 text-left transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-brand ${
        active
          ? "border-l-brand bg-brand-soft"
          : "border-l-transparent hover:bg-surface-2"
      }`}
    >
      {/* 中文标题为主视觉：默认 ink，选中态转品牌色，已读态灰化为 ink-3 以保持已读/未读区分明显。 */}
      <span
        className={`line-clamp-2 text-[15px] font-medium leading-snug ${
          active ? "text-brand-ink" : read ? "text-ink-3" : "text-ink"
        }`}
      >
        {title.primary}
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
      {/* 元信息行：分类名用 ink-2（比来源/分数稍强，呼应色点），来源与分数用 ink-3。 */}
      <span className="mt-1.5 flex items-center gap-1.5 text-xs text-ink-3">
        <span className={`size-1.5 shrink-0 rounded-full ${CATEGORY_DOT[category] ?? "bg-cat-neutral"}`} />
        <span className="shrink-0 text-ink-2">{category}</span>
        {item.source && <span className="truncate">· {item.source}</span>}
        {item.total_score != null && (
          <span className="ml-auto shrink-0 tabular-nums">{item.total_score.toFixed(2)}</span>
        )}
      </span>
    </button>
  );
}
