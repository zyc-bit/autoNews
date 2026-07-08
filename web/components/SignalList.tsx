"use client";

import { useMemo, useState } from "react";
import type { ItemSummary, Run } from "@/lib/types";
import { recencyBucket, BUCKETS } from "@/lib/format";
import { BRIEF_ID } from "@/lib/brief";
import BriefCard from "./BriefCard";
import SignalRow from "./SignalRow";

/** 分类 chips 的固定展示顺序；渲染时只保留实际有数据的分类。 */
const CATEGORY_ORDER = ["研究", "产品", "观点", "政策", "行业", "其他", "未分类"];

export default function SignalList({
  signals,
  brief,
  selectedId,
  onSelect,
}: {
  signals: ItemSummary[];
  brief: Run | null;
  selectedId: string | null;
  onSelect: (id: string) => void;
}) {
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("全部");

  const categories = useMemo(() => {
    const counts = new Map<string, number>();
    for (const s of signals) {
      const c = s.category ?? "未分类";
      counts.set(c, (counts.get(c) ?? 0) + 1);
    }
    return [
      { name: "全部", count: signals.length },
      ...CATEGORY_ORDER.filter((c) => counts.has(c)).map((c) => ({
        name: c,
        count: counts.get(c)!,
      })),
    ];
  }, [signals]);

  const filtered = useMemo(
    () =>
      signals.filter((s) => {
        if (category !== "全部" && (s.category ?? "未分类") !== category) return false;
        if (query) {
          const hay = `${s.title_zh ?? ""} ${s.title} ${s.summary_zh ?? ""}`.toLowerCase();
          if (!hay.includes(query.toLowerCase())) return false;
        }
        return true;
      }),
    [signals, query, category],
  );

  const groups = useMemo(() => {
    const m: Record<string, ItemSummary[]> = {};
    for (const s of filtered) {
      const b = recencyBucket(s.report_date);
      (m[b] ||= []).push(s);
    }
    return m;
  }, [filtered]);

  const clearFilters = () => {
    setQuery("");
    setCategory("全部");
  };

  return (
    <div className="w-full border-b border-slate-200 md:h-full md:flex-1 md:overflow-y-auto md:border-b-0 md:border-r dark:border-slate-800">
      <div className="space-y-3 p-4">
        <BriefCard run={brief} active={selectedId === BRIEF_ID} onSelect={() => onSelect(BRIEF_ID)} />
        <input
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="搜索信号…"
          aria-label="搜索信号"
          className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-sm outline-none focus:border-slate-400 dark:border-slate-700 dark:bg-slate-900"
        />
        <div className="flex flex-wrap gap-1.5">
          {categories.map(({ name, count }) => (
            <button
              key={name}
              onClick={() => setCategory(name)}
              aria-pressed={category === name}
              className={`rounded-full px-2.5 py-1 text-xs transition-colors ${
                category === name
                  ? "bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900"
                  : "bg-slate-100 text-slate-600 hover:bg-slate-200 dark:bg-slate-800 dark:text-slate-300"
              }`}
            >
              {name} <span className="tabular-nums opacity-55">{count}</span>
            </button>
          ))}
        </div>
      </div>

      <div className="pb-8">
        {filtered.length === 0 && (
          <div className="px-4 py-8 text-center text-sm text-slate-400">
            <p>没有匹配的信号</p>
            <button
              onClick={clearFilters}
              className="mt-3 rounded-md border border-slate-200 px-3 py-1 text-xs text-slate-500 hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
            >
              清除筛选
            </button>
          </div>
        )}
        {BUCKETS.map((b) => {
          const list = groups[b];
          if (!list || list.length === 0) return null;
          return (
            <div key={b}>
              <div className="sticky top-0 z-10 border-b border-slate-200/70 bg-slate-100/90 px-4 py-1.5 text-xs font-medium text-slate-500 backdrop-blur dark:border-slate-800 dark:bg-slate-900/90 dark:text-slate-400">
                {b} · {list.length}
              </div>
              {list.map((s) => (
                <SignalRow key={s.id} item={s} active={s.id === selectedId} onSelect={onSelect} />
              ))}
            </div>
          );
        })}
      </div>
    </div>
  );
}
