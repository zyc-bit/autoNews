"use client";

// 用户信箱：顶栏入口、未读角标与游标分页面板。
// 未打开时只轮询轻量未读数；打开后才加载消息正文。

import { useCallback, useEffect, useRef, useState } from "react";
import { AnimatePresence, motion, type Variants } from "framer-motion";
import * as api from "@/lib/api";
import { relativeTime } from "@/lib/shared/format";
import { useUser } from "@/lib/auth/user";

const PAGE_SIZE = 20;
const POLL_INTERVAL_MS = 30_000;

const panelVariants: Variants = {
  hidden: { opacity: 0, y: -6, scale: 0.98 },
  show: {
    opacity: 1,
    y: 0,
    scale: 1,
    transition: { duration: 0.25, ease: [0.16, 1, 0.3, 1] },
  },
  exit: {
    opacity: 0,
    y: -6,
    scale: 0.98,
    transition: { duration: 0.15, ease: "easeIn" },
  },
};
const listVariants: Variants = {
  hidden: {},
  show: { transition: { staggerChildren: 0.035 } },
};
const itemVariants: Variants = {
  hidden: { opacity: 0, y: 8 },
  show: { opacity: 1, y: 0, transition: { duration: 0.26, ease: [0.16, 1, 0.3, 1] } },
};

function MailIcon() {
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
      <rect x="3" y="5" width="18" height="14" rx="2" />
      <path d="m3 7 9 6 9-6" />
    </svg>
  );
}

function notificationLabel(type: api.ApiNotification["type"]): string {
  if (type === "announcement") return "系统公告";
  if (type === "source_no_update") return "订阅提醒";
  return "互动提醒";
}

function notificationError(cause: unknown, fallback: string): string {
  if (!api.isApiError(cause)) return fallback;
  if (cause.status === 0) return "网络连接失败，请检查网络后重试";
  if (cause.status >= 500) return "信箱服务暂时不可用，请稍后重试";
  return cause.message || fallback;
}

function positiveInteger(value: unknown): number | null {
  const parsed =
    typeof value === "number"
      ? value
      : typeof value === "string" && /^[1-9]\d*$/.test(value)
        ? Number(value)
        : Number.NaN;
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null;
}

/** parentId 表示定向回复；同时兼容可能出现的 targetType/parentReplyId。 */
function boardReplyTargetsReply(notification: api.ApiBoardReplyNotification): boolean {
  const metadata: unknown = notification.metadata;
  if (typeof metadata !== "object" || metadata === null) return false;
  const values = metadata as Record<string, unknown>;
  return (
    values.targetType === "reply" ||
    positiveInteger(values.parentId) !== null ||
    positiveInteger(values.parentReplyId) !== null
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
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loadMoreError, setLoadMoreError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [needLogin, setNeedLogin] = useState(false);
  const [markingAll, setMarkingAll] = useState(false);
  const [markingIds, setMarkingIds] = useState<Set<number>>(new Set());

  const activeUserId = useRef(user?.id ?? null);
  activeUserId.current = user?.id ?? null;
  // 新的首页请求会使旧的首页/追加请求失效，避免乱序覆盖。
  const listEpoch = useRef(0);
  // 已读操作会使进行中的角标轮询失效，避免旧计数回写。
  const unreadEpoch = useRef(0);

  const loadFirstPage = useCallback(async () => {
    const requestUserId = activeUserId.current;
    if (!requestUserId) return;
    const epoch = ++listEpoch.current;
    const countEpoch = ++unreadEpoch.current;
    // 新首页已取代旧的追加请求；立即解锁“加载更多”，
    // 不等待 stale request 的 finally（它不能清理新 epoch 的状态）。
    setLoadingMore(false);
    // 旧游标只属于上一份首页快照，刷新期间不得再用它发起追加。
    setNextCursor(null);
    setLoading(true);
    setError(null);
    setLoadMoreError(null);
    try {
      const data = await api.listNotifications({ limit: PAGE_SIZE });
      if (activeUserId.current !== requestUserId || listEpoch.current !== epoch) return;
      setNotifications(data.notifications);
      if (unreadEpoch.current === countEpoch) setUnreadCount(data.unreadCount);
      setNextCursor(data.nextCursor ?? null);
      setNeedLogin(false);
    } catch (cause) {
      if (activeUserId.current !== requestUserId || listEpoch.current !== epoch) return;
      if (api.isApiError(cause, 401)) {
        setNeedLogin(true);
      } else {
        setError(notificationError(cause, "加载信箱失败，请稍后重试"));
      }
    } finally {
      if (activeUserId.current === requestUserId && listEpoch.current === epoch) {
        setLoading(false);
      }
    }
  }, []);

  // 顶栏轮询不拉取正文，也不干扰已翻开的列表。
  const refreshUnreadCount = useCallback(async () => {
    const requestUserId = activeUserId.current;
    if (!requestUserId) return;
    const epoch = ++unreadEpoch.current;
    try {
      const data = await api.getNotificationsUnreadCount();
      if (activeUserId.current !== requestUserId || unreadEpoch.current !== epoch) return;
      setUnreadCount(data.unreadCount);
      setNeedLogin(false);
    } catch (cause) {
      if (activeUserId.current !== requestUserId || unreadEpoch.current !== epoch) return;
      if (api.isApiError(cause, 401)) setNeedLogin(true);
      // 网络短暂失败时保留角标，下个轮询周期再试。
    }
  }, []);

  useEffect(() => {
    if (!user) {
      listEpoch.current += 1;
      unreadEpoch.current += 1;
      setNotifications(null);
      setUnreadCount(0);
      setNextCursor(null);
      setLoading(false);
      setLoadingMore(false);
      setError(null);
      setLoadMoreError(null);
      setActionError(null);
      setNeedLogin(false);
      setMarkingAll(false);
      setMarkingIds(new Set());
      setOpen(false);
      return;
    }

    listEpoch.current += 1;
    unreadEpoch.current += 1;
    setNotifications(null);
    setUnreadCount(0);
    setNextCursor(null);
    setLoading(false);
    setLoadingMore(false);
    setError(null);
    setLoadMoreError(null);
    setActionError(null);
    setNeedLogin(false);
    setMarkingAll(false);
    setMarkingIds(new Set());
    setOpen(false);
    void refreshUnreadCount();
    const timer = window.setInterval(() => void refreshUnreadCount(), POLL_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [user, refreshUnreadCount]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open]);

  const toggle = () => {
    if (authLoading) return;
    if (!user) {
      requestLogin();
      return;
    }
    const next = !open;
    setOpen(next);
    if (next) {
      setActionError(null);
      void loadFirstPage();
    }
  };

  const loadMore = async () => {
    const requestUserId = activeUserId.current;
    const cursor = nextCursor;
    const epoch = listEpoch.current;
    if (!requestUserId || !cursor || loading || loadingMore) return;
    setLoadingMore(true);
    setLoadMoreError(null);
    const countEpoch = ++unreadEpoch.current;
    try {
      const data = await api.listNotifications({ cursor, limit: PAGE_SIZE });
      if (activeUserId.current !== requestUserId || listEpoch.current !== epoch) return;
      setNotifications((current) => {
        const existing = new Set((current ?? []).map((item) => item.id));
        return [...(current ?? []), ...data.notifications.filter((item) => !existing.has(item.id))];
      });
      if (unreadEpoch.current === countEpoch) setUnreadCount(data.unreadCount);
      setNextCursor(data.nextCursor ?? null);
      setNeedLogin(false);
    } catch (cause) {
      if (activeUserId.current !== requestUserId || listEpoch.current !== epoch) return;
      if (api.isApiError(cause, 401)) {
        setNeedLogin(true);
      } else {
        setLoadMoreError(notificationError(cause, "加载更多消息失败"));
      }
    } finally {
      if (activeUserId.current === requestUserId && listEpoch.current === epoch) {
        setLoadingMore(false);
      }
    }
  };

  const markOneRead = async (notification: api.ApiNotification) => {
    // 串行已读写入，避免一条失败后的恢复请求被另一条成功写入取消。
    if (notification.readAt !== null || markingIds.size > 0 || markingAll || loading) return;
    const requestUserId = activeUserId.current;
    if (!requestUserId) return;
    const readAt = new Date().toISOString();
    unreadEpoch.current += 1;
    setActionError(null);
    setMarkingIds((current) => new Set(current).add(notification.id));
    setNotifications(
      (current) =>
        current?.map((item) => (item.id === notification.id ? { ...item, readAt } : item)) ?? current,
    );
    setUnreadCount((count) => Math.max(0, count - 1));
    try {
      await api.markNotificationsRead([notification.id]);
      if (activeUserId.current !== requestUserId) return;
      // POST 已经是该条消息的权威确认。使在它之前发出的 GET 失效，
      // 并再次合并已读时间，防止旧快照覆盖乐观更新。
      listEpoch.current += 1;
      setLoading(false);
      setLoadingMore(false);
      setNotifications(
        (current) =>
          current?.map((item) =>
            item.id === notification.id ? { ...item, readAt: item.readAt ?? readAt } : item,
          ) ?? current,
      );
      void refreshUnreadCount();
    } catch (cause) {
      if (activeUserId.current !== requestUserId) return;
      if (api.isApiError(cause, 401)) setNeedLogin(true);
      else setActionError(notificationError(cause, "标记已读失败，正在同步最新状态"));
      void loadFirstPage();
    } finally {
      if (activeUserId.current === requestUserId) {
        setMarkingIds((current) => {
          const next = new Set(current);
          next.delete(notification.id);
          return next;
        });
      }
    }
  };

  const markAllRead = async () => {
    if (unreadCount === 0 || markingIds.size > 0 || markingAll || loading || loadingMore) return;
    const requestUserId = activeUserId.current;
    if (!requestUserId) return;
    const readAt = new Date().toISOString();
    unreadEpoch.current += 1;
    setActionError(null);
    setMarkingAll(true);
    setNotifications((current) => current?.map((item) => ({ ...item, readAt: item.readAt ?? readAt })) ?? current);
    setUnreadCount(0);
    try {
      await api.markNotificationsRead();
      if (activeUserId.current !== requestUserId) return;
      // 同单条已读：废弃 POST 之前启动的列表快照，并把已确认的
      // “全部已读”合并回当前列表。
      listEpoch.current += 1;
      setLoading(false);
      setLoadingMore(false);
      setNotifications(
        (current) => current?.map((item) => ({ ...item, readAt: item.readAt ?? readAt })) ?? current,
      );
      void refreshUnreadCount();
    } catch (cause) {
      if (activeUserId.current !== requestUserId) return;
      if (api.isApiError(cause, 401)) setNeedLogin(true);
      else setActionError(notificationError(cause, "全部标记已读失败，正在同步最新状态"));
      void loadFirstPage();
    } finally {
      if (activeUserId.current === requestUserId) setMarkingAll(false);
    }
  };

  const openCommentReply = (notification: api.ApiCommentReplyNotification) => {
    if (notification.readAt === null) void markOneRead(notification);
    setOpen(false);
    onOpenItem?.(notification.itemId);
  };

  const openBoardReply = async (notification: api.ApiBoardReplyNotification) => {
    if (loading || markingAll || markingIds.size > 0) return;
    const postId = api.boardNotificationPostId(notification);
    if (postId === null) {
      setActionError("这条互动提醒缺少讨论定位信息");
      return;
    }
    if (notification.readAt === null) await markOneRead(notification);
    setOpen(false);
    const replyId = positiveInteger(notification.commentId);
    window.location.assign(
      replyId === null
        ? `/board/#post-${postId}`
        : `/board/?thread=${postId}#reply-${replyId}`,
    );
  };

  return (
    <div className="relative">
      <button
        type="button"
        onClick={toggle}
        disabled={authLoading}
        aria-label={unreadCount > 0 ? `信箱，${unreadCount} 条未读` : "信箱"}
        aria-expanded={open}
        aria-haspopup="dialog"
        className="relative flex size-9 items-center justify-center rounded-full border border-line bg-surface text-ink-2 transition-all duration-[180ms] hover:border-brand/50 hover:text-brand-ink disabled:cursor-wait disabled:opacity-60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
      >
        <MailIcon />
        {unreadCount > 0 && (
          <span
            aria-hidden="true"
            className="absolute -right-1 -top-1 flex h-4 min-w-4 items-center justify-center rounded-chip bg-brand px-1 font-data text-[10px] font-semibold text-canvas glow-brand"
          >
            {unreadCount > 99 ? "99+" : unreadCount}
          </span>
        )}
      </button>

      <AnimatePresence>
        {open && [
          <div
            key="overlay"
            className="fixed inset-0 z-40"
            onClick={() => setOpen(false)}
            aria-hidden="true"
          />,
          <motion.div
            key="panel"
            variants={panelVariants}
            initial="hidden"
            animate="show"
            exit="exit"
            role="dialog"
            aria-label="信箱"
            aria-busy={loading || loadingMore || markingAll}
            className="panel-glass absolute right-0 top-full z-50 mt-2 flex max-h-[76vh] w-[min(92vw,24rem)] flex-col overflow-hidden rounded-pop shadow-pop"
          >
            <div className="flex items-center justify-between gap-2 border-b border-line/70 px-3.5 py-2.5">
              <p className="flex items-baseline gap-2 text-sm font-medium text-ink-2">
                信箱
                {unreadCount > 0 && (
                  <span className="font-data text-[10px] text-brand-ink" aria-live="polite">
                    {unreadCount} 未读
                  </span>
                )}
              </p>
              <button
                type="button"
                onClick={() => void markAllRead()}
                disabled={unreadCount === 0 || markingIds.size > 0 || markingAll || loading || loadingMore}
                className="text-xs text-ink-3 transition-colors duration-[180ms] hover:text-brand-ink disabled:cursor-not-allowed disabled:opacity-40 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
              >
                {markingAll ? "处理中…" : "全部已读"}
              </button>
            </div>

            <div className="min-h-0 flex-1 overflow-y-auto">
              {needLogin ? (
                <div className="px-4 py-9 text-center">
                  <p className="text-sm text-ink-3">登录已失效，重新登录后查看信箱。</p>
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
              ) : notifications === null && (loading || !error) ? (
                <ul className="space-y-4 px-3.5 py-4" aria-label="正在加载信箱">
                  {[0, 1, 2].map((item) => (
                    <li key={item} className="space-y-2" aria-hidden="true">
                      <div className="h-2.5 w-20 animate-shimmer rounded bg-surface-2" />
                      <div className="h-3 w-2/3 animate-shimmer rounded bg-surface-2" />
                      <div className="h-2.5 w-full animate-shimmer rounded bg-surface-2" />
                    </li>
                  ))}
                </ul>
              ) : notifications === null && error ? (
                <div className="px-4 py-9 text-center">
                  <p role="alert" className="text-sm text-danger">
                    {error}
                  </p>
                  <button
                    type="button"
                    onClick={() => void loadFirstPage()}
                    className="mt-3 rounded-lg border border-line-2/60 bg-surface-2/70 px-3 py-1.5 text-xs text-ink-2 transition-all duration-[180ms] hover:border-brand/60 hover:text-brand-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
                  >
                    重试
                  </button>
                </div>
              ) : !notifications || notifications.length === 0 ? (
                <div className="px-4 py-10 text-center">
                  <div className="mx-auto flex size-10 items-center justify-center rounded-full bg-surface-2 text-ink-3">
                    <MailIcon />
                  </div>
                  <p className="mt-3 text-sm font-medium text-ink-2">信箱还是空的</p>
                  <p className="mt-1 text-xs leading-relaxed text-ink-3">
                    系统公告、订阅源动态和互动提醒会显示在这里。
                  </p>
                </div>
              ) : (
                <>
                  {(actionError || error) && (
                    <div role="alert" className="border-b border-danger/20 bg-danger/5 px-3.5 py-2 text-xs text-danger">
                      {actionError ?? error}
                    </div>
                  )}
                  <motion.ul
                    variants={listVariants}
                    initial="hidden"
                    animate="show"
                    className="divide-y divide-line/60"
                  >
                    {notifications.map((notification) => {
                      const unread = notification.readAt === null;
                      const isCommentReply = notification.type === "comment_reply";
                      const isBoardReply = notification.type === "board_reply";
                      const boardPostId = isBoardReply
                        ? api.boardNotificationPostId(notification)
                        : null;
                      return (
                        <motion.li key={notification.id} variants={itemVariants}>
                          <article
                            className={`px-3.5 py-3 transition-colors duration-[180ms] ${
                              unread ? "bg-brand-soft/45" : "hover:bg-surface-2/45"
                            }`}
                          >
                            <div className="flex items-center gap-2">
                              {unread && (
                                <span className="size-1.5 shrink-0 rounded-full bg-brand" aria-label="未读" />
                              )}
                              <span className="rounded-chip bg-surface-2 px-2 py-0.5 text-[10px] font-medium text-ink-3">
                                {notificationLabel(notification.type)}
                              </span>
                              <time
                                dateTime={notification.createdAt}
                                className="ml-auto shrink-0 font-data text-[10px] text-ink-3"
                              >
                                {relativeTime(notification.createdAt)}
                              </time>
                            </div>
                            <h3 className="mt-2 text-[13px] font-semibold leading-snug text-ink">
                              {isCommentReply && notification.fromNickname
                                ? `${notification.fromNickname} 回复了你的评论`
                                : isBoardReply
                                  ? `${notification.fromNickname || "有人"} 回复了你的${
                                      boardReplyTargetsReply(notification) ? "回复" : "帖子"
                                    }`
                                : notification.title}
                            </h3>
                            <p className="mt-1 whitespace-pre-wrap break-words text-[13px] leading-relaxed text-ink-2">
                              {notification.content}
                            </p>
                            <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-2">
                              {(isCommentReply || isBoardReply) && notification.itemTitle && (
                                <p className="min-w-0 flex-1 truncate text-xs text-ink-3">
                                  <span className="text-brand-ink/80">↳</span> {notification.itemTitle}
                                </p>
                              )}
                              <div className="ml-auto flex items-center gap-3">
                                {unread && (
                                  <button
                                    type="button"
                                    onClick={() => void markOneRead(notification)}
                                    disabled={loading || markingAll || markingIds.size > 0}
                                    className="text-xs text-ink-3 transition-colors hover:text-brand-ink disabled:cursor-wait disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
                                  >
                                    {markingIds.has(notification.id) ? "处理中…" : "标为已读"}
                                  </button>
                                )}
                                {isCommentReply && (
                                  <button
                                    type="button"
                                    onClick={() => openCommentReply(notification)}
                                    className="text-xs font-medium text-brand-ink transition-colors hover:text-brand focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
                                  >
                                    查看讨论
                                  </button>
                                )}
                                {isBoardReply && (
                                  <button
                                    type="button"
                                    onClick={() => void openBoardReply(notification)}
                                    disabled={
                                      boardPostId === null ||
                                      loading ||
                                      markingAll ||
                                      markingIds.size > 0
                                    }
                                    title={boardPostId === null ? "这条提醒缺少讨论定位信息" : undefined}
                                    className="text-xs font-medium text-brand-ink transition-colors hover:text-brand disabled:cursor-not-allowed disabled:text-ink-3 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
                                  >
                                    {markingIds.has(notification.id) ? "正在打开…" : "查看讨论"}
                                  </button>
                                )}
                              </div>
                            </div>
                          </article>
                        </motion.li>
                      );
                    })}
                  </motion.ul>

                  {(nextCursor || loadMoreError) && (
                    <div className="border-t border-line/60 px-3.5 py-3 text-center">
                      {loadMoreError && (
                        <p role="alert" className="mb-2 text-xs text-danger">
                          {loadMoreError}
                        </p>
                      )}
                      {nextCursor && (
                        <button
                          type="button"
                          onClick={() => void loadMore()}
                          disabled={loading || loadingMore}
                          className="rounded-lg border border-line-2/60 bg-surface-2/70 px-3.5 py-1.5 text-xs text-ink-2 transition-all duration-[180ms] hover:border-brand/60 hover:text-brand-ink disabled:cursor-wait disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
                        >
                          {loading || loadingMore ? "加载中…" : loadMoreError ? "重试加载" : "加载更多"}
                        </button>
                      )}
                    </div>
                  )}
                </>
              )}
            </div>
          </motion.div>,
        ]}
      </AnimatePresence>
    </div>
  );
}
