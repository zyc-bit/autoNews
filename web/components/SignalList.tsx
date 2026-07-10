"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import type { BriefRun, ItemSummary } from "@/lib/types";
import { recencyBucket, BUCKETS } from "@/lib/format";
import { BRIEF_ID } from "@/lib/brief";
import { getTitleDisplay } from "@/lib/title";
import { safeHttpUrl } from "@/lib/url";
import BriefCard from "./BriefCard";
import DataError from "./DataError";
import SignalRow from "./SignalRow";

/** 分类 chips 的固定展示顺序；渲染时只保留实际有数据的分类。 */
const CATEGORY_ORDER = ["研究", "产品", "观点", "政策", "行业", "其他", "未分类"];

export default function SignalList({
  signals,
  brief,
  selectedId,
  onSelect,
  readIds,
  emptyHint,
  paginated = false,
  page = 0,
  hasMore = false,
  loading = false,
  onPrevPage,
  onNextPage,
  error,
  onRetry,
  briefError,
  onRetryBrief,
}: {
  signals: ItemSummary[];
  brief: BriefRun | null;
  selectedId: string | null;
  onSelect: (id: string) => void;
  readIds?: Set<string>;
  emptyHint?: string;
  /** 翻页视图：隐藏搜索/分类（否则只能筛当前页，容易造成"明明有结果却显示无匹配"），改为翻页控件。 */
  paginated?: boolean;
  page?: number;
  hasMore?: boolean;
  loading?: boolean;
  onPrevPage?: () => void;
  onNextPage?: () => void;
  error?: string | null;
  onRetry?: () => void;
  briefError?: string | null;
  onRetryBrief?: () => void;
}) {
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("全部");
  const searchRef = useRef<HTMLInputElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);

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

  const filtered = useMemo(() => {
    if (paginated) return signals;
    return signals.filter((s) => {
      if (category !== "全部" && (s.category ?? "未分类") !== category) return false;
      if (query) {
        const hay = `${getTitleDisplay(s).searchText} ${s.summary_zh ?? ""}`.toLowerCase();
        if (!hay.includes(query.toLowerCase())) return false;
      }
      return true;
    });
  }, [signals, query, category, paginated]);

  const groups = useMemo(() => {
    const m: Record<string, ItemSummary[]> = {};
    for (const s of filtered) {
      const b = recencyBucket(s.report_date);
      (m[b] ||= []).push(s);
    }
    return m;
  }, [filtered]);

  /** 键盘导航用的可见顺序：速递入口在最前，然后按分组展开。 */
  const flatIds = useMemo(() => {
    const ids: string[] = [];
    if (brief?.summary_markdown) ids.push(BRIEF_ID);
    for (const b of BUCKETS) for (const s of groups[b] ?? []) ids.push(s.id);
    return ids;
  }, [groups, brief]);

  // 翻页替换整页内容后回到顶部，避免停留在上一页的滚动位置。
  useEffect(() => {
    if (paginated) scrollRef.current?.scrollTo(0, 0);
  }, [paginated, page]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement;
      const inInput =
        target instanceof HTMLInputElement ||
        target instanceof HTMLTextAreaElement ||
        target.isContentEditable;
      if (inInput) {
        if (e.key === "Escape") {
          setQuery("");
          (target as HTMLInputElement).blur();
        }
        return;
      }
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "/") {
        e.preventDefault();
        searchRef.current?.focus();
        return;
      }
      if (e.key === "Escape") {
        setQuery("");
        return;
      }
      if (e.key === "ArrowDown" || e.key === "j" || e.key === "ArrowUp" || e.key === "k") {
        e.preventDefault();
        const idx = selectedId ? flatIds.indexOf(selectedId) : -1;
        const nextIdx =
          e.key === "ArrowDown" || e.key === "j"
            ? Math.min(idx + 1, flatIds.length - 1)
            : Math.max(idx - 1, 0);
        const next = flatIds[nextIdx];
        if (next) onSelect(next);
        return;
      }
      if ((e.key === "Enter" || e.key === "o") && selectedId && selectedId !== BRIEF_ID) {
        // 焦点在按钮上的 Enter 交给原生 click，避免双重动作
        if (e.key === "Enter" && target.closest("button")) return;
        const item = signals.find((s) => s.id === selectedId);
        const url = safeHttpUrl(item?.url);
        if (url) window.open(url, "_blank", "noopener,noreferrer");
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [flatIds, selectedId, onSelect, signals]);

  const clearFilters = () => {
    setQuery("");
    setCategory("全部");
  };

  return (
    <div
      ref={scrollRef}
      className="signal-list-scroll w-full border-b border-line bg-surface md:h-full md:flex-1 md:overflow-y-auto md:border-b-0"
    >
      <div className="space-y-3 p-4">
        <BriefCard run={brief} active={selectedId === BRIEF_ID} onSelect={() => onSelect(BRIEF_ID)} />
        {briefError && <DataError message={briefError} onRetry={onRetryBrief} compact />}
        {!paginated && (
          <>
            <input
              ref={searchRef}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="搜索信号…（按 / 聚焦）"
              aria-label="搜索信号"
              className="w-full rounded-lg border border-line bg-surface px-3 py-1.5 text-sm text-ink outline-none transition-colors duration-150 placeholder:text-ink-3 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
            />
            <div className="flex flex-wrap gap-1.5">
              {categories.map(({ name, count }) => (
                <button
                  key={name}
                  onClick={() => setCategory(name)}
                  aria-pressed={category === name}
                  className={`rounded-full px-2.5 py-1 text-xs font-medium transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand ${
                    category === name
                      ? "bg-brand-soft text-brand-ink"
                      : "bg-surface-2 text-ink-2 hover:text-ink"
                  }`}
                >
                  {name} <span className="tabular-nums opacity-60">{count}</span>
                </button>
              ))}
            </div>
          </>
        )}
      </div>

      <div className="pb-8">
        {error && <DataError message={error} onRetry={onRetry} compact />}
        {filtered.length === 0 && loading && !error && (
          <div className="px-4 py-8 text-center text-sm text-ink-3">加载中…</div>
        )}
        {filtered.length === 0 && !loading && !error && (
          <div className="px-4 py-8 text-center text-sm text-ink-3">
            <p>{emptyHint ?? "没有匹配的信号"}</p>
            {!paginated && (query || category !== "全部") && (
              <button
                onClick={clearFilters}
                className="mt-3 rounded-md border border-line px-3 py-1 text-xs text-ink-2 transition-colors duration-150 hover:bg-surface-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
              >
                清除筛选
              </button>
            )}
          </div>
        )}
        {BUCKETS.map((b) => {
          const list = groups[b];
          if (!list || list.length === 0) return null;
          return (
            <div key={b}>
              {/* 分组条吸顶：bg 与列表面板同色（surface）+ backdrop-blur，滚动时不透出下方行内容。 */}
              <div className="sticky top-0 z-10 border-b border-line bg-surface/90 px-4 py-1.5 text-xs font-medium tracking-wide text-ink-3 backdrop-blur">
                {b} · {list.length}
              </div>
              {list.map((s) => (
                <SignalRow
                  key={`${s.report_date}:${s.id}`}
                  item={s}
                  active={s.id === selectedId}
                  read={readIds?.has(s.id) ?? false}
                  onSelect={onSelect}
                />
              ))}
            </div>
          );
        })}
        {paginated && (
          <div className="flex items-center justify-center gap-3 px-4 py-4 text-xs">
            <button
              onClick={onPrevPage}
              disabled={page === 0 || loading}
              className="rounded-md border border-line px-3 py-1.5 text-ink-2 transition-colors duration-150 hover:bg-surface-2 hover:text-ink disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-transparent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
            >
              上一页
            </button>
            <span className="tabular-nums text-ink-3">第 {page + 1} 页</span>
            <button
              onClick={onNextPage}
              disabled={!hasMore || loading}
              className="rounded-md border border-line px-3 py-1.5 text-ink-2 transition-colors duration-150 hover:bg-surface-2 hover:text-ink disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-transparent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
            >
              下一页
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
