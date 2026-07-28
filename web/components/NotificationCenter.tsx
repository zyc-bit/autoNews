"use client";

// 站内通知中心：顶栏铃铛 + 未读角标 + 玻璃下拉面板。
// - 登录后每 30s 轮询一次（驱动角标），组件卸载/退出登录时清理；
// - 打开面板立即刷新；点击通知标已读并回调 onOpenItem 跳转条目；
// - 未登录点铃铛唤起昵称登录框；会话失效（401）后面板内给出重新登录引导。
// 数据走 lib/api 直调：需要 isApiError 精确识别 401（queries 层会把状态码归并成文案）。

import { useCallback, useEffect, useRef, useState } from "react";
import { AnimatePresence, motion, type Variants } from "framer-motion";
import * as api from "@/lib/api";
import { relativeTime } from "@/lib/format";
import { useUser } from "@/lib/user";

const POLL_INTERVAL_MS = 30_000;

/** 面板入场：轻微上移 + 缩放，缓动与设计令牌 --ease-emphasized 一致。 */
const panelVariants: Variants = {
  hidden: { opacity: 0, y: -6, scale: 0.98 },
  show: { opacity: 1, y: 0, scale: 1, transition: { duration: 0.25, ease: [0.16, 1, 0.3, 1] } },
  exit: { opacity: 0, y: -6, scale: 0.98, transition: { duration: 0.15, ease: "easeIn" } },
};
const listVariants: Variants = {
  hidden: {},
  show: { transition: { staggerChildren: 0.04 } },
};
const itemVariants: Variants = {
  hidden: { opacity: 0, y: 8 },
  show: { opacity: 1, y: 0, transition: { duration: 0.3, ease: [0.16, 1, 0.3, 1] } },
};

function BellIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.6}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className="size-[18px]"
    >
      <path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9" />
      <path d="M13.73 21a2 2 0 0 1-3.46 0" />
    </svg>
  );
}

export default function NotificationCenter({
  onOpenItem,
}: {
  onOpenItem?: (itemId: string) => void;
}) {
  const { user, authLoading, requestLogin } = useUser();
  const [open, setOpen] = useState(false);
  const [notifications, setNotifications] = useState<api.ApiNotification[] | null>(null);
  const [unreadCount, setUnreadCount] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // 会话失效（401）：面板内显示重新登录引导，身份恢复后自动复位。
  const [needLogin, setNeedLogin] = useState(false);
  const activeUserId = useRef(user?.id ?? null);
  activeUserId.current = user?.id ?? null;
  const refreshEpoch = useRef(0);

  // silent=true 为轮询/后台刷新：不动 loading 与错误态，失败保持现状下轮再试。
  const refresh = useCallback(async (silent = false) => {
    const requestUserId = activeUserId.current;
    if (!requestUserId) return;
    const epoch = ++refreshEpoch.current;
    if (!silent) setLoading(true);
    try {
      const data = await api.listNotifications();
      if (activeUserId.current !== requestUserId || refreshEpoch.current !== epoch) return;
      setNotifications(data.notifications);
      setUnreadCount(data.unreadCount);
      setNeedLogin(false);
      setError(null);
    } catch (cause) {
      if (activeUserId.current !== requestUserId || refreshEpoch.current !== epoch) return;
      if (api.isApiError(cause, 401)) setNeedLogin(true);
      else if (!silent) setError(api.isApiError(cause) ? cause.message : "加载通知失败，请稍后重试");
    } finally {
      if (
        !silent &&
        activeUserId.current === requestUserId &&
        refreshEpoch.current === epoch
      ) {
        setLoading(false);
      }
    }
  }, []);

  // 登录后轮询（含首次立即拉取）；退出登录清空本地状态并收起面板。
  useEffect(() => {
    if (!user) {
      refreshEpoch.current += 1;
      setNotifications(null);
      setUnreadCount(0);
      setLoading(false);
      setNeedLogin(false);
      setOpen(false);
      return;
    }
    refreshEpoch.current += 1;
    setNotifications(null);
    setUnreadCount(0);
    setLoading(false);
    setNeedLogin(false);
    setError(null);
    void refresh(true);
    const timer = window.setInterval(() => void refresh(true), POLL_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [user, refresh]);

  const toggle = () => {
    if (authLoading) return;
    if (!user) {
      requestLogin();
      return;
    }
    const next = !open;
    setOpen(next);
    if (next) void refresh(); // 打开面板立即刷新
  };

  // 点击某条通知：乐观标已读（失败不阻塞跳转），回调打开条目并收起面板。
  const openNotification = (n: api.ApiNotification) => {
    if (n.readAt === null) {
      const readAt = new Date().toISOString();
      setNotifications(
        (prev) => prev?.map((x) => (x.id === n.id ? { ...x, readAt } : x)) ?? prev,
      );
      setUnreadCount((c) => Math.max(0, c - 1));
      api.markNotificationsRead([n.id]).catch(() => {});
    }
    setOpen(false);
    onOpenItem?.(n.itemId);
  };

  const markAllRead = () => {
    const readAt = new Date().toISOString();
    setNotifications((prev) => prev?.map((x) => ({ ...x, readAt: x.readAt ?? readAt })) ?? prev);
    setUnreadCount(0);
    api.markNotificationsRead().catch(() => void refresh(true)); // 失败则回拉到服务端真实状态
  };

  return (
    <div className="relative">
      <button
        type="button"
        onClick={toggle}
        aria-label={unreadCount > 0 ? `通知，${unreadCount} 条未读` : "通知"}
        aria-expanded={open}
        aria-haspopup="dialog"
        className="relative flex size-9 items-center justify-center rounded-full border border-line bg-surface text-ink-2 transition-all duration-[180ms] hover:border-brand/50 hover:text-brand-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
      >
        <BellIcon />
        {unreadCount > 0 && (
          <span className="absolute -right-1 -top-1 flex h-4 min-w-4 items-center justify-center rounded-chip bg-brand px-1 font-data text-[10px] font-semibold text-canvas glow-brand">
            {unreadCount > 99 ? "99+" : unreadCount}
          </span>
        )}
      </button>

      <AnimatePresence>
        {open && [
          // 透明遮罩：点击面板外任意处关闭
          <div key="overlay" className="fixed inset-0 z-40" onClick={() => setOpen(false)} aria-hidden="true" />,
          <motion.div
            key="panel"
            variants={panelVariants}
            initial="hidden"
            animate="show"
            exit="exit"
            role="dialog"
            aria-label="通知"
            className="panel-glass absolute right-0 top-full z-50 mt-2 flex max-h-[70vh] w-[min(92vw,22rem)] flex-col overflow-hidden rounded-pop shadow-pop"
          >
            <div className="flex items-center justify-between gap-2 border-b border-line/70 px-3.5 py-2.5">
              <p className="flex items-baseline gap-2 text-xs font-medium text-ink-2">
                通知
                {unreadCount > 0 && (
                  <span className="font-data text-[10px] text-brand-ink">{unreadCount} 未读</span>
                )}
              </p>
              <button
                type="button"
                onClick={markAllRead}
                disabled={unreadCount === 0}
                className="text-xs text-ink-3 transition-colors duration-[180ms] hover:text-brand-ink disabled:cursor-not-allowed disabled:opacity-40 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
              >
                全部已读
              </button>
            </div>

            <div className="min-h-0 flex-1 overflow-y-auto">
              {needLogin ? (
                <div className="px-4 py-8 text-center">
                  <p className="text-sm text-ink-3">登录已失效，重新登录后查看通知。</p>
                  <button
                    type="button"
                    onClick={() => {
                      setOpen(false);
                      requestLogin();
                    }}
                    className="mt-3 rounded-lg bg-brand px-3.5 py-1.5 text-sm font-medium text-canvas transition-all duration-[180ms] hover:bg-brand-ink hover:glow-brand focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
                  >
                    重新登录
                  </button>
                </div>
              ) : notifications === null && loading ? (
                <ul className="space-y-2.5 px-3.5 py-3" aria-hidden="true">
                  {[0, 1, 2].map((i) => (
                    <li key={i} className="space-y-2">
                      <div className="h-2.5 w-32 animate-shimmer rounded bg-surface-2" />
                      <div className="h-2.5 w-full animate-shimmer rounded bg-surface-2" />
                    </li>
                  ))}
                </ul>
              ) : notifications === null && error ? (
                <div className="px-4 py-8 text-center">
                  <p role="alert" className="text-xs text-danger">
                    {error}
                  </p>
                  <button
                    type="button"
                    onClick={() => void refresh()}
                    className="mt-3 rounded-lg border border-line-2/60 bg-surface-2/70 px-3 py-1.5 text-xs text-ink-2 transition-all duration-[180ms] hover:border-brand/60 hover:text-brand-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
                  >
                    重试
                  </button>
                </div>
              ) : !notifications || notifications.length === 0 ? (
                <div className="px-4 py-8 text-center">
                  <p className="text-sm text-ink-2">暂无通知</p>
                  <p className="mt-1 text-xs text-ink-3">有人回复你的评论时会在这里提醒你。</p>
                </div>
              ) : (
                <motion.ul
                  variants={listVariants}
                  initial="hidden"
                  animate="show"
                  className="divide-y divide-line/60"
                >
                  {notifications.map((n) => {
                    const unread = n.readAt === null;
                    return (
                      <motion.li key={n.id} variants={itemVariants}>
                        <button
                          type="button"
                          onClick={() => openNotification(n)}
                          className={`block w-full px-3.5 py-3 text-left transition-colors duration-[180ms] hover:bg-surface-2/70 focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-brand ${
                            unread ? "bg-brand-soft/50" : ""
                          }`}
                        >
                          <p className="flex items-center gap-2 text-xs">
                            {unread && (
                              <span className="size-1.5 shrink-0 rounded-full bg-brand" aria-label="未读" />
                            )}
                            <span className="font-medium text-ink">{n.fromNickname}</span>
                            <span className="text-ink-3">回复了你的评论</span>
                            <span className="ml-auto shrink-0 font-data text-[10px] text-ink-3">
                              {relativeTime(n.createdAt)}
                            </span>
                          </p>
                          <p className="mt-1 line-clamp-2 break-words text-[13px] leading-relaxed text-ink-2">
                            {n.excerpt}
                          </p>
                          {n.itemTitle && (
                            <p className="mt-1 truncate text-xs text-ink-3">
                              <span className="text-brand-ink/80">↳</span> {n.itemTitle}
                            </p>
                          )}
                        </button>
                      </motion.li>
                    );
                  })}
                </motion.ul>
              )}
            </div>
          </motion.div>,
        ]}
      </AnimatePresence>
    </div>
  );
}
