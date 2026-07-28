"use client";

// 「长河」的数据源：游标分页 → 向下累加（而不是旧版的整页替换）。
// 单栏长河的阅读动线是一直往下滚，翻页会打断它，所以这里只有「加载更多」。
//
// 这一层只负责「已加载的是哪一批条目」，由 sort（排序）和 topicId（领域）决定。
// 栏目（研究/产品/观点/…）不在这里——它是同一批数据的不同视图，放进来会让
// 「点一下栏目 → 整批数据重拉 → 所有栏目的计数全变」，那是数据层不该干的事。
//
// 首屏会预热到 PREHEAT_TARGET 条：第一页一到就渲染，剩下的在后台续上。
// 这样左侧栏目栏的计数一开始就有足够样本，之后只会因为用户主动「加载更多」
// 而增长，不会自己跳来跳去。
//
// 领域筛选在契约上没有服务端参数，仍在客户端按 topic_ids 过滤，并沿用同一套
// 补页机制凑够条数；页数上限防止异常游标导致死循环。

import { useCallback, useEffect, useRef, useState } from "react";
import type { ItemSummary } from "./types";
import { listSignalsPage, normalizeQueryError, type DataQueryError, type SignalSort } from "./queries";

/** 首屏预热的目标条数（约 3 页）：栏目计数需要足够样本才有意义。 */
const PREHEAT_TARGET = 45;
/** 「加载更多」时，筛选态下至少要新凑够这么多条，否则一次只加一两条太浪费。 */
const MIN_APPEND = 10;
/** 单次加载的翻页上限，防止异常游标把请求打爆。 */
const MAX_PAGES = 6;

export type SignalRiver = {
  /** 当前已加载的条目（仅按领域过滤；栏目过滤交给调用方）。 */
  items: ItemSummary[];
  /** 首屏加载（列表还是空的）。 */
  loading: boolean;
  /** 「加载更多」或首屏预热的后续页进行中。 */
  loadingMore: boolean;
  error: DataQueryError | null;
  hasMore: boolean;
  loadMore: () => void;
  retry: () => void;
};

export function useSignalRiver(
  sort: SignalSort,
  userKey: string | null,
  topicId: string | null,
): SignalRiver {
  const [items, setItems] = useState<ItemSummary[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<DataQueryError | null>(null);
  // 参数变化后旧请求的迟到响应必须丢弃，否则会把上一个身份/领域的条目追加进来。
  const requestId = useRef(0);
  const activeUserKey = useRef(userKey);
  activeUserKey.current = userKey;
  const cursor = useRef<string | null>(null);
  const seen = useRef<Set<string>>(new Set());

  const fetchFrom = useCallback(
    (mode: "reset" | "more") => {
      const id = ++requestId.current;
      const requestUserKey = userKey;
      if (mode === "reset") {
        cursor.current = null;
        seen.current = new Set();
        setItems([]);
        setHasMore(false);
        setLoading(true);
      }
      setLoadingMore(true);
      setError(null);

      // reset 预热到 PREHEAT_TARGET；「加载更多」只要求新增 MIN_APPEND（未筛选时一页即可）。
      const need = mode === "reset" ? PREHEAT_TARGET : topicId ? MIN_APPEND : 1;
      let added = 0;
      let firstBatch = mode === "reset";

      const step = (from: string | null, pagesLeft: number): Promise<void> =>
        listSignalsPage(from, { sort }).then(({ items: page, nextCursor, hasMore: more }) => {
          if (id !== requestId.current || activeUserKey.current !== requestUserKey) return;
          const fresh: ItemSummary[] = [];
          for (const item of page) {
            if (topicId && !item.topic_ids?.includes(topicId)) continue;
            if (seen.current.has(item.id)) continue;
            seen.current.add(item.id);
            fresh.push(item);
          }
          added += fresh.length;
          cursor.current = nextCursor;
          // 每页到手就写进去：首屏第一页一到即可渲染，预热的后续页在下面陆续追加。
          if (fresh.length > 0) {
            setItems((prev) => (firstBatch ? fresh : [...prev, ...fresh]));
          }
          firstBatch = false;
          setHasMore(more);
          setLoading(false);
          if (more && pagesLeft > 0 && added < need) return step(nextCursor, pagesLeft - 1);
          return undefined;
        });

      step(mode === "reset" ? null : cursor.current, MAX_PAGES)
        .catch((cause) => {
          if (id !== requestId.current || activeUserKey.current !== requestUserKey) return;
          setError(normalizeQueryError(cause, "加载信号列表"));
        })
        .finally(() => {
          if (id !== requestId.current || activeUserKey.current !== requestUserKey) return;
          setLoading(false);
          setLoadingMore(false);
        });
    },
    [sort, topicId, userKey],
  );

  useEffect(() => {
    fetchFrom("reset");
  }, [fetchFrom, userKey]);

  const loadMore = useCallback(() => {
    if (!hasMore || loading || loadingMore) return;
    fetchFrom("more");
  }, [hasMore, loading, loadingMore, fetchFrom]);

  const retry = useCallback(() => {
    fetchFrom(items.length === 0 ? "reset" : "more");
  }, [fetchFrom, items.length]);

  return { items, loading, loadingMore, error, hasMore, loadMore, retry };
}
