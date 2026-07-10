"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { ItemSummary } from "./types";
import { listSignalsPage, normalizeQueryError, type DataQueryError } from "./queries";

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
  const [error, setError] = useState<DataQueryError | null>(null);
  const requestId = useRef(0);

  const load = useCallback((p: number) => {
    const id = ++requestId.current;
    setLoading(true);
    setError(null);
    listSignalsPage(p, topicId ?? undefined)
      .then(({ items, hasMore: more }) => {
        if (id !== requestId.current) return;
        setSignals(items);
        setHasMore(more);
      })
      .catch((cause) => {
        if (id !== requestId.current) return;
        setError(normalizeQueryError(cause, "加载信号列表"));
      })
      .finally(() => {
        if (id === requestId.current) setLoading(false);
      });
  }, [topicId]);

  useEffect(() => {
    setPage(0);
    setSignals([]);
    setHasMore(false);
    load(0);
  }, [load]);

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

  return {
    signals,
    page,
    hasMore,
    loading,
    error,
    retry: () => load(page),
    nextPage,
    prevPage,
  };
}
