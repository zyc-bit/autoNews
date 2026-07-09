"use client";

import { useEffect, useRef } from "react";
import type { ItemSummary } from "@/lib/types";
import { getTitleDisplay } from "@/lib/title";

/** 分类 → 色点，与筛选 chips 共用一套语义色。未分类/未知为灰。 */
export const CATEGORY_DOT: Record<string, string> = {
  研究: "bg-sky-500",
  产品: "bg-violet-500",
  观点: "bg-amber-500",
  政策: "bg-rose-500",
  行业: "bg-cyan-500",
  其他: "bg-slate-400",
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
      className={`block w-full scroll-mt-9 border-b border-l-2 border-slate-200/80 px-4 py-3 text-left transition-colors dark:border-slate-800/80 ${
        active
          ? "border-l-indigo-500 bg-indigo-50/80 shadow-[inset_0_1px_0_rgb(255_255_255_/_0.75)] dark:bg-indigo-950/40 dark:shadow-none"
          : "border-l-transparent bg-white/70 hover:bg-slate-100/80 dark:bg-slate-950/20 dark:hover:bg-slate-800/50"
      }`}
    >
      <span
        className={`line-clamp-2 text-sm leading-snug ${
          read && !active
            ? "text-slate-400 dark:text-slate-500"
            : "text-slate-800 dark:text-slate-200"
        }`}
      >
        {title.primary}
      </span>
      {title.original && (
        <span
          className={`mt-1 block truncate text-sm leading-snug ${
            read && !active
              ? "text-slate-400/80 dark:text-slate-500/80"
              : "text-slate-500 dark:text-slate-400"
          }`}
        >
          原题：{title.original}
        </span>
      )}
      <span className="mt-1 flex items-center gap-1.5 text-xs text-slate-400 dark:text-slate-500">
        <span
          className={`size-1.5 shrink-0 rounded-full ${CATEGORY_DOT[category] ?? "bg-slate-300 dark:bg-slate-600"}`}
        />
        <span className="shrink-0">{category}</span>
        {item.source && <span className="truncate">· {item.source}</span>}
        {item.total_score != null && (
          <span className="ml-auto shrink-0 text-[10px] tabular-nums">
            {item.total_score.toFixed(2)}
          </span>
        )}
      </span>
    </button>
  );
}
