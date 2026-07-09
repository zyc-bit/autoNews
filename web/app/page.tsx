"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import type { Item, ItemSummary, Run } from "@/lib/types";
import { getSignal, getLatestBrief, listSignalsByIds, listSignalsPage } from "@/lib/queries";
import { BRIEF_ID } from "@/lib/brief";
import { useLocalIdSet } from "@/lib/useLocalIdSet";
import { usePagedSignals } from "@/lib/usePagedSignals";
import Sidebar, { type SidebarView } from "@/components/Sidebar";
import SignalList from "@/components/SignalList";
import SignalDetail from "@/components/SignalDetail";
import BriefDetail from "@/components/BriefDetail";
import Loading from "@/components/Loading";
import EmptyState from "@/components/EmptyState";

export default function Home() {
  const [brief, setBrief] = useState<Run | null>(null);
  const [briefLoading, setBriefLoading] = useState(true);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<Item | null>(null);
  const [view, setView] = useState<SidebarView>("all");
  const [domainId, setDomainId] = useState<string | null>(null);
  const paged = usePagedSignals(view === "domain" ? domainId : null);
  const [starredSignals, setStarredSignals] = useState<ItemSummary[]>([]);
  const [starredLoading, setStarredLoading] = useState(false);
  // 独立于 paged 单查一次基线数据集（未筛选页 0），只用来判定「这个 app 有没有任何数据」，
  // 决定要不要整页展示 EmptyState；只判定一次，不随后续翻页/切视图更新，避免每次翻页都闪一下。
  const [hasAnyData, setHasAnyData] = useState<boolean | null>(null);
  // 已加载过的详情按 id 缓存，切回不重复请求。
  const detailCache = useRef(new Map<string, Item>());
  const { ids: readIds, add: markRead } = useLocalIdSet("autonews.read.v1");
  const { ids: starredIds, toggle: toggleStar } = useLocalIdSet("autonews.starred.v1");

  const handleViewChange = (next: SidebarView) => {
    setView(next);
    setDomainId(null);
  };

  const handleDomainSelect = (id: string) => {
    if (view === "domain" && domainId === id) {
      setView("all");
      setDomainId(null);
    } else {
      setView("domain");
      setDomainId(id);
    }
  };

  useEffect(() => {
    let active = true;
    getLatestBrief().then((b) => {
      if (!active) return;
      setBrief(b);
      setBriefLoading(false);
    });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    let active = true;
    listSignalsPage(0).then(({ items }) => {
      if (active) setHasAnyData(items.length > 0);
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
    listSignalsByIds([...starredIds]).then((items) => {
      if (!active) return;
      setStarredSignals(items);
      setStarredLoading(false);
    });
    return () => {
      active = false;
    };
  }, [view, starredIds]);

  // 选中后按需拉全字段（body_zh 等）；active 防止过期响应覆盖新选择。
  useEffect(() => {
    if (!selectedId || selectedId === BRIEF_ID || detailCache.current.has(selectedId)) return;
    let active = true;
    getSignal(selectedId).then((d) => {
      if (!active || !d) return;
      detailCache.current.set(d.id, d);
      setDetail(d);
    });
    return () => {
      active = false;
    };
  }, [selectedId]);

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

  const content =
    hasAnyData === null ? (
      <Loading />
    ) : hasAnyData === false ? (
      <EmptyState />
    ) : (
      <div className="md:flex md:h-full">
        <SignalList
          signals={visibleSignals}
          brief={view === "all" && paged.page === 0 ? brief : null}
          selectedId={selectedId}
          onSelect={setSelectedId}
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
          loading={view === "starred" ? starredLoading : paged.loading}
          onPrevPage={view === "starred" ? undefined : paged.prevPage}
          onNextPage={view === "starred" ? undefined : paged.nextPage}
        />
        {selectedId === BRIEF_ID && brief ? (
          <BriefDetail run={brief} />
        ) : (
          <SignalDetail
            item={selected}
            bodyLoading={selected != null && !("body_zh" in selected)}
            starred={selected != null && starredIds.has(selected.id)}
            onToggleStar={() => selected && toggleStar(selected.id)}
          />
        )}
      </div>
    );

  return (
    <div className="md:flex md:h-screen md:overflow-hidden">
      <Sidebar
        view={view}
        onViewChange={handleViewChange}
        starredCount={starredIds.size}
        activeDomain={domainId}
        onDomainSelect={handleDomainSelect}
      />
      <main className="md:flex-1 md:overflow-hidden">{content}</main>
    </div>
  );
}
