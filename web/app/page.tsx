"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { motion } from "framer-motion";
import type { BriefRun, Item, ItemSummary } from "@/lib/types";
import {
  DataQueryError,
  getBriefPicks,
  getSignal,
  getLatestBrief,
  listFavoriteSignals,
  normalizeQueryError,
  queryErrorMessage,
  type SignalSort,
} from "@/lib/queries";
import { BRIEF_ID } from "@/lib/brief";
import { TOPICS, getTopicLabel } from "@/lib/topics";
import { formatDate } from "@/lib/format";
import { useLocalIdSet } from "@/lib/useLocalIdSet";
import { usePagedSignals } from "@/lib/usePagedSignals";
import { useUser } from "@/lib/user";
import Sidebar, { type SidebarView } from "@/components/Sidebar";
import SignalList from "@/components/SignalList";
import SignalDetail from "@/components/SignalDetail";
import BriefDetail from "@/components/BriefDetail";
import SourceRequestDialog from "@/components/SourceRequestDialog";
import NotificationCenter from "@/components/NotificationCenter";
import ThemeToggle from "@/components/ThemeToggle";
import UserMenu from "@/components/UserMenu";
import Loading from "@/components/Loading";
import EmptyState from "@/components/EmptyState";
import DataError from "@/components/DataError";
import AmbientBackground from "@/components/AmbientBackground";

type BriefPicksState = {
  key: string | null;
  items: ItemSummary[];
  loading: boolean;
  error: DataQueryError | null;
};

export default function Home() {
  const { user, authLoading, requestLogin, favorites, toggleFavorite, trackClick } = useUser();
  const [brief, setBrief] = useState<BriefRun | null>(null);
  const [sourceDialogOpen, setSourceDialogOpen] = useState(false);
  const [briefLoading, setBriefLoading] = useState(true);
  const [briefError, setBriefError] = useState<DataQueryError | null>(null);
  const [briefPicksState, setBriefPicksState] = useState<BriefPicksState>({
    key: null,
    items: [],
    loading: false,
    error: null,
  });
  const [briefPicksRetry, setBriefPicksRetry] = useState(0);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<Item | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<DataQueryError | null>(null);
  const [detailRetry, setDetailRetry] = useState(0);
  const [mobileDetailOpen, setMobileDetailOpen] = useState(false);
  const [view, setView] = useState<SidebarView>("all");
  const [domainId, setDomainId] = useState<string | null>(null);
  // 默认「为我推荐」；未登录时服务端自动回退 global，SignalList 有对应的禁用+登录引导。
  const [sortMode, setSortMode] = useState<SignalSort>("personal");
  // 切换账号后列表按新身份重新拉取（my_feedback / isFavorite / personal 排序都与身份相关）。
  const paged = usePagedSignals(view === "domain" ? domainId : null, sortMode, user?.id ?? null);
  const [starredSignals, setStarredSignals] = useState<ItemSummary[]>([]);
  const [starredLoading, setStarredLoading] = useState(false);
  const [starredError, setStarredError] = useState<DataQueryError | null>(null);
  const [starredRetry, setStarredRetry] = useState(0);
  // 已加载过的详情按 id 缓存，切回不重复请求。
  const detailCache = useRef(new Map<string, Item>());
  const { ids: readIds, add: markRead } = useLocalIdSet("autonews.read.v1");
  const briefPicksKey =
    !authLoading && brief?.report_date
      ? `${brief.report_date}:${user?.id ?? "anonymous"}`
      : null;
  // 渲染时校验 owner/date，而不是等待 effect 清空，杜绝账号切换瞬间复用上一人的个人订阅条目。
  const briefPicks = briefPicksState.key === briefPicksKey ? briefPicksState.items : [];
  const briefPicksLoading =
    briefPicksKey !== null &&
    (briefPicksState.key !== briefPicksKey || briefPicksState.loading);
  const briefPicksError =
    briefPicksState.key === briefPicksKey ? briefPicksState.error : null;

  const handleViewChange = (next: SidebarView) => {
    setView(next);
    setDomainId(null);
    setSelectedId(null);
    setMobileDetailOpen(false);
  };

  const handleDomainSelect = (id: string) => {
    if (view === "domain" && domainId === id) {
      setView("all");
      setDomainId(null);
    } else {
      setView("domain");
      setDomainId(id);
    }
    setSelectedId(null);
    setMobileDetailOpen(false);
  };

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
      .then((b) => {
        if (active) setBrief(b);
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

  // 日报三块内容共用同一份排序：登录后严格采用后端 personal 顺序，游客采用 global。
  // 请求状态携带 owner/date；账号切换后的第一次 render 就会拒绝旧 owner 数据。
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
            error: normalizeQueryError(cause, "加载个性化日报"),
          });
        }
      });
    return () => {
      active = false;
    };
  }, [authLoading, brief?.report_date, user?.id, briefPicksRetry]);

  // 落地视图：数据首次就绪后优先今日速递，其次翻页视图第一条；一旦有选中值（含用户手动选择）就不再触发。
  useEffect(() => {
    if (selectedId !== null || view !== "all" || paged.loading || briefLoading) return;
    if (brief?.summary_markdown || brief?.brief_zh) setSelectedId(BRIEF_ID);
    else if (paged.signals.length > 0) setSelectedId(paged.signals[0].id);
  }, [selectedId, view, paged.loading, paged.signals, briefLoading, brief]);

  // 收藏：登录后走服务端列表（不受翻页窗口限制）；favorites 集合变化（收藏/取消）即刷新。
  // 未登录清空并展示登录引导，不再回退 localStorage（旧本地收藏在首次登录时已合并上传）。
  useEffect(() => {
    if (view !== "starred") return;
    if (!user) {
      setStarredSignals([]);
      setStarredLoading(false);
      setStarredError(null);
      return;
    }
    let active = true;
    setStarredLoading(true);
    setStarredError(null);
    listFavoriteSignals()
      .then((items) => {
        if (active) setStarredSignals(items);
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

  // 切换账号后详情缓存里的 my_feedback / isFavorite 属于旧身份，整体作废重拉。
  const prevUserId = useRef<string | null | undefined>(undefined);
  useEffect(() => {
    const id = user?.id ?? null;
    if (prevUserId.current === undefined) {
      prevUserId.current = id;
      return;
    }
    if (prevUserId.current !== id) {
      prevUserId.current = id;
      detailCache.current.clear();
      setDetailRetry((value) => value + 1);
    }
  }, [user?.id]);

  // 选中后按需拉全字段（body_zh 等）；active 防止过期响应覆盖新选择。
  useEffect(() => {
    if (!selectedId || selectedId === BRIEF_ID) {
      setDetailLoading(false);
      setDetailError(null);
      return;
    }
    if (detailCache.current.has(selectedId)) {
      setDetailLoading(false);
      setDetailError(null);
      return;
    }
    let active = true;
    setDetailLoading(true);
    setDetailError(null);
    getSignal(selectedId)
      .then((d) => {
        if (!active) return;
        if (!d) {
          setDetailError(new DataQueryError("该信号不存在或已被删除", "database", "NOT_FOUND"));
          return;
        }
        detailCache.current.set(d.id, d);
        setDetail(d);
      })
      .catch((cause) => {
        if (active) setDetailError(normalizeQueryError(cause, "加载信号详情"));
      })
      .finally(() => {
        if (active) setDetailLoading(false);
      });
    return () => {
      active = false;
    };
  }, [selectedId, detailRetry]);

  // 打开即记已读（本地）。
  useEffect(() => {
    if (selectedId && selectedId !== BRIEF_ID) markRead(selectedId);
  }, [selectedId, markRead]);

  // 轻量字段先显示（标题/来源/评分秒开），全字段到位后合并进来。
  // 翻页/切换领域后，之前选中的条目很可能已经不在当前页里；summary 两处都找不到时
  // 直接退回已加载的全字段详情（full 本身包含展示所需的全部字段）。
  const selected = useMemo(() => {
    if (!selectedId) return null;
    const summary =
      paged.signals.find((s) => s.id === selectedId) ?? starredSignals.find((s) => s.id === selectedId) ?? null;
    const full = detail?.id === selectedId ? detail : detailCache.current.get(selectedId);
    if (!summary) return full ?? null;
    return full ? { ...summary, ...full } : summary;
  }, [paged.signals, starredSignals, selectedId, detail]);

  const visibleSignals = view === "starred" ? starredSignals : paged.signals;
  const listLoading = view === "starred" ? starredLoading : paged.loading;
  const listError = view === "starred" ? starredError : paged.error;
  const retryList =
    view === "starred" ? () => setStarredRetry((value) => value + 1) : paged.retry;

  const handleSelect = (id: string) => {
    setSelectedId(id);
    setMobileDetailOpen(true);
  };

  const initialLoading =
    view === "all" &&
    paged.page === 0 &&
    paged.signals.length === 0 &&
    paged.loading &&
    briefLoading;
  const appIsEmpty =
    view === "all" &&
    paged.page === 0 &&
    paged.signals.length === 0 &&
    !paged.loading &&
    !paged.error &&
    !briefLoading &&
    !briefError &&
    !brief;
  const fatalListError = listError && visibleSignals.length === 0 && !(view === "all" && brief);

  // 指挥台顶栏的当前视图标题（领域视图取领域中文名）。
  const viewTitle =
    view === "all"
      ? "全部信号"
      : view === "starred"
        ? "我的收藏"
        : getTopicLabel(domainId ?? "") ?? "领域信号";
  // 顶栏日期：当前时刻按固定北京日历日显示（formatDate 对完整时间戳做北京时间换算）。
  const todayLabel = formatDate(new Date().toISOString());

  const content =
    initialLoading ? (
      <Loading />
    ) : appIsEmpty ? (
      <EmptyState />
    ) : fatalListError ? (
      <div className="flex min-h-[60vh] items-center justify-center">
        <DataError message={queryErrorMessage(fatalListError)} onRetry={retryList} />
      </div>
    ) : (
      <div className="md:flex md:h-full md:min-h-0 md:gap-3">
        {/* 列表栏：平板约 43vw、大屏约 36–38vw；与阅读舱留出独立间距，避免传统硬分栏感。 */}
        <div
          className={
            mobileDetailOpen
              ? "workspace-panel hidden md:block md:h-full md:min-h-0 md:w-[min(43vw,390px)] md:shrink-0 md:overflow-hidden md:rounded-[22px] lg:w-[min(38vw,500px)] xl:w-[min(36vw,590px)]"
              : "workspace-panel md:h-full md:min-h-0 md:w-[min(43vw,390px)] md:shrink-0 md:overflow-hidden md:rounded-[22px] lg:w-[min(38vw,500px)] xl:w-[min(36vw,590px)]"
          }
        >
          <SignalList
            signals={visibleSignals}
            brief={view === "all" && paged.page === 0 ? brief : null}
            briefPicks={briefPicks}
            personalizedFor={user?.nickname ?? null}
            selectedId={selectedId}
            onSelect={handleSelect}
            readIds={readIds}
            emptyHint={
              view === "starred"
                ? user
                  ? "还没有收藏。在详情页点「☆ 收藏」即可加入。"
                  : "登录后可使用收藏，并跨设备同步到你的账号。"
                : view === "domain"
                  ? "该领域暂无历史条目。"
                  : undefined
            }
            paginated={view !== "starred"}
            page={view === "starred" ? undefined : paged.page}
            hasMore={view === "starred" ? undefined : paged.hasMore}
            loading={listLoading}
            onPrevPage={view === "starred" ? undefined : paged.prevPage}
            onNextPage={view === "starred" ? undefined : paged.nextPage}
            error={listError ? queryErrorMessage(listError) : null}
            onRetry={retryList}
            briefError={view === "all" && briefError ? queryErrorMessage(briefError) : null}
            onRetryBrief={loadBrief}
            sortMode={sortMode}
            onSortModeChange={setSortMode}
            onAddSource={() => {
              // 订阅请求需登录：未登录先唤起昵称登录框。
              if (!user) {
                requestLogin();
                return;
              }
              setSourceDialogOpen(true);
            }}
            onTrackClick={trackClick}
          />
        </div>
        {/* 阅读区：自适应剩余宽度，min-w-0 防止长文本把列宽撑开；不设底色，透出全局氛围网格。 */}
        <div
          className={
            mobileDetailOpen
              ? "workspace-panel detail-grid block md:h-full md:min-h-0 md:min-w-0 md:flex-1 md:overflow-hidden md:rounded-[22px]"
              : "workspace-panel detail-grid hidden md:block md:h-full md:min-h-0 md:min-w-0 md:flex-1 md:overflow-hidden md:rounded-[22px]"
          }
        >
          <div className="border-b border-line bg-surface px-3 py-2 md:hidden">
            <button
              type="button"
              onClick={() => setMobileDetailOpen(false)}
              className="rounded-md px-2 py-1.5 text-sm font-medium text-brand-ink transition-colors duration-150 hover:bg-brand-soft focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
            >
              ← 返回列表
            </button>
          </div>
          {selectedId === BRIEF_ID && brief ? (
            <BriefDetail
              run={brief}
              picks={briefPicks}
              picksLoading={briefPicksLoading}
              picksError={briefPicksError ? queryErrorMessage(briefPicksError) : null}
              onRetryPicks={() => setBriefPicksRetry((value) => value + 1)}
              personalizedFor={user?.nickname ?? null}
              onSelectSignal={handleSelect}
            />
          ) : (
            <SignalDetail
              item={selected}
              bodyLoading={selected != null && detailLoading}
              bodyError={detailError ? queryErrorMessage(detailError) : null}
              onRetry={() => setDetailRetry((value) => value + 1)}
              starred={selected != null && favorites.has(selected.id)}
              onToggleStar={() => selected && toggleFavorite(selected.id)}
            />
          )}
        </div>
      </div>
    );

  return (
    <div className="app-shell relative min-h-screen text-ink md:flex md:h-dvh md:min-h-0 md:gap-3 md:overflow-hidden md:p-3">
      <AmbientBackground />
      <Sidebar
        view={view}
        onViewChange={handleViewChange}
        starredCount={favorites.size}
        activeDomain={domainId}
        onDomainSelect={handleDomainSelect}
      />
      <div className="relative z-10 min-w-0 md:flex md:flex-1 md:flex-col md:gap-3 md:overflow-hidden">
        {/* 移动端顶栏：品牌 + 通知/主题/账号 + 视图切换 tabs（吸顶）。 */}
        <header className="command-bar panel-glass sticky top-0 z-30 border-x-0 border-t-0 px-3 py-2 xl:hidden md:static md:shrink-0 md:rounded-[18px] md:border">
          <div className="flex min-w-0 items-center justify-between gap-2">
            <div className="flex shrink-0 items-center gap-2 text-base font-semibold tracking-tight">
              <span className="relative grid size-7 place-items-center rounded-[9px] border border-brand/40 bg-brand/10 text-brand shadow-[inset_0_0_12px_color-mix(in_srgb,var(--brand)_18%,transparent)]" aria-hidden="true">
                <span className="size-2 rounded-full border border-current shadow-[0_0_8px_currentColor]" />
                <span className="absolute size-4 rounded-full border border-current/30" />
              </span>
              <span className="mobile-wordmark">
                <span className="text-ink">auto</span>
                <span className="text-gradient">News</span>
              </span>
            </div>
            <div className="flex shrink-0 items-center gap-2">
              <NotificationCenter onOpenItem={handleSelect} />
              <ThemeToggle compact />
              <UserMenu compact />
            </div>
          </div>
          <nav
            className="mt-2 grid grid-cols-[minmax(0,0.8fr)_minmax(0,1fr)_minmax(0,1.5fr)] gap-1"
            aria-label="主导航"
          >
            <button
              type="button"
              className={mobileTabCls(view === "all")}
              onClick={() => handleViewChange("all")}
            >
              全部
            </button>
            <button
              type="button"
              className={mobileTabCls(view === "starred")}
              onClick={() => handleViewChange("starred")}
            >
              收藏 {favorites.size > 0 ? favorites.size : ""}
            </button>
            <label className="min-w-0">
              <span className="sr-only">选择领域</span>
              <select
                aria-label="选择领域"
                value={view === "domain" ? (domainId ?? "") : ""}
                onChange={(event) => {
                  if (event.target.value) handleDomainSelect(event.target.value);
                }}
                className={`h-10 w-full min-w-0 rounded-[10px] border-0 px-2 text-sm font-medium outline-none ring-0 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand ${
                  view === "domain" ? "bg-brand-soft text-brand-ink" : "bg-transparent text-ink-2"
                }`}
              >
                <option value="">领域</option>
                {TOPICS.map((topic) => (
                  <option key={topic.id} value={topic.id}>
                    {topic.label}
                  </option>
                ))}
              </select>
            </label>
          </nav>
        </header>

        {/* 桌面端指挥台状态栏：运行状态灯 + 当前视图 + 日期/监测概览，右侧通知/主题/账号。 */}
        <motion.header
          initial={{ opacity: 0, y: -8 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.4, ease: [0.16, 1, 0.3, 1] }}
          className="command-bar panel-glass relative z-30 hidden h-[62px] shrink-0 items-center gap-3 rounded-[20px] px-4 xl:flex"
        >
          <span className="relative grid size-9 shrink-0 place-items-center rounded-[12px] border border-brand/35 bg-brand/10 text-brand">
            <span aria-hidden="true" className="absolute size-5 rounded-full border border-current/25" />
            <span aria-hidden="true" className="size-1.5 rounded-full bg-current shadow-[0_0_12px_currentColor] animate-blink" />
          </span>
          <div className="min-w-0">
            <p className="font-data text-[9px] uppercase tracking-[0.24em] text-brand/75">
              Live Intelligence Feed
            </p>
            <div className="mt-0.5 flex min-w-0 items-baseline gap-2.5">
              <h1 className="truncate text-sm font-semibold text-ink">{viewTitle}</h1>
              <span className="hidden shrink-0 font-data text-[10px] text-ink-3 xl:inline">
                {todayLabel}
              </span>
            </div>
          </div>
          <div className="ml-3 hidden items-center gap-2 xl:flex">
            <span className="telemetry-chip">
              <span className="font-data text-[9px] uppercase tracking-[0.16em] text-ink-3">Page Nodes</span>
              <strong className="font-data text-[11px] font-medium text-brand-ink">{visibleSignals.length}</strong>
            </span>
            <span className="telemetry-chip">
              <span className="font-data text-[9px] uppercase tracking-[0.16em] text-ink-3">Channels</span>
              <strong className="font-data text-[11px] font-medium text-accent">{TOPICS.length}</strong>
            </span>
          </div>
          <div className="ml-auto flex shrink-0 items-center gap-2">
            <NotificationCenter onOpenItem={handleSelect} />
            <ThemeToggle />
            <UserMenu compact />
          </div>
        </motion.header>

        <main className="min-h-0 min-w-0 md:flex-1 md:overflow-hidden">{content}</main>
      </div>
      <SourceRequestDialog open={sourceDialogOpen} onClose={() => setSourceDialogOpen(false)} />
    </div>
  );
}

/** 移动端 tabs：激活项 brand-soft 底 + brand-ink 字。 */
function mobileTabCls(active: boolean) {
  return `min-h-10 rounded-[10px] px-3 py-2 text-sm font-medium transition-colors duration-150 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand ${
    active ? "bg-brand-soft text-brand-ink" : "text-ink-2 hover:bg-surface-2"
  }`;
}
