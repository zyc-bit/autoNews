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
 * localStorage 持久化的 id 集合（已读 / 收藏用，登录体系上线前的本地方案）。
 * cap 限制持久化数量防止无限增长（保留最新加入的）。
 */
export function useLocalIdSet(key: string, cap = 5000) {
  const [ids, setIds] = useState<Set<string>>(() => load(key));

  useEffect(() => {
    try {
      window.localStorage.setItem(key, JSON.stringify([...ids].slice(-cap)));
    } catch {
      // 隐私模式等场景下写入失败可忽略
    }
  }, [ids, key, cap]);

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

  return { ids, add, toggle };
}
