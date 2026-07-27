"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { motion, useReducedMotion, type Variants } from "framer-motion";
import type { BriefRun, ItemSummary } from "@/lib/types";
import type { SignalSort } from "@/lib/queries";
import { useUser } from "@/lib/user";
import { recencyBucket, BUCKETS } from "@/lib/format";
import { BRIEF_ID } from "@/lib/brief";
import { getTitleDisplay } from "@/lib/title";
import { safeHttpUrl } from "@/lib/url";
import BriefCard from "./BriefCard";
import DataError from "./DataError";
import SignalRow from "./SignalRow";

/** 分类 chips 的固定展示顺序；渲染时只保留实际有数据的分类。 */
const CATEGORY_ORDER = ["研究", "产品", "观点", "政策", "行业", "其他", "未分类"];

/** 列表区容器：轻量交错入场，15 条时最后一条仍会在约 0.65s 内启动。 */
const listVariants: Variants = {
  hidden: {},
  show: { transition: { staggerChildren: 0.045, delayChildren: 0.025 } },
};

/** 列表头（速递卡/排序切换/搜索）的入场：淡入 + 上移，0.35s。 */
const headerVariants: Variants = {
  hidden: { opacity: 0, y: 8 },
  show: { opacity: 1, y: 0, transition: { duration: 0.35, ease: [0.16, 1, 0.3, 1] } },
};

/** 加载骨架行：模拟信号行的 meta/标题层次，animate-shimmer 脉动。 */
function SkeletonRows() {
  return (
    <div className="space-y-2 px-3 pt-1" aria-hidden="true">
      {[0, 1, 2, 3].map((i) => (
        <div key={i} className="rounded-card border border-line bg-surface px-3.5 py-3">
          <div className="h-3 w-1/3 rounded bg-surface-2 animate-shimmer" />
          <div className="mt-2.5 h-4 w-5/6 rounded bg-surface-2 animate-shimmer" />
          <div className="mt-2 h-4 w-2/3 rounded bg-surface-2 animate-shimmer" />
        </div>
      ))}
    </div>
  );
}

export default function SignalList({
  signals,
  brief,
  briefPicks,
  personalizedFor,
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
  sortMode,
  onSortModeChange,
  onAddSource,
  onTrackClick,
}: {
  signals: ItemSummary[];
  brief: BriefRun | null;
  briefPicks: ItemSummary[];
  personalizedFor: string | null;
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
  /** 排序切换（全局 / 为我推荐）；仅在翻页视图展示。 */
  sortMode?: SignalSort;
  onSortModeChange?: (mode: SignalSort) => void;
  /** 「＋ 添加信息源」入口，渲染在排序切换旁（登录引导由上层处理）。 */
  onAddSource?: () => void;
  /** 键盘 o/Enter 打开原文前的点击追踪（登录态下由上层注入）。 */
  onTrackClick?: (id: string) => void;
}) {
  const { user, requestLogin } = useUser();
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("全部");
  const searchRef = useRef<HTMLInputElement>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  // 减少动态偏好：跳过入场编排，内容直接落位。
  const reduceMotion = useReducedMotion();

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
    if (brief?.summary_markdown || brief?.brief_zh) ids.push(BRIEF_ID);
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
      // 原生控件、弹层和菜单拥有自己的键盘语义；不能让全局 J/K/方向键穿透到背后的列表。
      const inInteractiveSurface =
        target instanceof HTMLSelectElement ||
        (target.closest("[data-signal-trigger='true']") === null &&
          target.closest("button, a, [role='dialog'], [role='menu'], [role='listbox']") !== null);
      if (inInteractiveSurface) return;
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
        if (url) {
          if (item) onTrackClick?.(item.id);
          window.open(url, "_blank", "noopener,noreferrer");
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [flatIds, selectedId, onSelect, signals, onTrackClick]);

  const clearFilters = () => {
    setQuery("");
    setCategory("全部");
  };

  return (
    <div
      ref={scrollRef}
      className="signal-list-scroll w-full border-b border-line bg-surface md:h-full md:flex-1 md:overflow-y-auto md:border-b-0 md:bg-transparent"
    >
      {/* 列表头：速递卡 / 排序切换 / 搜索分类，入场淡入。 */}
      <motion.div
        variants={headerVariants}
        initial={reduceMotion ? false : "hidden"}
        animate="show"
        className="space-y-3 p-4"
      >
        <div className="flex items-center gap-2 px-0.5">
          <span aria-hidden="true" className="size-1.5 rounded-full bg-success shadow-[0_0_8px_var(--success)] animate-blink" />
          <span className="font-data text-[9px] uppercase tracking-[0.24em] text-ink-3">Signal Stream</span>
          <span aria-hidden="true" className="h-px flex-1 bg-gradient-to-r from-line-2/70 to-transparent" />
          <span className="font-data text-[10px] text-ink-3">
            {String(signals.length).padStart(2, "0")} NODES
          </span>
        </div>
        <BriefCard
          run={brief}
          picks={briefPicks}
          personalizedFor={personalizedFor}
          active={selectedId === BRIEF_ID}
          onSelect={() => onSelect(BRIEF_ID)}
        />
        {briefError && <DataError message={briefError} onRetry={onRetryBrief} compact />}
        {paginated && sortMode && onSortModeChange && (
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5">
            {/* §3.1 排序切换器：顺序固定 [✨ 为我推荐][全局]；为我推荐激活态用品牌渐变底+白字，
                视觉压过全局的朴素 secondary。未登录时为我推荐仍保持渐变 CTA 样式，点击唤起登录。 */}
            <div
              role="group"
              aria-label="排序方式"
              className="inline-flex gap-1 rounded-chip border border-line bg-surface-2 p-[3px]"
            >
              <button
                type="button"
                aria-pressed={sortMode === "personal"}
                aria-disabled={!user}
                title={user ? "按你的画像重排" : "登录后按你的反馈定制排序"}
                onClick={() => {
                  if (!user) {
                    requestLogin();
                    return;
                  }
                  onSortModeChange("personal");
                }}
                className={`inline-flex h-9 items-center gap-1 rounded-chip px-3.5 text-[13px] font-semibold transition-all duration-[180ms] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand ${
                  sortMode === "personal"
                    ? "bg-gradient-brand text-white shadow-sm"
                    : user
                      ? "text-ink-2 hover:text-ink"
                      : "bg-gradient-brand text-white opacity-75"
                }`}
              >
                ✨ 为我推荐
              </button>
              <button
                type="button"
                aria-pressed={sortMode === "global"}
                onClick={() => onSortModeChange("global")}
                className={`inline-flex h-9 items-center rounded-chip border px-3.5 text-[13px] font-semibold transition-all duration-[180ms] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand ${
                  sortMode === "global"
                    ? "border-line bg-surface text-ink shadow-sm"
                    : "border-transparent text-ink-2 hover:text-ink"
                }`}
              >
                全局
              </button>
            </div>
            {onAddSource && (
              <button
                type="button"
                onClick={onAddSource}
                title="订阅你想关注的信息源，只影响你的「为我推荐」"
                className="inline-flex h-9 items-center gap-1 rounded-chip border border-dashed border-brand/50 px-3.5 text-[13px] font-semibold text-brand-ink transition-colors duration-[180ms] hover:bg-brand-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
              >
                ＋ 添加信息源
              </button>
            )}
            {!user && <span className="text-xs text-ink-3">登录后按你的反馈定制排序</span>}
          </div>
        )}
        {!paginated && (
          <>
            <input
              ref={searchRef}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="搜索信号…（按 / 聚焦）"
              aria-label="搜索信号"
              className="w-full rounded-chip border border-line bg-surface-2/60 px-3.5 py-2 text-sm text-ink outline-none transition-colors duration-150 placeholder:text-ink-3 focus-visible:border-brand/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/50"
            />
            <div className="flex flex-wrap gap-1.5">
              {categories.map(({ name, count }) => (
                <button
                  key={name}
                  onClick={() => setCategory(name)}
                  aria-pressed={category === name}
                  className={`rounded-chip px-2.5 py-1 text-xs font-medium transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand ${
                    category === name
                      ? "bg-brand-soft text-brand-ink"
                      : "bg-surface-2 text-ink-2 hover:text-ink"
                  }`}
                >
                  {name} <span className="font-data opacity-60">{count}</span>
                </button>
              ))}
            </div>
          </>
        )}
      </motion.div>

      <div className="pb-8">
        {error && <DataError message={error} onRetry={onRetry} compact />}
        {filtered.length === 0 && loading && !error && <SkeletonRows />}
        {filtered.length === 0 && !loading && !error && (
          <div className="px-4 py-8 text-center text-sm text-ink-3">
            <p>{emptyHint ?? "没有匹配的信号"}</p>
            {!paginated && (query || category !== "全部") && (
              <button
                onClick={clearFilters}
                className="mt-3 rounded-chip border border-line px-3 py-1 text-xs text-ink-2 transition-colors duration-150 hover:bg-surface-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
              >
                清除筛选
              </button>
            )}
          </div>
        )}
        {/* 行区：key 随页码/排序变化重挂载，让每页都有一次入场交错。 */}
        <motion.div
          key={`${paginated ? `p${page}` : "static"}-${sortMode ?? "none"}`}
          variants={listVariants}
          initial={reduceMotion ? false : "hidden"}
          animate="show"
        >
          {BUCKETS.map((b) => {
            const list = groups[b];
            if (!list || list.length === 0) return null;
            return (
              <div key={b}>
                {/* 分组条吸顶：bg 与列表面板同色（surface）+ backdrop-blur，滚动时不透出下方行内容；
                    尾部渐变细线拉开「作战室分区」层次。 */}
                <div className="sticky top-0 z-10 flex items-center gap-2 border-b border-line bg-surface/90 px-4 py-1.5 backdrop-blur">
                  <span className="text-[11px] font-medium tracking-[0.08em] text-ink-3">{b}</span>
                  <span className="font-data text-[11px] text-ink-3/70">{list.length}</span>
                  <span
                    aria-hidden="true"
                    className="h-px flex-1 bg-gradient-to-r from-line to-transparent"
                  />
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
        </motion.div>
        {paginated && (
          <div className="flex items-center justify-center gap-3 px-4 py-4 text-xs">
            <button
              onClick={onPrevPage}
              disabled={page === 0 || loading}
              className="rounded-chip border border-line px-3.5 py-1.5 text-ink-2 transition-colors duration-150 hover:border-line-2 hover:bg-surface-2 hover:text-ink disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-transparent disabled:hover:border-line focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
            >
              ← 上一页
            </button>
            <span className="font-data text-[11px] text-ink-3">第 {page + 1} 页</span>
            <button
              onClick={onNextPage}
              disabled={!hasMore || loading}
              className="rounded-chip border border-line px-3.5 py-1.5 text-ink-2 transition-colors duration-150 hover:border-line-2 hover:bg-surface-2 hover:text-ink disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-transparent disabled:hover:border-line focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
            >
              下一页 →
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
