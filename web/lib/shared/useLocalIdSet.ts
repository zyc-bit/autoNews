"use client";

import { useCallback, useEffect, useState } from "react";

function load(key: string): Set<string> {
  if (typeof window === "undefined") return new Set();
  try {
    const raw = window.localStorage.getItem(key);
    return new Set(raw ? (JSON.parse(raw) as string[]) : []);
  } catch {
    return new Set();
  }
}

/**
 * localStorage 持久化的 id 集合（当前仅「已读」在用；收藏已改走服务端 /api/favorites，
 * 旧收藏键 autonews.starred.v1 由 lib/user.tsx 在首次登录时合并上传）。
 * cap 限制持久化数量防止无限增长（保留最新加入的）。
 * 初始值固定为空集合（与静态导出的服务端渲染结果一致，避免 hydration mismatch），
 * 挂载后再读真实值；写回 effect 要等真实值加载完成才启用，否则会先把空集合写回去、
 * 覆盖掉 localStorage 里已有的数据。
 */
export function useLocalIdSet(key: string, cap = 5000) {
  const [ids, setIds] = useState<Set<string>>(() => new Set());
  const [loadedKey, setLoadedKey] = useState<string | null>(null);

  useEffect(() => {
    setLoadedKey(null);
    setIds(load(key));
    setLoadedKey(key);
  }, [key]);

  useEffect(() => {
    if (loadedKey !== key) return;
    try {
      window.localStorage.setItem(key, JSON.stringify([...ids].slice(-cap)));
    } catch {
      // 隐私模式等场景下写入失败可忽略
    }
  }, [ids, key, cap, loadedKey]);

  const add = useCallback((id: string) => {
    setIds((prev) => (prev.has(id) ? prev : new Set(prev).add(id)));
  }, []);

  const toggle = useCallback((id: string) => {
    setIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, []);

  // During a key transition never render the previous identity's set.
  return { ids: loadedKey === key ? ids : new Set<string>(), add, toggle };
}
