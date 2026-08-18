"use client";

// 全站页面访问上报。它等身份恢复完成后再发送，这样服务端能把
// 已登录访问归到正确用户；路由变化或后台闲置超过一个会话窗口时产生新事件。
// 同页登录不重复计 PV，
// 服务端会把当前匿名会话归因给登录用户。
// /admin 是运维视图，管理员刷新面板不应污染站点访问量。

import { useCallback, useEffect, useRef } from "react";
import { usePathname } from "next/navigation";
import { trackPageView } from "@/lib/api";
import { useUser } from "@/lib/auth/user";

const SESSION_IDLE_MS = 30 * 60 * 1000;
const RETRY_DELAY_MS = 3000;

function trackablePath(path: string | null): path is string {
  return Boolean(path && path !== "/admin" && !path.startsWith("/admin/"));
}

/**
 * randomUUID 需要安全上下文；保留 getRandomValues 兜底，让内网 HTTP
 * 开发环境也能上报。两条路径都生成 RFC 4122 v4 形式的事件 ID。
 */
function newEventId(): string {
  if (typeof globalThis.crypto.randomUUID === "function") {
    return globalThis.crypto.randomUUID();
  }
  const bytes = globalThis.crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (value) => value.toString(16).padStart(2, "0"));
  return `${hex.slice(0, 4).join("")}-${hex.slice(4, 6).join("")}-${hex
    .slice(6, 8)
    .join("")}-${hex.slice(8, 10).join("")}-${hex.slice(10).join("")}`;
}

export default function PageViewTracker() {
  const pathname = usePathname();
  const { authLoading } = useUser();
  const lastKey = useRef<string | null>(null);
  const lastReportedAt = useRef<number | null>(null);
  const currentPath = useRef(pathname);
  const authReady = useRef(!authLoading);
  const retryTimers = useRef<Set<number>>(new Set());
  currentPath.current = pathname;
  authReady.current = !authLoading;

  /** 失败时延迟重试一次，且复用同一 eventId，服务端幂等不会双计。 */
  const report = useCallback((path: string) => {
    lastReportedAt.current = Date.now();
    const eventId = newEventId();
    const send = (retry: boolean) => {
      void trackPageView(eventId, path).catch((cause) => {
        if (!retry) {
          const timer = window.setTimeout(() => {
            retryTimers.current.delete(timer);
            send(true);
          }, RETRY_DELAY_MS);
          retryTimers.current.add(timer);
          return;
        }
        // 访问统计不应阻断页面；两次均失败后保留警告便于运维发现漏报。
        console.warn("页面访问上报失败", { eventId, path, cause });
      });
    };
    send(false);
  }, []);

  useEffect(() => {
    if (authLoading) return;
    if (!trackablePath(pathname)) {
      // 跳过运维路由，但离开后回到原阅读页仍应记为新的页面进入。
      lastKey.current = null;
      return;
    }

    if (lastKey.current === pathname) return;
    lastKey.current = pathname;
    report(pathname);
  }, [authLoading, pathname, report]);

  // 同一路由的长驻标签页不会触发路由 effect。在后台放置超过一个
  // 会话窗口后重新可见，应记为新回访（新 PV，服务端也会开新 session）。
  useEffect(() => {
    let hiddenAt: number | null = document.hidden ? Date.now() : null;
    const onVisibilityChange = () => {
      if (document.hidden) {
        hiddenAt = Date.now();
        return;
      }

      const wasHiddenAt = hiddenAt;
      hiddenAt = null;
      const path = currentPath.current;
      const now = Date.now();
      if (
        wasHiddenAt !== null &&
        now - wasHiddenAt >= SESSION_IDLE_MS &&
        (lastReportedAt.current === null || now - lastReportedAt.current >= SESSION_IDLE_MS) &&
        authReady.current &&
        trackablePath(path)
      ) {
        report(path);
      }
    };

    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => document.removeEventListener("visibilitychange", onVisibilityChange);
  }, [report]);

  useEffect(
    () => () => {
      for (const timer of retryTimers.current) window.clearTimeout(timer);
      retryTimers.current.clear();
    },
    [],
  );

  return null;
}
