"use client";

import { useMemo, useState } from "react";
import type { ItemSummary, Run } from "@/lib/types";
import { recencyBucket, BUCKETS } from "@/lib/format";
import BriefCard from "./BriefCard";
import SignalRow from "./SignalRow";

const CATEGORIES = ["全部", "研究", "产品", "观点", "政策", "行业", "其他"];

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

  const filtered = useMemo(
    () =>
      signals.filter((s) => {
        if (category !== "全部" && s.category !== category) return false;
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

  return (
    <div className="w-full border-b border-slate-200 md:h-full md:flex-1 md:overflow-y-auto md:border-b-0 md:border-r dark:border-slate-800">
      <div className="space-y-3 p-4">
        <BriefCard run={brief} />
        <input
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="搜索信号…"
          className="w-full rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-sm outline-none focus:border-slate-400 dark:border-slate-700 dark:bg-slate-900"
        />
        <div className="flex flex-wrap gap-1.5">
          {CATEGORIES.map((c) => (
            <button
              key={c}
              onClick={() => setCategory(c)}
              className={`rounded-full px-2.5 py-1 text-xs transition-colors ${
                category === c
                  ? "bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900"
                  : "bg-slate-100 text-slate-600 hover:bg-slate-200 dark:bg-slate-800 dark:text-slate-300"
              }`}
            >
              {c}
            </button>
          ))}
        </div>
      </div>

      <div className="pb-8">
        {filtered.length === 0 && (
          <p className="px-4 py-8 text-center text-sm text-slate-400">没有匹配的信号</p>
        )}
        {BUCKETS.map((b) => {
          const list = groups[b];
          if (!list || list.length === 0) return null;
          return (
            <div key={b}>
              <div className="bg-slate-50 px-4 py-1.5 text-xs font-medium text-slate-400 dark:bg-slate-800/50">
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
