"use client";

// 原地展开需要同时持有多条信号的全字段（body_zh / score / evidence…），
// 与旧版「同一时刻只有一个选中条目」不同，这里按 id 维护一张缓存表：
// 展开即按需拉取，收起不丢弃（再次展开秒开），切换账号整体作废重拉
// （my_feedback / is_favorite 属于旧身份）。

import { useCallback, useEffect, useRef, useState } from "react";
import type { Item } from "./types";
import { DataQueryError, getSignal, normalizeQueryError, queryErrorMessage } from "./queries";

export type SignalDetails = {
  get: (id: string) => Item | undefined;
  isLoading: (id: string) => boolean;
  errorOf: (id: string) => string | null;
  /** 展开时调用；已缓存或正在请求则直接返回。 */
  load: (id: string) => void;
  /** 失败后重试（清掉错误再拉一次）。 */
  retry: (id: string) => void;
};

export function useSignalDetails(userKey: string | null): SignalDetails {
  const [cache, setCache] = useState<Map<string, Item>>(new Map());
  const [loadingIds, setLoadingIds] = useState<Set<string>>(new Set());
  const [errors, setErrors] = useState<Map<string, string>>(new Map());
  // 请求去重用 ref：并发展开多条时，state 的异步更新不足以拦住重复请求。
  const inflight = useRef<Set<string>>(new Set());

  const fetchDetail = useCallback((id: string) => {
    if (inflight.current.has(id)) return;
    inflight.current.add(id);
    setLoadingIds((prev) => new Set(prev).add(id));
    setErrors((prev) => {
      if (!prev.has(id)) return prev;
      const next = new Map(prev);
      next.delete(id);
      return next;
    });
    getSignal(id)
      .then((item) => {
        if (!item) {
          throw new DataQueryError("该信号不存在或已被删除", "database", "NOT_FOUND");
        }
        setCache((prev) => new Map(prev).set(id, item));
      })
      .catch((cause) => {
        setErrors((prev) =>
          new Map(prev).set(id, queryErrorMessage(normalizeQueryError(cause, "加载信号详情"))),
        );
      })
      .finally(() => {
        inflight.current.delete(id);
        setLoadingIds((prev) => {
          const next = new Set(prev);
          next.delete(id);
          return next;
        });
      });
  }, []);

  // 账号切换：缓存里的个人字段全部过期，清空等待重新展开。
  const prevUserKey = useRef<string | null | undefined>(undefined);
  useEffect(() => {
    if (prevUserKey.current === undefined) {
      prevUserKey.current = userKey;
      return;
    }
    if (prevUserKey.current !== userKey) {
      prevUserKey.current = userKey;
      inflight.current.clear();
      setCache(new Map());
      setLoadingIds(new Set());
      setErrors(new Map());
    }
  }, [userKey]);

  const load = useCallback(
    (id: string) => {
      if (cache.has(id) || inflight.current.has(id)) return;
      fetchDetail(id);
    },
    [cache, fetchDetail],
  );

  const retry = useCallback((id: string) => fetchDetail(id), [fetchDetail]);

  return {
    get: (id) => cache.get(id),
    isLoading: (id) => loadingIds.has(id),
    errorOf: (id) => errors.get(id) ?? null,
    load,
    retry,
  };
}
