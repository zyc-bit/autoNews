"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { BriefRun, Item, ItemSummary } from "@/lib/types";
import {
  DataQueryError,
  getSignal,
  getLatestBrief,
  listSignalsByIds,
  normalizeQueryError,
  queryErrorMessage,
} from "@/lib/queries";
import { BRIEF_ID } from "@/lib/brief";
import { useLocalIdSet } from "@/lib/useLocalIdSet";
import { usePagedSignals } from "@/lib/usePagedSignals";
import Sidebar, { type SidebarView } from "@/components/Sidebar";
import SignalList from "@/components/SignalList";
import SignalDetail from "@/components/SignalDetail";
import BriefDetail from "@/components/BriefDetail";
import Loading from "@/components/Loading";
import EmptyState from "@/components/EmptyState";
import DataError from "@/components/DataError";

export default function Home() {
  const [brief, setBrief] = useState<BriefRun | null>(null);
  const [briefLoading, setBriefLoading] = useState(true);
  const [briefError, setBriefError] = useState<DataQueryError | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<Item | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<DataQueryError | null>(null);
  const [detailRetry, setDetailRetry] = useState(0);
  const [mobileDetailOpen, setMobileDetailOpen] = useState(false);
  const [view, setView] = useState<SidebarView>("all");
  const [domainId, setDomainId] = useState<string | null>(null);
  const paged = usePagedSignals(view === "domain" ? domainId : null);
  const [starredSignals, setStarredSignals] = useState<ItemSummary[]>([]);
  const [starredLoading, setStarredLoading] = useState(false);
  const [starredError, setStarredError] = useState<DataQueryError | null>(null);
  const [starredRetry, setStarredRetry] = useState(0);
  // 已加载过的详情按 id 缓存，切回不重复请求。
  const detailCache = useRef(new Map<string, Item>());
  const { ids: readIds, add: markRead } = useLocalIdSet("autonews.read.v1");
  const { ids: starredIds, toggle: toggleStar } = useLocalIdSet("autonews.starred.v1");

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

  // 落地视图：数据首次就绪后优先今日速递，其次翻页视图第一条；一旦有选中值（含用户手动选择）就不再触发。
  useEffect(() => {
    if (selectedId !== null || view !== "all" || paged.loading || briefLoading) return;
    if (brief?.summary_markdown) setSelectedId(BRIEF_ID);
    else if (paged.signals.length > 0) setSelectedId(paged.signals[0].id);
  }, [selectedId, view, paged.loading, paged.signals, briefLoading, brief]);

  // 收藏：按 id 直接查询，不受翻页窗口限制，收藏过的条目永远能在这里找到。
  useEffect(() => {
    if (view !== "starred") return;
    let active = true;
    setStarredLoading(true);
    setStarredError(null);
    listSignalsByIds([...starredIds])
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
  }, [view, starredIds, starredRetry]);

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
      <div className="md:flex md:h-full md:min-h-0">
        {/* 列表栏：宽屏下最宽 680px（占视口 45% 以内，防止挤垮阅读区），滚动区域交给 SignalList 自身；
            桌面态用 surface 与阅读区的 canvas 拉开层次。 */}
        <div
          className={
            mobileDetailOpen
              ? "hidden md:block md:h-full md:min-h-0 md:w-[360px] lg:w-[min(45vw,612px)] xl:w-[min(45vw,680px)] md:shrink-0 md:overflow-hidden md:border-r md:border-line md:bg-surface"
              : "md:h-full md:min-h-0 md:w-[360px] lg:w-[min(45vw,612px)] xl:w-[min(45vw,680px)] md:shrink-0 md:overflow-hidden md:border-r md:border-line md:bg-surface"
          }
        >
          <SignalList
            signals={visibleSignals}
            brief={view === "all" && paged.page === 0 ? brief : null}
            selectedId={selectedId}
            onSelect={handleSelect}
            readIds={readIds}
            emptyHint={
              view === "starred"
                ? "还没有收藏。在详情页点「☆ 收藏」即可加入。"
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
          />
        </div>
        {/* 阅读区：自适应剩余宽度，min-w-0 防止长文本把列宽撑开。 */}
        <div
          className={
            mobileDetailOpen
              ? "block md:h-full md:min-h-0 md:min-w-0 md:flex-1 md:overflow-hidden md:bg-canvas"
              : "hidden md:block md:h-full md:min-h-0 md:min-w-0 md:flex-1 md:overflow-hidden md:bg-canvas"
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
            <BriefDetail run={brief} onSelectSignal={handleSelect} />
          ) : (
            <SignalDetail
              item={selected}
              bodyLoading={selected != null && detailLoading}
              bodyError={detailError ? queryErrorMessage(detailError) : null}
              onRetry={() => setDetailRetry((value) => value + 1)}
              starred={selected != null && starredIds.has(selected.id)}
              onToggleStar={() => selected && toggleStar(selected.id)}
            />
          )}
        </div>
      </div>
    );

  return (
    <div className="min-h-screen bg-canvas text-ink md:flex md:h-screen md:min-h-0 md:overflow-hidden">
      <Sidebar
        view={view}
        onViewChange={handleViewChange}
        starredCount={starredIds.size}
        activeDomain={domainId}
        onDomainSelect={handleDomainSelect}
      />
      <main className="min-w-0 bg-canvas md:flex-1 md:overflow-hidden">{content}</main>
    </div>
  );
}
