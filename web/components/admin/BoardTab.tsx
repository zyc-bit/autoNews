"use client";

// 社区帖子审核列表。列表只下载主题摘要，完整上下文通过公开帖子页查看；管理员
// 删除使用独立的 /api/admin 路径，不受普通用户“只能删除本人内容”的限制。

import { useCallback, useEffect, useRef, useState } from "react";
import UserAvatar from "@/components/auth/UserAvatar";
import DataError from "@/components/ui/DataError";
import {
  deleteAdminBoardPost,
  listAdminBoardPosts,
  type AdminBoardPost,
  type AdminBoardSort,
} from "@/lib/admin/adminApi";
import { isApiError } from "@/lib/api";
import { formatDateTime, relativeTime } from "@/lib/shared/format";
import { Panel, SectionTitle } from "./Primitives";

const PAGE_SIZE = 20;
const BODY_EXCERPT_LENGTH = 220;
const FOCUS_RING =
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand";

const SORTS: { key: AdminBoardSort; label: string }[] = [
  { key: "latest", label: "最新优先" },
  { key: "popular", label: "热门优先" },
];

function excerpt(value: string, maximum = BODY_EXCERPT_LENGTH): string {
  const compact = value.replace(/\s+/g, " ").trim();
  const characters = Array.from(compact);
  if (characters.length <= maximum) return compact;
  return `${characters.slice(0, maximum).join("").trimEnd()}…`;
}

function postTitle(post: AdminBoardPost): string {
  return post.title?.trim() || excerpt(post.body, 72) || "未命名讨论";
}

function postUrl(postId: number): string {
  return `/board/?thread=${encodeURIComponent(String(postId))}#post-${postId}`;
}

function BoardListSkeleton() {
  return (
    <div role="status" aria-live="polite" className="mt-4 space-y-2">
      <span className="sr-only">正在加载社区帖子</span>
      {[0, 1, 2].map((index) => (
        <div
          key={index}
          aria-hidden="true"
          className="rounded-lg border border-line-2/50 bg-surface-2/35 px-4 py-4"
        >
          <div className="flex items-center gap-2.5">
            <span className="size-7 animate-shimmer rounded-full bg-surface-2" />
            <span className="h-2.5 w-28 animate-shimmer rounded bg-surface-2" />
          </div>
          <span className="mt-3 block h-3 w-2/3 animate-shimmer rounded bg-surface-2" />
          <span className="mt-2 block h-2.5 w-full max-w-xl animate-shimmer rounded bg-surface-2" />
        </div>
      ))}
    </div>
  );
}

export default function BoardTab({
  refreshKey,
  onSelectUser,
  onUnauthorized,
  onDisabled,
}: {
  /** 顶栏刷新成功后变化，使当前帖子分区也重新读取第一页。 */
  refreshKey: string | null;
  onSelectUser: (userId: number) => void;
  onUnauthorized: () => void;
  onDisabled: () => void;
}) {
  const [sort, setSort] = useState<AdminBoardSort>("latest");
  const [posts, setPosts] = useState<AdminBoardPost[]>([]);
  const [total, setTotal] = useState(0);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [confirmingPostId, setConfirmingPostId] = useState<number | null>(null);
  const [deletingPostId, setDeletingPostId] = useState<number | null>(null);
  const [deleteErrors, setDeleteErrors] = useState<Record<number, string>>({});
  const mountedRef = useRef(true);
  const requestEpochRef = useRef(0);
  const requestControllerRef = useRef<AbortController | null>(null);
  const failedLoadRef = useRef<{ cursor: string | null; append: boolean } | null>(null);
  const deleteTriggerRef = useRef<HTMLButtonElement | null>(null);
  const refreshButtonRef = useRef<HTMLButtonElement | null>(null);
  const focusRefreshAfterDeleteRef = useRef(false);

  const loadPage = useCallback(
    async (cursor: string | null, append: boolean, announce = false) => {
      const epoch = ++requestEpochRef.current;
      requestControllerRef.current?.abort();
      const controller = new AbortController();
      requestControllerRef.current = controller;

      if (append) {
        setLoadingMore(true);
      } else {
        setLoading(true);
        setLoadingMore(false);
        setConfirmingPostId(null);
        setDeleteErrors({});
      }
      setError(null);
      if (announce) setNotice(null);

      try {
        const page = await listAdminBoardPosts({
          sort,
          cursor,
          limit: PAGE_SIZE,
          signal: controller.signal,
        });
        if (controller.signal.aborted || epoch !== requestEpochRef.current) return;

        setPosts((current) => {
          if (!append) return page.posts;
          const existing = new Set(current.map((post) => post.id));
          return [...current, ...page.posts.filter((post) => !existing.has(post.id))];
        });
        setTotal(page.total);
        setNextCursor(page.nextCursor);
        failedLoadRef.current = null;
        if (announce) setNotice("社区帖子列表已刷新。");
      } catch (cause) {
        if (controller.signal.aborted || epoch !== requestEpochRef.current) return;
        if (isApiError(cause, 401)) {
          onUnauthorized();
          return;
        }
        if (isApiError(cause, 404)) {
          onDisabled();
          return;
        }
        failedLoadRef.current = { cursor, append };
        setError(cause instanceof Error ? cause.message : "加载社区帖子失败");
      } finally {
        if (epoch === requestEpochRef.current) {
          requestControllerRef.current = null;
          setLoading(false);
          setLoadingMore(false);
        }
      }
    },
    [onDisabled, onUnauthorized, sort],
  );

  useEffect(() => {
    void loadPage(null, false);
  }, [loadPage, refreshKey]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      requestEpochRef.current += 1;
      requestControllerRef.current?.abort();
      requestControllerRef.current = null;
    };
  }, []);

  useEffect(() => {
    if (deletingPostId !== null || !focusRefreshAfterDeleteRef.current) return;
    focusRefreshAfterDeleteRef.current = false;
    window.requestAnimationFrame(() => {
      if (mountedRef.current) refreshButtonRef.current?.focus();
    });
  }, [deletingPostId]);

  function selectSort(nextSort: AdminBoardSort) {
    if (nextSort === sort || loading || deletingPostId !== null) return;
    setPosts([]);
    setTotal(0);
    setNextCursor(null);
    setError(null);
    setNotice(null);
    failedLoadRef.current = null;
    setDeleteErrors({});
    setConfirmingPostId(null);
    setSort(nextSort);
  }

  function requestDelete(postId: number, trigger: HTMLButtonElement) {
    if (deletingPostId !== null) return;
    deleteTriggerRef.current = trigger;
    setConfirmingPostId(postId);
    setNotice(null);
    setDeleteErrors((current) => {
      if (!(postId in current)) return current;
      const next = { ...current };
      delete next[postId];
      return next;
    });
  }

  function cancelDelete() {
    const trigger = deleteTriggerRef.current;
    setConfirmingPostId(null);
    window.requestAnimationFrame(() => {
      if (trigger?.isConnected) trigger.focus();
    });
  }

  function removePost(postId: number) {
    setPosts((current) => current.filter((post) => post.id !== postId));
  }

  async function deletePost(post: AdminBoardPost) {
    if (deletingPostId !== null) return;
    setDeletingPostId(post.id);
    setNotice(null);
    setDeleteErrors((current) => {
      const next = { ...current };
      delete next[post.id];
      return next;
    });
    try {
      await deleteAdminBoardPost(post.id);
      if (!mountedRef.current) return;
      removePost(post.id);
      setConfirmingPostId(null);
      focusRefreshAfterDeleteRef.current = true;
      setNotice(
        post.replyCount > 0
          ? `帖子 #${post.id} 及其 ${post.replyCount} 条回复已删除。`
          : `帖子 #${post.id} 已删除。`,
      );
      // 删除期间顶栏也可能触发刷新；以删除完成后的新快照校准 total 与游标，
      // 避免两个并发响应让总数多减或少减一次。
      await loadPage(null, false);
    } catch (cause) {
      if (!mountedRef.current) return;
      if (isApiError(cause, 401)) {
        onUnauthorized();
        return;
      }
      if (isApiError(cause, 404)) {
        if (cause.message !== "board post not found") {
          onDisabled();
          return;
        }
        removePost(post.id);
        setConfirmingPostId(null);
        focusRefreshAfterDeleteRef.current = true;
        setNotice(`帖子 #${post.id} 已不存在，列表已同步。`);
        await loadPage(null, false);
        return;
      }
      setDeleteErrors((current) => ({
        ...current,
        [post.id]: cause instanceof Error ? cause.message : "删除帖子失败，请稍后再试。",
      }));
    } finally {
      if (mountedRef.current) setDeletingPostId(null);
    }
  }

  function retryFailedLoad() {
    const failed = failedLoadRef.current;
    void loadPage(failed?.cursor ?? null, failed?.append ?? false);
  }

  const busy = loading || loadingMore || deletingPostId !== null;

  return (
    <div className="space-y-4">
      <Panel className="card-holo">
        <SectionTitle
          kicker="Community Moderation"
          title="社区帖子管理"
          aside={
            <span className="whitespace-nowrap font-data text-[11px] text-ink-3">
              已载入 {posts.length.toLocaleString("zh-CN")} / {total.toLocaleString("zh-CN")}
            </span>
          }
        />

        <div className="mt-4 flex flex-col gap-3 border-b border-line-2/50 pb-4 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex flex-wrap items-center gap-1" role="group" aria-label="帖子排序">
            {SORTS.map((entry) => (
              <button
                key={entry.key}
                type="button"
                onClick={() => selectSort(entry.key)}
                disabled={busy}
                aria-pressed={sort === entry.key}
                className={`rounded-chip px-3 py-1.5 text-[12px] transition-colors disabled:cursor-not-allowed disabled:opacity-45 ${
                  sort === entry.key
                    ? "bg-brand-soft font-medium text-brand-ink"
                    : "text-ink-3 hover:bg-surface-2/70 hover:text-ink-2"
                } ${FOCUS_RING}`}
              >
                {entry.label}
              </button>
            ))}
          </div>
          <button
            ref={refreshButtonRef}
            type="button"
            onClick={() => void loadPage(null, false, true)}
            disabled={busy}
            className={`self-start rounded-chip border border-line-2/60 px-3 py-1.5 text-[12px] text-ink-2 transition-colors hover:border-brand/60 hover:text-brand-ink disabled:cursor-not-allowed disabled:opacity-45 sm:self-auto ${FOCUS_RING}`}
          >
            {loading ? "刷新中…" : "↻ 刷新帖子"}
          </button>
        </div>

        <div aria-live="polite" className="min-h-0">
          {notice ? <p className="mt-3 text-[11px] text-success">{notice}</p> : null}
        </div>

        {loading && posts.length === 0 ? <BoardListSkeleton /> : null}

        {error && posts.length === 0 ? (
          <div className="mt-4">
            <DataError message={error} onRetry={retryFailedLoad} compact />
          </div>
        ) : null}

        {!loading && !error && posts.length === 0 ? (
          <div className="mt-4 rounded-lg border border-dashed border-line-2/70 bg-surface-2/25 px-5 py-8 text-center">
            <p className="text-[13px] font-medium text-ink-2">社区里还没有帖子</p>
            <p className="mt-1 text-[11px] text-ink-3">成员发布内容后会出现在这里。</p>
          </div>
        ) : null}

        {posts.length > 0 ? (
          <ul className={`mt-4 space-y-2 ${loading ? "opacity-60 transition-opacity" : ""}`}>
            {posts.map((post) => {
              const deleting = deletingPostId === post.id;
              const confirming = confirmingPostId === post.id;
              const createdExact = formatDateTime(post.createdAt);
              const updatedExact = formatDateTime(post.updatedAt);
              const activityChanged = post.updatedAt !== post.createdAt;
              return (
                <li
                  key={post.id}
                  className="grid gap-3 rounded-lg border border-line-2/55 bg-surface-2/30 px-3.5 py-3.5 sm:px-4 md:grid-cols-[minmax(0,1fr)_auto]"
                >
                  <div className="min-w-0">
                    <div className="flex min-w-0 flex-wrap items-center gap-x-2.5 gap-y-1.5">
                      <button
                        type="button"
                        onClick={() => onSelectUser(post.userId)}
                        disabled={deletingPostId !== null}
                        className={`inline-flex min-w-0 items-center gap-2 rounded-md text-left transition-colors hover:text-brand-ink disabled:cursor-not-allowed disabled:opacity-50 ${FOCUS_RING}`}
                        aria-label={`查看用户 ${post.nickname} 的详情`}
                      >
                        <UserAvatar
                          userId={post.userId}
                          nickname={post.nickname}
                          version={post.avatarVersion}
                          className="size-7"
                        />
                        <span className="max-w-40 truncate text-[12px] font-medium text-ink-2">
                          {post.nickname}
                        </span>
                      </button>
                      <span className="font-data text-[10px] text-ink-3">#{post.id}</span>
                      <span className="text-[11px] text-ink-3" title={createdExact || undefined}>
                        发布于 {relativeTime(post.createdAt) || createdExact || "未知时间"}
                      </span>
                      {activityChanged ? (
                        <span className="text-[11px] text-ink-3" title={updatedExact || undefined}>
                          · 活跃于 {relativeTime(post.updatedAt) || updatedExact || "未知时间"}
                        </span>
                      ) : null}
                    </div>

                    <h3 className="mt-2 break-words text-[14px] font-semibold leading-relaxed text-ink">
                      {postTitle(post)}
                    </h3>
                    <p className="mt-1 line-clamp-3 break-words text-[12px] leading-relaxed text-ink-3">
                      {excerpt(post.body) || "（正文为空）"}
                    </p>
                    <p className="mt-2 font-data text-[10px] text-ink-3">
                      {post.replyCount > 0 ? `${post.replyCount} 条回复` : "暂无回复"}
                    </p>
                  </div>

                  <div className="flex items-start gap-2 md:min-w-24 md:flex-col md:items-stretch">
                    <a
                      href={postUrl(post.id)}
                      target="_blank"
                      rel="noopener noreferrer"
                      className={`rounded-lg border border-line-2/60 px-3 py-1.5 text-center text-[11px] text-ink-2 transition-colors hover:border-brand/60 hover:text-brand-ink ${FOCUS_RING}`}
                    >
                      查看原帖
                    </a>
                    <button
                      type="button"
                      hidden={confirming}
                      onClick={(event) => requestDelete(post.id, event.currentTarget)}
                      disabled={deletingPostId !== null || loading || loadingMore}
                      className="rounded-lg border border-danger/35 bg-danger/5 px-3 py-1.5 text-[11px] text-danger transition-colors hover:border-danger/60 hover:bg-danger/10 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-danger disabled:cursor-not-allowed disabled:opacity-45"
                    >
                      删除帖子
                    </button>
                  </div>

                  {confirming ? (
                    <div
                      role="alert"
                      className="rounded-lg border border-danger/35 bg-danger/5 px-3.5 py-3 md:col-span-2"
                    >
                      <p className="break-words text-[12px] font-medium text-danger">
                        确认永久删除“{postTitle(post)}”？
                      </p>
                      <p className="mt-1 text-[11px] leading-relaxed text-ink-2">
                        {post.replyCount > 0
                          ? `主题及其 ${post.replyCount} 条回复将一并删除。此操作无法撤销。`
                          : "该主题将从社区永久移除。此操作无法撤销。"}
                      </p>
                      <div className="mt-3 flex flex-wrap gap-2">
                        <button
                          type="button"
                          autoFocus
                          onClick={cancelDelete}
                          disabled={deleting}
                          className={`rounded-lg border border-line-2/60 px-3 py-1.5 text-[11px] text-ink-2 transition-colors hover:border-brand/60 disabled:cursor-not-allowed disabled:opacity-45 ${FOCUS_RING}`}
                        >
                          取消
                        </button>
                        <button
                          type="button"
                          onClick={() => void deletePost(post)}
                          disabled={deleting}
                          className="rounded-lg bg-danger px-3 py-1.5 text-[11px] font-medium text-white transition-opacity hover:opacity-90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-danger disabled:cursor-not-allowed disabled:opacity-45"
                        >
                          {deleting ? "删除中…" : "确认永久删除"}
                        </button>
                      </div>
                    </div>
                  ) : null}

                  {deleteErrors[post.id] ? (
                    <p role="alert" className="text-[11px] text-danger md:col-span-2">
                      删除失败：{deleteErrors[post.id]}
                    </p>
                  ) : null}
                </li>
              );
            })}
          </ul>
        ) : null}

        {error && posts.length > 0 ? (
          <div className="mt-3">
            <DataError message={error} onRetry={retryFailedLoad} compact />
          </div>
        ) : null}

        {nextCursor && posts.length > 0 && !error ? (
          <div className="mt-4 flex justify-center border-t border-line-2/50 pt-4">
            <button
              type="button"
              onClick={() => void loadPage(nextCursor, true)}
              disabled={busy}
              className={`rounded-chip border border-line-2/60 px-5 py-2 text-[12px] text-ink-2 transition-colors hover:border-brand/60 hover:text-brand-ink disabled:cursor-not-allowed disabled:opacity-45 ${FOCUS_RING}`}
            >
              {loadingMore
                ? "加载中…"
                : `加载更多（${posts.length.toLocaleString("zh-CN")} / ${total.toLocaleString("zh-CN")}）`}
            </button>
          </div>
        ) : null}
      </Panel>
    </div>
  );
}
