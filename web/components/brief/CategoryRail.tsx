"use client";

// 长河左侧的栏目标签栏（报纸的「版面/desk」）：全部 / 研究 / 产品 / 观点 / 政策 / 行业。
// 报头那一行管的是「看哪个领域」（topic，内容方向），这里管的是「看哪一类」
// （category，内容体裁），两者可以叠加，互不替代。
//
// 桌面竖排常驻在长河左边并吸顶跟随；窄屏没有那条空白栏，退化成长河顶部的一行
// 横向滑动 chips。

import { motion } from "framer-motion";
import { categoryDotClass, type CategoryCount } from "@/lib/brief/category";

export default function CategoryRail({
  categories,
  totalCount,
  active,
  onChange,
  layout = "rail",
}: {
  categories: CategoryCount[];
  /** 「全部」的条数。 */
  totalCount: number;
  /** null = 全部。 */
  active: string | null;
  onChange: (category: string | null) => void;
  layout?: "rail" | "chips";
}) {
  if (categories.length === 0) return null;

  const entries: Array<{ key: string; name: string; value: string | null; count: number }> = [
    { key: "__all__", name: "全部", value: null, count: totalCount },
    ...categories.map((entry) => ({
      key: entry.name,
      name: entry.name,
      value: entry.name,
      count: entry.count,
    })),
  ];

  if (layout === "chips") {
    return (
      <nav
        aria-label="栏目筛选"
        className="flex gap-1.5 overflow-x-auto pb-1 [-ms-overflow-style:none] [scrollbar-width:none] lg:hidden [&::-webkit-scrollbar]:hidden"
      >
        {entries.map((entry) => {
          const on = entry.value === active;
          return (
            <button
              key={entry.key}
              type="button"
              aria-pressed={on}
              onClick={() => onChange(on && entry.value !== null ? null : entry.value)}
              className={`inline-flex shrink-0 items-center gap-1.5 rounded-chip border px-2.5 py-1 text-[12px] transition-colors duration-150 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand ${
                on
                  ? "border-brand/40 bg-brand-soft text-brand-ink"
                  : "border-line text-ink-2 hover:border-line-2 hover:text-ink"
              }`}
            >
              {entry.value && (
                <span
                  aria-hidden="true"
                  className={`size-1.5 shrink-0 rounded-full ${categoryDotClass(entry.value)}`}
                />
              )}
              {entry.name}
              <span className="font-data text-[10.5px] text-ink-3">{entry.count}</span>
            </button>
          );
        })}
      </nav>
    );
  }

  return (
    <nav aria-label="栏目筛选" className="sticky top-[112px]">
      <div className="mb-2 pl-3 font-data text-[9px] uppercase tracking-[0.2em] text-ink-3">Desk</div>
      <ul className="space-y-0.5">
        {entries.map((entry) => {
          const on = entry.value === active;
          return (
            <li key={entry.key}>
              <button
                type="button"
                aria-pressed={on}
                onClick={() => onChange(on && entry.value !== null ? null : entry.value)}
                className={`relative flex w-full items-center gap-2 rounded-md py-1.5 pl-3 pr-2 text-left text-[13px] transition-colors duration-150 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand ${
                  on ? "font-semibold text-brand-ink" : "text-ink-2 hover:bg-surface-2/50 hover:text-ink"
                }`}
              >
                {on && (
                  <motion.span
                    layoutId="category-marker"
                    aria-hidden="true"
                    className="absolute inset-y-1 left-0 w-[2px] rounded-full bg-gradient-brand"
                    transition={{ type: "spring", stiffness: 420, damping: 38 }}
                  />
                )}
                {entry.value ? (
                  <span
                    aria-hidden="true"
                    className={`size-1.5 shrink-0 rounded-full ${categoryDotClass(entry.value)}`}
                  />
                ) : (
                  <span aria-hidden="true" className="size-1.5 shrink-0" />
                )}
                <span className="min-w-0 flex-1 truncate">{entry.name}</span>
                <span className="shrink-0 font-data text-[11px] text-ink-3">{entry.count}</span>
              </button>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
