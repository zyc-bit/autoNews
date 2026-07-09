"use client";

import { useEffect, useRef, useState } from "react";
import type { ItemSummary } from "./types";
import { listSignalsPage } from "./queries";

/**
 * 翻页浏览条目（每页 15 条，最新在前，翻页替换当前页而不是累加）。
 * topicId 为 null 表示不筛选（"今日信号"）；变化时回到第 1 页并重新拉取。
 * nextPage/prevPage 直接拉取目标页，不经由 [topicId, page] 的联合 effect——
 * 避免 topicId 切换瞬间用旧 page 多打一次错页请求。requestId 防止旧请求的迟到响应覆盖新状态。
 */
export function usePagedSignals(topicId: string | null) {
  const [page, setPage] = useState(0);
  const [signals, setSignals] = useState<ItemSummary[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const requestId = useRef(0);

  const load = (p: number) => {
    const id = ++requestId.current;
    setLoading(true);
    listSignalsPage(p, topicId ?? undefined).then(({ items, hasMore: more }) => {
      if (id !== requestId.current) return;
      setSignals(items);
      setHasMore(more);
      setLoading(false);
    });
  };

  useEffect(() => {
    setPage(0);
    load(0);
    // topicId 变化即回到第 1 页并重新拉取；load 引用的是当前 topicId，只需在其变化时触发一次。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [topicId]);

  const nextPage = () => {
    if (!hasMore || loading) return;
    const p = page + 1;
    setPage(p);
    load(p);
  };

  const prevPage = () => {
    if (page === 0 || loading) return;
    const p = page - 1;
    setPage(p);
    load(p);
  };

  return { signals, page, hasMore, loading, nextPage, prevPage };
}
