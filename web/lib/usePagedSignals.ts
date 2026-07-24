"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { ItemSummary } from "./types";
import { listSignalsPage, normalizeQueryError, type DataQueryError, type SignalSort } from "./queries";

/**
 * 翻页浏览条目（每页 15 条，最新在前，翻页替换当前页而不是累加）。
 * 后端是游标分页：cursors[i] 记录「拉第 i 页要带的 cursor」（cursors[0] 恒为 null），
 * 每拉完一页把响应的 nextCursor 存进 cursors[page+1]，上一页/下一页据此取游标。
 * topicId（领域筛选）契约没有服务端参数，拉到每页后按 topic_ids 在客户端过滤——
 * 过滤后单页可能不足 15 条，hasMore 仍如实反映「服务端是否还有下一页」。
 * topicId/sort/userKey 任一变化时回到第 1 页、清空游标栈重新拉取。
 * nextPage/prevPage 直接拉取目标页，不经由联合 effect——避免参数切换瞬间用旧 page
 * 多打一次错页请求。requestId 防止旧请求的迟到响应覆盖新状态。
 */
export function usePagedSignals(topicId: string | null, sort: SignalSort, userKey: string | null) {
  const [page, setPage] = useState(0);
  const [signals, setSignals] = useState<ItemSummary[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<DataQueryError | null>(null);
  const requestId = useRef(0);
  const cursors = useRef<(string | null)[]>([null]);

  const load = useCallback(
    (p: number) => {
      const id = ++requestId.current;
      setLoading(true);
      setError(null);
      const cursor = cursors.current[p] ?? null;
      listSignalsPage(cursor, { sort })
        .then(({ items, nextCursor, hasMore: more }) => {
          if (id !== requestId.current) return;
          // 截掉目标页之后的旧游标（可能来自更长的上一次浏览路径），再写入新游标。
          cursors.current = cursors.current.slice(0, p + 1);
          cursors.current[p + 1] = nextCursor;
          setSignals(topicId ? items.filter((item) => item.topic_ids?.includes(topicId)) : items);
          setHasMore(more);
        })
        .catch((cause) => {
          if (id !== requestId.current) return;
          setError(normalizeQueryError(cause, "加载信号列表"));
        })
        .finally(() => {
          if (id === requestId.current) setLoading(false);
        });
    },
    [topicId, sort],
  );

  useEffect(() => {
    cursors.current = [null];
    setPage(0);
    setSignals([]);
    setHasMore(false);
    load(0);
  }, [load, userKey]);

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
