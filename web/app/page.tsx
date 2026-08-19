"use client";

// 主界面 =「上下双区」：
//   上区 = B1 头版——编辑导读 + 唯一头条 + 大号编辑评级，回答「今天最该读什么」；
//   下区 = B3 长河——单栏时间流，点标题原地展开通读，不跳页、不丢滚动位置。
// 两区不重复同一条信号：头条只在头版出现，长河从今天的第二条开始。
// 侧栏与详情栏都已删除，导航能力收进 ⌘K 命令面板 + 长河顶部的一行状态条。

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { BriefRun, ItemSummary } from "@/lib/brief/types";
import {
  DataQueryError,
  getBriefPicks,
  getLatestBrief,
  listFavoriteSignals,
  normalizeQueryError,
  queryErrorMessage,
  type SignalSort,
} from "@/lib/brief/queries";
import { getTopicLabel, TOPICS } from "@/lib/brief/topics";
import { useLocalIdSet } from "@/lib/shared/useLocalIdSet";
import { useSignalDetails } from "@/lib/brief/useSignalDetails";
import { categoryOf, countCategories, type CategoryCount } from "@/lib/brief/category";
import { useSignalRiver } from "@/lib/brief/useSignalRiver";
import { useUser } from "@/lib/auth/user";
import AmbientBackground from "@/components/ui/AmbientBackground";
import LatestBoardPosts from "@/components/board/LatestBoardPosts";
import Broadsheet from "@/components/brief/Broadsheet";
import CategoryRail from "@/components/brief/CategoryRail";
import CommandPalette, { type RiverView } from "@/components/brief/CommandPalette";
import EmptyState from "@/components/ui/EmptyState";
import Masthead from "@/components/brief/Masthead";
import River from "@/components/brief/River";
import RiverItem from "@/components/brief/RiverItem";
import SourceRequestDialog from "@/components/brief/SourceRequestDialog";

/** 头条轮播的条数：多到值得轮播，又不至于把太多今日条目从长河里藏走。 */
const LEAD_COUNT = 4;

type BriefPicksState = {
  key: string | null;
  items: ItemSummary[];
  loading: boolean;
  error: DataQueryError | null;
};

export default function Home() {
  const { user, authLoading, requestLogin, favorites, trackClick, trackExpand } = useUser();

  const [brief, setBrief] = useState<BriefRun | null>(null);
  const [briefLoading, setBriefLoading] = useState(true);
  const [briefError, setBriefError] = useState<DataQueryError | null>(null);
  const [briefOpen, setBriefOpen] = useState(false);
  const [briefPicksState, setBriefPicksState] = useState<BriefPicksState>({
    key: null,
    items: [],
    loading: false,
    error: null,
  });

  const [view, setView] = useState<RiverView>("all");
  const [topicId, setTopicId] = useState<string | null>(null);
  // 栏目（研究/产品/观点/…）：只筛长河，不影响头版。
  const [category, setCategory] = useState<string | null>(null);
  // 默认「我的专属内容」；未登录时服务端自动回退 global。
  const [sortMode, setSortMode] = useState<SignalSort>("personal");
  // 展开态是全首页互斥的：头条、长河和定位条目共用这一个单选集合。
  const [expandedIds, setExpandedIds] = useState<Set<string>>(new Set());
  // 与 state 同步更新，供连续点击即时判断状态迁移；避免在 React state updater 里执行上报副作用。
  const expandedIdRef = useRef<string | null>(null);
  // 通知/命令面板可能指向当前长河窗口之外的条目，单独钉在长河顶部展示。
  const [focusId, setFocusId] = useState<string | null>(null);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [sourceDialogOpen, setSourceDialogOpen] = useState(false);

  const [starredSignals, setStarredSignals] = useState<ItemSummary[]>([]);
  const [starredOwnerId, setStarredOwnerId] = useState<number | null>(null);
  const [starredLoading, setStarredLoading] = useState(false);
  const [starredError, setStarredError] = useState<DataQueryError | null>(null);
  const [starredRetry, setStarredRetry] = useState(0);

  const userKey = user?.id == null ? null : String(user.id);
  const { ids: readIds, add: markRead } = useLocalIdSet(
    `autonews.read.v1:${userKey ?? "anonymous"}`,
  );
  const details = useSignalDetails(userKey);
  // 栏目不参与数据加载：它只是同一批条目的不同视图，混进来会让计数随点击而变。
  const river = useSignalRiver(sortMode, userKey, view === "all" ? topicId : null);

  // ---------- 每日速递 ----------
  const loadBrief = useCallback(() => {
    setBriefLoading(true);
    setBriefError(null);
    return getLatestBrief()
      .then(setBrief)
      .catch((cause) => setBriefError(normalizeQueryError(cause, "加载每日速递")))
      .finally(() => setBriefLoading(false));
  }, []);

  useEffect(() => {
    let active = true;
    setBriefLoading(true);
    setBriefError(null);
    getLatestBrief()
      .then((value) => {
        if (active) setBrief(value);
      })
      .catch((cause) => {
        if (active) setBriefError(normalizeQueryError(cause, "加载每日速递"));
      })
      .finally(() => {
        if (active) setBriefLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  // 今日精选：登录后严格采用后端 personal 顺序，游客采用 global。
  // 请求状态携带 owner/date，账号切换后的第一次 render 就会拒绝旧 owner 的数据。
  const briefPicksKey =
    !authLoading && brief?.report_date ? `${brief.report_date}:${user?.id ?? "anonymous"}` : null;
  const briefPicks = briefPicksState.key === briefPicksKey ? briefPicksState.items : [];

  useEffect(() => {
    if (authLoading || !brief?.report_date) return;
    let active = true;
    const key = `${brief.report_date}:${user?.id ?? "anonymous"}`;
    setBriefPicksState({ key, items: [], loading: true, error: null });
    getBriefPicks(brief.report_date, user ? "personal" : "global")
      .then((items) => {
        if (active) setBriefPicksState({ key, items, loading: false, error: null });
      })
      .catch((cause) => {
        if (active) {
          setBriefPicksState({
            key,
            items: [],
            loading: false,
            error: normalizeQueryError(cause, "加载今日精选"),
          });
        }
      });
    return () => {
      active = false;
    };
  }, [authLoading, brief?.report_date, user?.id, user]);

  // ---------- 收藏 ----------
  useEffect(() => {
    if (view !== "starred") return;
    if (!user) {
      setStarredSignals([]);
      setStarredOwnerId(null);
      setStarredLoading(false);
      setStarredError(null);
      return;
    }
    let active = true;
    setStarredSignals([]);
    setStarredOwnerId(null);
    setStarredLoading(true);
    setStarredError(null);
    listFavoriteSignals()
      .then((items) => {
        if (active) {
          setStarredSignals(items);
          setStarredOwnerId(user.id);
        }
      })
      .catch((cause) => {
        if (active) setStarredError(normalizeQueryError(cause, "加载收藏"));
      })
      .finally(() => {
        if (active) setStarredLoading(false);
      });
    return () => {
      active = false;
    };
  }, [view, user, favorites, starredRetry]);

  // ---------- 头版 / 长河的条目划分 ----------
  // 头条位是轮播，占用今日排序的前 LEAD_COUNT 条；这几条整体从长河里剔除，
  // 两区永远不会出现同一条信号。
  // 头版只在「全部信号」下出现，且不受栏目筛选影响——它回答的是「今天整体最该读什么」。
  const showBroadsheet = view === "all" && topicId === null;
  const leads = useMemo(() => {
    if (!showBroadsheet) return [];
    const pool = briefPicks.length > 0 ? briefPicks : river.items;
    return pool.slice(0, LEAD_COUNT);
  }, [showBroadsheet, briefPicks, river.items]);
  const leadIds = useMemo(() => new Set(leads.map((item) => item.id)), [leads]);

  // 栏目计数以「长河里真正会出现的条目」为准（先剔除被头版占走的那几条），
  // 否则左栏写着 15 条、长河只有 11 条，对不上。
  // 这份池子与当前选中的栏目无关，所以点栏目只会换视图，数字不会跟着变。
  const isStarredView = view === "starred";
  const riverPool = useMemo(() => {
    const base = isStarredView && starredOwnerId === user?.id ? starredSignals : river.items;
    return leadIds.size > 0 ? base.filter((item) => !leadIds.has(item.id)) : base;
  }, [isStarredView, starredSignals, starredOwnerId, user?.id, river.items, leadIds]);
  const displayCategories = useMemo(() => countCategories(riverPool), [riverPool]);
  const categoryTotal = riverPool.length;
  const riverItems = useMemo(
    () => (category ? riverPool.filter((item) => categoryOf(item) === category) : riverPool),
    [riverPool, category],
  );

  const focusItem = focusId ? details.get(focusId) : undefined;
  const focusVisible =
    focusItem != null &&
    !leadIds.has(focusItem.id) &&
    !riverItems.some((item) => item.id === focusItem.id);

  const expand = useCallback(
    (id: string) => {
      if (expandedIdRef.current !== id) {
        expandedIdRef.current = id;
        setExpandedIds(new Set([id]));
        trackExpand(id);
      }
      details.load(id);
      markRead(id);
    },
    [details, markRead, trackExpand],
  );

  const toggleExpanded = useCallback(
    (id: string) => {
      const expanding = expandedIdRef.current !== id;
      expandedIdRef.current = expanding ? id : null;
      setExpandedIds(expanding ? new Set([id]) : new Set());
      if (expanding) trackExpand(id);
      // 收起时重复调用是无害的（详情层会按缓存/请求中状态去重），同时让快速连续点击
      // 也由同步 ref 决定，不依赖上一帧闭包里的 expandedIds。
      details.load(id);
      markRead(id);
    },
    [details, markRead, trackExpand],
  );

  /** 从导读要点、通知、命令面板打开一条信号：展开它（RiverItem 展开时会自己滚过去）。 */
  const openSignal = useCallback(
    (id: string) => {
      const known = leadIds.has(id) || riverItems.some((item) => item.id === id);
      if (!known) setFocusId(id);
      expand(id);
      // 已在页面上的条目由 RiverItem 的展开 effect 负责滚动；这里只兜住「已经展开过」的情况。
      window.requestAnimationFrame(() => {
        document.getElementById(`signal-${id}`)?.scrollIntoView({ block: "start", behavior: "smooth" });
      });
    },
    [leadIds, riverItems, expand],
  );

  // ⌘K / Ctrl+K 打开命令面板；/ 也打开（长河没有常驻搜索框）。
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      const typing = target?.closest("input, textarea, select, [contenteditable='true']");
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setPaletteOpen(true);
      } else if (event.key === "/" && !typing && !event.metaKey && !event.ctrlKey) {
        event.preventDefault();
        setPaletteOpen(true);
      }
    };
    document.addEventListener("keydown", handler);
    return () => document.removeEventListener("keydown", handler);
  }, []);

  const handleViewChange = (next: RiverView) => {
    setView(next);
    if (next === "starred" && !user) requestLogin();
  };

  /** 报头栏目导航与命令面板共用：选领域时一并退出收藏视图。 */
  const handleTopicChange = (next: string | null) => {
    setTopicId(next);
    setView("all");
  };

  const handleSortChange = (next: SignalSort) => {
    setSortMode(next);
    if (next === "personal" && !user) requestLogin();
  };

  const handleAddSource = () => {
    if (!user) {
      requestLogin();
      return;
    }
    setSourceDialogOpen(true);
  };

  const listLoading = view === "starred" ? starredLoading : river.loading;
  const listError = view === "starred" ? starredError : river.error;
  const retryList =
    view === "starred" ? () => setStarredRetry((value) => value + 1) : river.retry;

  const appIsEmpty =
    view === "all" &&
    topicId === null &&
    !briefLoading &&
    !brief &&
    !river.loading &&
    !river.error &&
    river.items.length === 0;

  const topicLabel = topicId ? (getTopicLabel(topicId) ?? "领域信号") : null;

  return (
    <div className="app-shell relative min-h-screen text-ink">
      <AmbientBackground />
      <Masthead
        reportDate={brief?.report_date ?? null}
        topicId={topicId}
        onTopicChange={handleTopicChange}
        starredActive={view === "starred"}
        onOpenPalette={() => setPaletteOpen(true)}
        onOpenSignal={openSignal}
      />

      <main id="top" className="relative z-10 mx-auto w-full max-w-[1440px] px-4 pb-24 sm:px-7 xl:px-10">
        {/* 学术头版仍是首页第一叙事；社区动态随后出现，并且独立于新闻空态。 */}
        {!appIsEmpty && showBroadsheet && (
          <Broadsheet
            brief={brief}
            briefLoading={briefLoading}
            briefError={briefError ? queryErrorMessage(briefError) : null}
            onRetryBrief={loadBrief}
            picks={briefPicks}
            personalizedFor={user?.nickname ?? null}
            briefOpen={briefOpen}
            onToggleBrief={() => setBriefOpen((value) => !value)}
            leads={leads}
            details={details}
            expandedIds={expandedIds}
            readIds={readIds}
            onToggleSignal={toggleExpanded}
            onOpenSignal={openSignal}
          />
        )}
        {showBroadsheet && <LatestBoardPosts />}

        {appIsEmpty ? (
          <div className="py-20">
            <EmptyState />
          </div>
        ) : (
          <>
            {/* 上下两区之间唯一的一条粗墨线：往下就是长河。
                没有头版（筛选/收藏视图）时不画，否则它会紧贴栏目导航变成一条多余的线。 */}
            {showBroadsheet && <div className="rule-heavy mt-1" aria-hidden="true" />}

            {/* 三列：左栏目栏 + 长河 + 等宽占位（占位让长河严格居中，
                而不是被左栏推偏）。窄屏只剩长河，栏目退化成顶部横向 chips。 */}
            <div className="mt-5 flex w-full justify-center gap-12">
              <aside className="hidden w-[132px] shrink-0 lg:block">
                <CategoryRail
                  categories={displayCategories}
                  totalCount={categoryTotal}
                  active={category}
                  onChange={setCategory}
                />
              </aside>

              <div className="river-rail relative w-full min-w-0 max-w-[720px]">
                <div className="mb-2 lg:hidden">
                  <CategoryRail
                    categories={displayCategories}
                    totalCount={categoryTotal}
                    active={category}
                    onChange={setCategory}
                    layout="chips"
                  />
                </div>
              {/* 长河的一行状态条：视图/筛选/排序都在这里可见可改，
                  命令面板负责快，这一行负责「看得见」。 */}
              <div className="flex flex-wrap items-center gap-x-3 gap-y-2 pb-1 text-[12px] text-ink-3">
                <span className="font-data text-[10px] uppercase tracking-[0.2em] text-ink-3">
                  {view === "starred" ? "Starred" : topicLabel ? "Topic" : "The River"}
                </span>
                {/* 领域筛选态由报头栏目导航的高亮表达，这里不再重复一遍；
                    收藏没有常驻导航入口，所以留一个可见的状态与出口。 */}
                {view === "starred" && (
                  <>
                    <span className="rounded-chip bg-gold/10 px-2 py-0.5 text-[11px] font-medium text-gold">
                      我的收藏
                    </span>
                    <button
                      type="button"
                      onClick={() => handleViewChange("all")}
                      className="text-ink-3 underline decoration-line-2 underline-offset-4 transition-colors duration-150 hover:text-brand-ink"
                    >
                      返回全部
                    </button>
                  </>
                )}
                {topicLabel && <span className="text-ink-3">{topicLabel}</span>}
                <span className="ml-auto inline-flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => handleSortChange("personal")}
                    className={`rounded-md px-1.5 py-0.5 transition-colors duration-150 ${
                      sortMode === "personal" ? "bg-brand-soft text-brand-ink" : "hover:text-ink-2"
                    }`}
                  >
                    我的专属内容
                  </button>
                  <span aria-hidden="true" className="text-line-2">
                    /
                  </span>
                  <button
                    type="button"
                    onClick={() => handleSortChange("global")}
                    className={`rounded-md px-1.5 py-0.5 transition-colors duration-150 ${
                      sortMode === "global" ? "bg-brand-soft text-brand-ink" : "hover:text-ink-2"
                    }`}
                  >
                    全站热度
                  </button>
                  {/* 全站唯一的主动作按钮：这条动线（订阅自己的源）是个性化的入口，
                      不能和排序切换一样淡，所以给足渐变描边、渐变图标与呼吸辉光。
                      hover 时呼吸让位给实心辉光，＋ 转 90°，一道掠光从左扫到右。 */}
                  <button
                    type="button"
                    onClick={handleAddSource}
                    className="card-holo cta-pulse-brand group relative ml-2 inline-flex h-8 shrink-0 items-center gap-1.5 overflow-hidden rounded-chip pl-1.5 pr-3 text-[12.5px] font-semibold text-brand-ink transition-colors duration-150 hover:glow-brand focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
                  >
                    <span
                      aria-hidden="true"
                      className="grid size-5 shrink-0 place-items-center rounded-full bg-gradient-brand text-white transition-transform duration-[320ms] ease-emphasized group-hover:rotate-90"
                    >
                      <svg
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth={2.6}
                        strokeLinecap="round"
                        className="size-3"
                      >
                        <path d="M12 5v14M5 12h14" />
                      </svg>
                    </span>
                    <span className="relative">个性化定制信息源</span>
                    <span
                      aria-hidden="true"
                      className="pointer-events-none absolute inset-0 -translate-x-full bg-gradient-to-r from-transparent via-brand/20 to-transparent transition-transform duration-700 ease-emphasized group-hover:translate-x-full"
                    />
                  </button>
                </span>
              </div>

              {/* 通知/搜索定位到的、当前窗口之外的条目 */}
              {focusVisible && focusItem && (
                <section aria-label="定位到的信号">
                  <div className="mb-1 mt-6 flex items-center gap-3.5">
                    <span aria-hidden="true" className="h-px flex-1 bg-line" />
                    <h2 className="text-[11px] font-bold tracking-[0.22em] text-ink-3">已定位</h2>
                    <span aria-hidden="true" className="h-px flex-1 bg-line" />
                  </div>
                  <RiverItem
                    item={focusItem}
                    detail={focusItem}
                    expanded={expandedIds.has(focusItem.id)}
                    read={readIds.has(focusItem.id)}
                    detailLoading={details.isLoading(focusItem.id)}
                    detailError={details.errorOf(focusItem.id)}
                    onToggle={toggleExpanded}
                    onRetryDetail={details.retry}
                  />
                </section>
              )}

              <River
                items={riverItems}
                expandedIds={expandedIds}
                readIds={readIds}
                details={details}
                onToggle={toggleExpanded}
                loading={listLoading}
                loadingMore={river.loadingMore}
                hasMore={view === "starred" ? false : river.hasMore}
                onLoadMore={river.loadMore}
                error={listError ? queryErrorMessage(listError) : null}
                onRetry={retryList}
                onTrackClick={trackClick}
                emptyHint={
                  view === "starred"
                    ? user
                      ? category
                        ? `收藏里没有「${category}」栏目的条目。`
                        : "还没有收藏。展开任意一条后点「☆ 收藏」即可加入。"
                      : "登录后可使用收藏，并跨设备同步到你的账号。"
                    : category
                      ? `当前窗口里没有「${category}」栏目的条目${topicLabel ? `（领域：${topicLabel}）` : ""}，可切左侧「全部」或继续加载更早的信号。`
                      : topicId
                        ? "该领域在最近的窗口里没有条目，可继续加载更早的信号。"
                        : "今天只有头版这几条，长河暂时是空的。"
                }
                />
              </div>

              <div aria-hidden="true" className="hidden w-[132px] shrink-0 lg:block" />
            </div>
          </>
        )}
      </main>

      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        items={[...leads, ...riverItems]}
        view={view}
        onViewChange={handleViewChange}
        topicId={topicId}
        onTopicChange={handleTopicChange}
        categories={displayCategories}
        category={category}
        onCategoryChange={setCategory}
        sortMode={sortMode}
        onSortChange={handleSortChange}
        onOpenSignal={openSignal}
        onAddSource={handleAddSource}
      />
      <SourceRequestDialog open={sourceDialogOpen} onClose={() => setSourceDialogOpen(false)} />

      <footer className="relative z-10 mx-auto max-w-[720px] px-4 pb-10 text-center text-[11px] text-ink-3">
        <span className="font-data uppercase tracking-[0.18em]">
          {TOPICS.length} channels · ⌘K 搜索 · J/K 切换 · O 打开原文
        </span>
      </footer>
    </div>
  );
}
