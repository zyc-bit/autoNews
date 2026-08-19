"use client";

// 全站发帖：主题列表与轻量回复串。列表可公开阅读，发帖/回复需要登录。
// 数据访问集中在 lib/api.ts，组件只负责交互状态与展示，便于后端合同演进。

import { useCallback, useEffect, useRef, useState } from "react";
import { motion, type Variants } from "framer-motion";
import * as api from "@/lib/api";
import { relativeTime } from "@/lib/shared/format";
import { useUser } from "@/lib/auth/user";
import UserAvatar from "@/components/auth/UserAvatar";

type BoardSort = "latest" | "popular";

type ReplyDraft = {
  body: string;
  targetId: number | null;
  targetNickname: string | null;
};

type ShareFeedback = {
  message: string;
  manualUrl?: string;
  error?: boolean;
};

type BoardUser = {
  id: string;
  nickname: string;
};

const EMPTY_REPLY_DRAFT: ReplyDraft = {
  body: "",
  targetId: null,
  targetNickname: null,
};

const listVariants: Variants = {
  hidden: {},
  show: { transition: { staggerChildren: 0.055 } },
};

const postVariants: Variants = {
  hidden: { opacity: 0, y: 10 },
  show: {
    opacity: 1,
    y: 0,
    transition: { duration: 0.38, ease: [0.16, 1, 0.3, 1] },
  },
};

const FOCUS_RING =
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand";

function BubbleIcon({ className = "size-5" }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.6}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className={className}
    >
      <path d="M21 11.5a8.38 8.38 0 0 1-9 8.5 9.6 9.6 0 0 1-4.1-.9L3 21l1.9-4.1A8.2 8.2 0 0 1 3 11.5 8.38 8.38 0 0 1 12 3a8.38 8.38 0 0 1 9 8.5Z" />
      <path d="M8 11.5h.01M12 11.5h.01M16 11.5h.01" strokeWidth={2.3} />
    </svg>
  );
}

function ReplyIcon({ className = "size-3.5" }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.7}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className={className}
    >
      <path d="m9 17-5-5 5-5" />
      <path d="M4 12h10a6 6 0 0 1 6 6v1" />
    </svg>
  );
}

function SortIcon({ className = "size-3.5" }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.7}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className={className}
    >
      <path d="M4 6h16M7 12h10M10 18h4" />
    </svg>
  );
}

function copyWithLegacyTextarea(value: string): boolean {
  const textarea = document.createElement("textarea");
  textarea.value = value;
  textarea.readOnly = true;
  textarea.setAttribute("aria-hidden", "true");
  textarea.style.position = "fixed";
  textarea.style.left = "-9999px";
  textarea.style.opacity = "0";
  document.body.appendChild(textarea);
  textarea.select();
  textarea.setSelectionRange(0, value.length);
  try {
    return document.execCommand("copy");
  } catch {
    return false;
  } finally {
    textarea.remove();
  }
}

function isAbortError(cause: unknown): boolean {
  return (
    typeof cause === "object" &&
    cause !== null &&
    "name" in cause &&
    cause.name === "AbortError"
  );
}

function normalizeReply(reply: api.ApiBoardReply): api.ApiBoardReply {
  const author = reply.author;
  return {
    ...reply,
    id: Number(reply.id),
    postId: Number(reply.postId),
    userId: Number(reply.userId ?? author?.id ?? 0),
    nickname: reply.nickname ?? author?.nickname ?? "匿名用户",
    avatarVersion: reply.avatarVersion ?? author?.avatarVersion ?? null,
    parentId: reply.parentId == null ? null : Number(reply.parentId),
    replyToNickname: reply.replyToNickname ?? null,
  };
}

function normalizePost(post: api.ApiBoardPost): api.ApiBoardPost {
  const author = post.author;
  return {
    ...post,
    id: Number(post.id),
    title: post.title?.trim() || null,
    userId: Number(post.userId ?? author?.id ?? 0),
    nickname: post.nickname ?? author?.nickname ?? "匿名用户",
    avatarVersion: post.avatarVersion ?? author?.avatarVersion ?? null,
    replyCount: Number.isFinite(Number(post.replyCount)) ? Number(post.replyCount) : 0,
    replies: Array.isArray(post.replies) ? post.replies.map(normalizeReply) : undefined,
  };
}

function BoardReply({
  reply,
  canInteract,
  isOwner,
  deleteConfirming,
  deleting,
  deleteError,
  onReply,
  onRequestDelete,
  onCancelDelete,
  onConfirmDelete,
}: {
  reply: api.ApiBoardReply;
  canInteract: boolean;
  isOwner: boolean;
  deleteConfirming: boolean;
  deleting: boolean;
  deleteError: string | null;
  onReply: () => void;
  onRequestDelete: () => void;
  onCancelDelete: () => void;
  onConfirmDelete: () => void;
}) {
  return (
    <li
      id={`reply-${reply.id}`}
      tabIndex={-1}
      className="flex gap-2.5 rounded-card bg-surface-2/55 px-3 py-2.5 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
    >
      <UserAvatar
        userId={reply.userId}
        nickname={reply.nickname}
        version={reply.avatarVersion}
        className="size-6"
        badgeClassName="bg-linear-to-br from-brand/25 to-accent/20 text-[10px] font-semibold text-brand-ink ring-1 ring-brand/30"
      />
      <div className="min-w-0 flex-1">
        <p className="flex flex-wrap items-baseline gap-x-2 text-xs">
          <span className="font-medium text-ink-2">{reply.nickname}</span>
          {reply.replyToNickname && (
            <span className="text-brand-ink">回复 @{reply.replyToNickname}</span>
          )}
          <span className="font-data text-[11px] text-ink-3">
            {relativeTime(reply.createdAt)}
          </span>
        </p>
        <p className="mt-1 whitespace-pre-wrap break-words text-sm leading-relaxed text-ink">
          {reply.body}
        </p>
        <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px]">
          <button
            type="button"
            onClick={onReply}
            disabled={!canInteract || deleting}
            className={`text-ink-3 transition-colors duration-[180ms] hover:text-brand-ink disabled:cursor-wait disabled:opacity-45 ${FOCUS_RING}`}
          >
            回复
          </button>
          {isOwner && !deleteConfirming && (
            <button
              type="button"
              onClick={onRequestDelete}
              disabled={deleting || !canInteract}
              className={`text-ink-3/80 transition-colors duration-[180ms] hover:text-danger disabled:cursor-wait disabled:opacity-45 ${FOCUS_RING}`}
            >
              删除
            </button>
          )}
          {isOwner && deleteConfirming && (
            <span className="inline-flex flex-wrap items-center gap-2">
              <span className="text-danger">确认删除这条回复？</span>
              <button
                type="button"
                autoFocus
                onClick={onConfirmDelete}
                disabled={deleting}
                className={`font-medium text-danger transition-colors hover:text-ink disabled:cursor-wait disabled:opacity-50 ${FOCUS_RING}`}
              >
                {deleting ? "删除中…" : "确认删除"}
              </button>
              {!deleting && (
                <button
                  type="button"
                  onClick={onCancelDelete}
                  className={`text-ink-3 transition-colors hover:text-ink ${FOCUS_RING}`}
                >
                  取消
                </button>
              )}
            </span>
          )}
        </div>
        {deleteError && (
          <p role="alert" className="mt-1.5 text-xs text-danger">
            {deleteError}
          </p>
        )}
      </div>
    </li>
  );
}

function BoardPostCard({
  post,
  expanded,
  onToggle,
  onRefresh,
  refreshing,
  refreshError,
  replyDraft,
  onReply,
  onReplyBodyChange,
  onCancelReplyTarget,
  onSubmitReply,
  replyPosting,
  replyError,
  user,
  authLoading,
  deleteConfirmKey,
  deletingKey,
  deleteErrors,
  onRequestDelete,
  onCancelDelete,
  onDeletePost,
  onDeleteReply,
  onShare,
  sharing,
  shareFeedback,
}: {
  post: api.ApiBoardPost;
  expanded: boolean;
  onToggle: () => void;
  onRefresh: () => void;
  refreshing: boolean;
  refreshError: string | null;
  replyDraft: ReplyDraft;
  onReply: (reply: api.ApiBoardReply | null) => void;
  onReplyBodyChange: (value: string) => void;
  onCancelReplyTarget: () => void;
  onSubmitReply: () => void;
  replyPosting: boolean;
  replyError: string | null;
  user: BoardUser | null;
  authLoading: boolean;
  deleteConfirmKey: string | null;
  deletingKey: string | null;
  deleteErrors: Record<string, string>;
  onRequestDelete: (key: string) => void;
  onCancelDelete: () => void;
  onDeletePost: () => void;
  onDeleteReply: (replyId: number) => void;
  onShare: () => void;
  sharing: boolean;
  shareFeedback: ShareFeedback | null;
}) {
  const replyInputRef = useRef<HTMLTextAreaElement>(null);
  const focusReplyWhenExpanded = useRef(false);
  const replies = post.replies ?? [];
  const hasReplies = replies.length > 0;
  const replyLabel = post.replyCount === 0 ? "查看回复" : `${post.replyCount} 条回复`;
  const showBody = !post.title || post.body !== post.title;
  const postDeleteKey = `post:${post.id}`;
  const postDeleting = deletingKey === postDeleteKey;
  const isPostOwner = user != null && String(post.userId) === user.id;

  useEffect(() => {
    if (!expanded || !focusReplyWhenExpanded.current || authLoading || !user) return;
    focusReplyWhenExpanded.current = false;
    replyInputRef.current?.focus();
  }, [expanded, authLoading, user]);

  const startReply = (reply: api.ApiBoardReply | null) => {
    focusReplyWhenExpanded.current = true;
    onReply(reply);
    window.requestAnimationFrame(() => replyInputRef.current?.focus());
  };

  return (
    <motion.article
      id={`post-${post.id}`}
      tabIndex={-1}
      variants={postVariants}
      className="group rounded-pop border border-line bg-surface/90 shadow-card backdrop-blur-sm transition-all duration-[180ms] hover:-translate-y-px hover:border-line-2 hover:shadow-pop focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
    >
      <div className="p-4 sm:p-5">
        <div className="flex gap-3">
          <UserAvatar
            userId={post.userId}
            nickname={post.nickname}
            version={post.avatarVersion}
            className="size-9 sm:size-10"
            badgeClassName="bg-linear-to-br from-brand/25 to-accent/20 text-sm font-semibold text-brand-ink ring-1 ring-brand/30"
          />
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-xs">
              <span className="font-semibold text-ink-2">{post.nickname}</span>
              <span className="font-data text-[11px] text-ink-3">
                {relativeTime(post.createdAt)}
              </span>
            </div>
            {post.title && (
              <h3 className="mt-2 text-[16px] font-semibold leading-snug tracking-[-0.01em] text-ink">
                {post.title}
              </h3>
            )}
            {showBody && (
              <p className={`${post.title ? "mt-1.5" : "mt-2"} whitespace-pre-wrap break-words text-[14px] leading-[1.75] text-ink`}>
                {post.body}
              </p>
            )}
          </div>
        </div>

        <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-line/70 pt-3">
          <div className="flex flex-wrap items-center gap-1">
            <button
              type="button"
              onClick={onToggle}
              disabled={postDeleting}
              aria-expanded={expanded}
              className={`inline-flex min-h-8 items-center gap-1.5 rounded-lg px-2.5 text-xs transition-colors duration-[180ms] ${
                expanded
                  ? "bg-brand-soft font-medium text-brand-ink"
                  : "text-ink-3 hover:bg-surface-2 hover:text-brand-ink"
              } disabled:cursor-wait disabled:opacity-45 ${FOCUS_RING}`}
            >
              <BubbleIcon className="size-3.5" />
              <span>{expanded ? "收起回复" : replyLabel}</span>
            </button>
            <button
              type="button"
              onClick={() => startReply(null)}
              disabled={authLoading || deletingKey !== null || postDeleting || replyPosting}
              className={`inline-flex min-h-8 items-center gap-1.5 rounded-lg px-2.5 text-xs text-ink-3 transition-colors duration-[180ms] hover:bg-surface-2 hover:text-brand-ink disabled:cursor-wait disabled:opacity-45 ${FOCUS_RING}`}
            >
              <ReplyIcon />
              <span>回复</span>
            </button>
          </div>
          <div className="flex flex-wrap items-center justify-end gap-x-3 gap-y-1 text-[11px]">
            <button
              type="button"
              onClick={onShare}
              disabled={sharing || postDeleting}
              className={`text-ink-3 transition-colors hover:text-brand-ink disabled:cursor-wait disabled:opacity-45 ${FOCUS_RING}`}
            >
              {sharing ? "分享中…" : "分享"}
            </button>
            {isPostOwner && deleteConfirmKey !== postDeleteKey && (
              <button
                type="button"
                onClick={() => onRequestDelete(postDeleteKey)}
                disabled={deletingKey !== null || postDeleting || replyPosting}
                className={`text-ink-3/80 transition-colors hover:text-danger disabled:cursor-wait disabled:opacity-45 ${FOCUS_RING}`}
              >
                删除
              </button>
            )}
            <span className="font-data text-[10px] uppercase tracking-[0.18em] text-ink-3/75">
              Thread · {String(post.id).padStart(3, "0")}
            </span>
          </div>
        </div>

        {isPostOwner && deleteConfirmKey === postDeleteKey && (
          <div className="mt-2 flex flex-wrap items-center justify-end gap-2 text-xs">
            <span className="text-danger">
              {post.replyCount > 0
                ? `确认删除帖子及其 ${post.replyCount} 条回复？`
                : "确认删除这篇帖子？"}
            </span>
            <button
              type="button"
              autoFocus
              onClick={onDeletePost}
              disabled={postDeleting}
              className={`font-medium text-danger transition-colors hover:text-ink disabled:cursor-wait disabled:opacity-50 ${FOCUS_RING}`}
            >
              {postDeleting ? "删除中…" : "确认删除"}
            </button>
            {!postDeleting && (
              <button
                type="button"
                onClick={onCancelDelete}
                className={`text-ink-3 transition-colors hover:text-ink ${FOCUS_RING}`}
              >
                取消
              </button>
            )}
          </div>
        )}
        {deleteErrors[postDeleteKey] && (
          <p role="alert" className="mt-2 text-right text-xs text-danger">
            {deleteErrors[postDeleteKey]}
          </p>
        )}
        {shareFeedback && (
          <div
            role={shareFeedback.error ? "alert" : "status"}
            className={`mt-2 text-right text-xs ${shareFeedback.error ? "text-danger" : "text-success"}`}
          >
            <p>{shareFeedback.message}</p>
            {shareFeedback.manualUrl && (
              <input
                readOnly
                value={shareFeedback.manualUrl}
                onFocus={(event) => event.currentTarget.select()}
                aria-label={`帖子 ${post.id} 的完整分享链接`}
                className="mt-1.5 w-full rounded-card border border-danger/30 bg-surface-2/55 px-2.5 py-1.5 font-data text-[11px] text-ink outline-none focus:border-brand/50 focus-visible:ring-2 focus-visible:ring-brand/40"
              />
            )}
          </div>
        )}

        {expanded && (
          <div className="mt-3 border-l border-brand/35 pl-3 sm:pl-4">
            <div className="mb-2.5 flex items-center justify-between gap-3 text-[11px] text-ink-3">
              <span>{post.replyCount > 0 ? `${post.replyCount} 条回复` : "回复区"}</span>
              <button
                type="button"
                onClick={onRefresh}
                disabled={refreshing || postDeleting || replyPosting}
                className={`transition-colors hover:text-brand-ink disabled:cursor-wait disabled:opacity-45 ${FOCUS_RING}`}
              >
                {refreshing ? "刷新中…" : "刷新"}
              </button>
            </div>
            {refreshError && (
              <p role="alert" className="mb-2.5 rounded-card border border-danger/25 bg-danger/8 px-3 py-2 text-xs text-danger">
                {refreshError}
              </p>
            )}
            {hasReplies ? (
              <ul className="space-y-2.5">
                {replies.map((reply) => {
                  const deleteKey = `reply:${reply.id}`;
                  return (
                    <BoardReply
                      key={reply.id}
                      reply={reply}
                      canInteract={!authLoading && deletingKey === null && !postDeleting && !replyPosting}
                      isOwner={user != null && String(reply.userId) === user.id}
                      deleteConfirming={deleteConfirmKey === deleteKey}
                      deleting={deletingKey === deleteKey}
                      deleteError={deleteErrors[deleteKey] ?? null}
                      onReply={() => startReply(reply)}
                      onRequestDelete={() => onRequestDelete(deleteKey)}
                      onCancelDelete={onCancelDelete}
                      onConfirmDelete={() => onDeleteReply(reply.id)}
                    />
                  );
                })}
              </ul>
            ) : (
              <p className="rounded-card border border-dashed border-line-2/70 bg-surface-2/35 px-3 py-3 text-xs text-ink-3">
                还没有回复，来开启这段讨论。
              </p>
            )}

            {authLoading ? (
              <div className="mt-3 h-16 animate-shimmer rounded-card bg-surface-2/70" aria-label="正在确认登录状态" />
            ) : user ? (
              <form
                className="mt-3"
                onSubmit={(event) => {
                  event.preventDefault();
                  onSubmitReply();
                }}
              >
                <textarea
                  ref={replyInputRef}
                  value={replyDraft.body}
                  onChange={(event) => onReplyBodyChange(event.target.value)}
                  disabled={replyPosting || postDeleting}
                  rows={2}
                  maxLength={1000}
                  placeholder={
                    replyDraft.targetNickname
                      ? `回复 @${replyDraft.targetNickname}…`
                      : `以「${user.nickname}」回复这条讨论…`
                  }
                  aria-label={
                    replyDraft.targetNickname
                      ? `回复 ${replyDraft.targetNickname}`
                      : `回复主题 ${post.title ?? post.body.slice(0, 24)}`
                  }
                  className="w-full resize-y rounded-card border border-line bg-surface px-3 py-2 text-sm text-ink outline-none transition-colors duration-[180ms] placeholder:text-ink-3 focus:border-brand/50 focus-visible:ring-2 focus-visible:ring-brand/50 disabled:cursor-wait disabled:opacity-60"
                />
                {replyDraft.targetId != null && replyDraft.targetNickname && (
                  <div className="mt-1.5 flex">
                    <span className="inline-flex items-center gap-1.5 rounded-chip border border-brand/25 bg-brand-soft/55 px-2.5 py-1 text-[11px] text-brand-ink">
                      回复 @{replyDraft.targetNickname}
                      <button
                        type="button"
                        onClick={onCancelReplyTarget}
                        disabled={replyPosting}
                        aria-label={`取消回复 ${replyDraft.targetNickname}，改为回复主题`}
                        className={`rounded-full px-0.5 text-ink-3 transition-colors hover:text-ink disabled:cursor-wait disabled:opacity-50 ${FOCUS_RING}`}
                      >
                        ×
                      </button>
                    </span>
                  </div>
                )}
                {replyError && <p role="alert" className="mt-1.5 text-xs text-danger">{replyError}</p>}
                <div className="mt-2 flex items-center justify-end gap-2">
                  <span className="mr-auto text-[11px] text-ink-3">{replyDraft.body.length}/1000</span>
                  <button
                    type="submit"
                    disabled={replyPosting || postDeleting || !replyDraft.body.trim()}
                    className={`rounded-lg bg-brand px-3.5 py-1.5 text-xs font-semibold text-canvas transition-all duration-[180ms] hover:bg-brand-ink hover:glow-brand disabled:cursor-not-allowed disabled:opacity-45 ${FOCUS_RING}`}
                  >
                    {replyPosting ? "回复中…" : "回复"}
                  </button>
                </div>
              </form>
            ) : (
              <p className="mt-3 text-xs text-ink-3">
                <button
                  type="button"
                  onClick={() => startReply(null)}
                  className={`font-medium text-brand-ink underline decoration-line-2 underline-offset-4 hover:decoration-brand ${FOCUS_RING}`}
                >
                  登录
                </button>{" "}
                后参与讨论
              </p>
            )}
          </div>
        )}
      </div>
    </motion.article>
  );
}

function BoardSkeleton() {
  return (
    <div className="space-y-3" aria-hidden="true">
      {[0, 1, 2].map((id) => (
        <div key={id} className="rounded-pop border border-line bg-surface/80 p-5">
          <div className="flex gap-3">
            <span className="size-10 animate-shimmer rounded-full bg-surface-2" />
            <div className="min-w-0 flex-1 space-y-2">
              <span className="block h-3 w-28 animate-shimmer rounded bg-surface-2" />
              <span className="block h-3 w-4/5 animate-shimmer rounded bg-surface-2" />
              <span className="block h-3 w-full animate-shimmer rounded bg-surface-2" />
            </div>
          </div>
        </div>
      ))}
    </div>
  );
}

export default function MessageBoard() {
  const { user, authLoading, requestLogin } = useUser();
  // Normalize identity comparisons so cached legacy payloads that encoded the
  // SQLite id as a string cannot break ownership controls.
  const normalizedUserId = user == null ? null : String(user.id);
  const [sort, setSort] = useState<BoardSort>("latest");
  const [posts, setPosts] = useState<api.ApiBoardPost[]>([]);
  const [total, setTotal] = useState(0);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  const loadEpoch = useRef(0);
  const cursorRef = useRef<string | null>(null);
  const loadingRef = useRef(false);
  const loadingMoreRef = useRef(false);
  const composeRef = useRef<HTMLElement>(null);
  const titleInputRef = useRef<HTMLInputElement>(null);
  const guestCtaRef = useRef<HTMLButtonElement>(null);
  const postsRef = useRef<api.ApiBoardPost[]>([]);
  const expandedIdsRef = useRef<Set<number>>(new Set());
  const mutationEpoch = useRef(0);
  const accountInitialized = useRef(false);
  const activeAccountId = useRef<string | null>(null);
  const postingRef = useRef(false);
  const replyDraftsRef = useRef<Record<number, ReplyDraft>>({});
  const replyPostingRef = useRef<Set<number>>(new Set());
  const deletingKeyRef = useRef<string | null>(null);
  const sharingRef = useRef<Set<number>>(new Set());
  const refreshVersions = useRef<Map<number, number>>(new Map());
  const refreshInFlight = useRef<Set<number>>(new Set());
  const deepLinkEpoch = useRef(0);
  const sortRef = useRef<BoardSort>(sort);
  const currentUserIdRef = useRef<string | null>(normalizedUserId);

  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [posting, setPosting] = useState(false);
  const [postError, setPostError] = useState<string | null>(null);
  const [expandedIds, setExpandedIds] = useState<Set<number>>(new Set());
  const [replyDrafts, setReplyDrafts] = useState<Record<number, ReplyDraft>>({});
  const [replyPostingIds, setReplyPostingIds] = useState<Set<number>>(new Set());
  const [replyErrors, setReplyErrors] = useState<Record<number, string>>({});
  const [refreshingIds, setRefreshingIds] = useState<Set<number>>(new Set());
  const [refreshErrors, setRefreshErrors] = useState<Record<number, string>>({});
  const [deleteConfirmKey, setDeleteConfirmKey] = useState<string | null>(null);
  const [deletingKey, setDeletingKey] = useState<string | null>(null);
  const [deleteErrors, setDeleteErrors] = useState<Record<string, string>>({});
  const [sharingIds, setSharingIds] = useState<Set<number>>(new Set());
  const [shareFeedback, setShareFeedback] = useState<Record<number, ShareFeedback>>({});
  const [deepLinkLoading, setDeepLinkLoading] = useState(false);
  const [deepLinkError, setDeepLinkError] = useState<string | null>(null);
  const [liveMessage, setLiveMessage] = useState("");

  postsRef.current = posts;
  expandedIdsRef.current = expandedIds;
  replyDraftsRef.current = replyDrafts;
  sortRef.current = sort;
  currentUserIdRef.current = normalizedUserId;
  const identityChanging =
    authLoading ||
    (accountInitialized.current && activeAccountId.current !== normalizedUserId);
  const mutationIsCurrent = (epoch: number, accountId: string) =>
    mutationEpoch.current === epoch && currentUserIdRef.current === accountId;

  const load = useCallback(
    async (reset: boolean) => {
      if (reset) {
        loadingRef.current = true;
        setLoading(true);
        setLoadError(null);
      } else {
        if (!cursorRef.current || loadingMoreRef.current || loadingRef.current) return;
        loadingMoreRef.current = true;
        setLoadingMore(true);
      }
      const epoch = reset ? ++loadEpoch.current : loadEpoch.current;
      const cursor = reset ? null : cursorRef.current;
      try {
        const data = await api.listBoardPosts({
          sort,
          cursor,
          limit: 12,
        });
        if (epoch !== loadEpoch.current) return;
        const incoming = (Array.isArray(data.posts) ? data.posts : []).map(normalizePost);
        setPosts((previous) => {
          if (reset) return incoming;
          const known = new Set(previous.map((post) => post.id));
          return [...previous, ...incoming.filter((post) => !known.has(post.id))];
        });
        setTotal(Number.isFinite(Number(data.total)) ? Number(data.total) : 0);
        cursorRef.current = data.nextCursor ?? null;
        setNextCursor(cursorRef.current);
      } catch (cause) {
        if (epoch !== loadEpoch.current) return;
        setLoadError(api.isApiError(cause) ? cause.message : "加载帖子失败，请稍后重试");
      } finally {
        if (epoch === loadEpoch.current) {
          loadingRef.current = false;
          loadingMoreRef.current = false;
          setLoading(false);
          setLoadingMore(false);
        }
      }
    },
    [sort],
  );

  useEffect(() => {
    cursorRef.current = null;
    loadingMoreRef.current = false;
    setPosts([]);
    setNextCursor(null);
    setDeleteConfirmKey(null);
    void load(true);
  }, [load, retry]);

  useEffect(() => {
    if (authLoading) return;
    const nextAccountId = normalizedUserId;
    if (!accountInitialized.current) {
      accountInitialized.current = true;
      activeAccountId.current = nextAccountId;
      return;
    }
    if (activeAccountId.current === nextAccountId) return;

    activeAccountId.current = nextAccountId;
    mutationEpoch.current += 1;
    loadEpoch.current += 1;
    deepLinkEpoch.current += 1;
    for (const postId of refreshInFlight.current) {
      refreshVersions.current.set(
        postId,
        (refreshVersions.current.get(postId) ?? 0) + 1,
      );
    }
    refreshInFlight.current.clear();
    loadingRef.current = false;
    loadingMoreRef.current = false;
    postingRef.current = false;
    replyPostingRef.current.clear();
    deletingKeyRef.current = null;
    sharingRef.current.clear();
    replyDraftsRef.current = {};
    setTitle("");
    setBody("");
    setPosting(false);
    setLoading(false);
    setLoadingMore(false);
    setDeepLinkLoading(false);
    setRefreshingIds(new Set());
    setPostError(null);
    setReplyDrafts({});
    setReplyPostingIds(new Set());
    setReplyErrors({});
    setDeleteConfirmKey(null);
    setDeletingKey(null);
    setDeleteErrors({});
    setSharingIds(new Set());
    setShareFeedback({});
    setLiveMessage("");
    // 旧账号的请求即使已经在服务端落地，也不能回写新账号界面；重拉公共列表
    // 用于校正恰好发生在切换过程中的删除或发帖。
    setRetry((value) => value + 1);
  }, [authLoading, normalizedUserId]);

  useEffect(() => {
    const activateCompose = () => {
      if (window.location.hash !== "#compose") return;
      if (identityChanging) return;
      const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      composeRef.current?.scrollIntoView({
        block: "nearest",
        behavior: reduceMotion ? "auto" : "smooth",
      });
      if (user) titleInputRef.current?.focus();
      else guestCtaRef.current?.focus();
    };

    activateCompose();
    window.addEventListener("hashchange", activateCompose);
    return () => window.removeEventListener("hashchange", activateCompose);
  }, [user, identityChanging]);

  const invalidatePostRefresh = useCallback((postId: number) => {
    refreshVersions.current.set(postId, (refreshVersions.current.get(postId) ?? 0) + 1);
    refreshInFlight.current.delete(postId);
    setRefreshingIds((current) => {
      if (!current.has(postId)) return current;
      const next = new Set(current);
      next.delete(postId);
      return next;
    });
  }, []);

  const invalidateBoardReads = useCallback(
    (postId?: number) => {
      // A GET that started before a successful mutation is no longer an
      // authoritative snapshot. Invalidate all three read paths before the
      // optimistic state write so a late response cannot resurrect content.
      loadEpoch.current += 1;
      loadingRef.current = false;
      loadingMoreRef.current = false;
      setLoading(false);
      setLoadingMore(false);
      deepLinkEpoch.current += 1;
      setDeepLinkLoading(false);
      if (postId !== undefined) invalidatePostRefresh(postId);
    },
    [invalidatePostRefresh],
  );

  const refreshPost = useCallback(async (postId: number) => {
    if (refreshInFlight.current.has(postId)) return;
    refreshInFlight.current.add(postId);
    const version = (refreshVersions.current.get(postId) ?? 0) + 1;
    refreshVersions.current.set(postId, version);
    setRefreshingIds((current) => new Set(current).add(postId));
    setRefreshErrors((current) => {
      if (!(postId in current)) return current;
      const next = { ...current };
      delete next[postId];
      return next;
    });
    try {
      const result = await api.getBoardPost(postId);
      if (refreshVersions.current.get(postId) !== version) return;
      const refreshed = normalizePost(result.post);
      setPosts((current) => {
        const exists = current.some((post) => post.id === postId);
        return exists
          ? current.map((post) => (post.id === postId ? refreshed : post))
          : [refreshed, ...current];
      });

      const draft = replyDraftsRef.current[postId];
      if (
        draft?.targetId != null &&
        !(refreshed.replies ?? []).some((reply) => reply.id === draft.targetId)
      ) {
        setReplyDrafts((current) => ({
          ...current,
          [postId]: {
            ...(current[postId] ?? EMPTY_REPLY_DRAFT),
            targetId: null,
            targetNickname: null,
          },
        }));
        setReplyErrors((current) => ({
          ...current,
          [postId]: "原回复已不存在，已切换为回复主题",
        }));
      }
    } catch (cause) {
      if (refreshVersions.current.get(postId) !== version) return;
      const message = api.isApiError(cause, 404)
        ? "该帖子已被删除"
        : api.isApiError(cause)
          ? cause.message
          : "刷新失败，请稍后重试";
      setRefreshErrors((current) => ({ ...current, [postId]: message }));
    } finally {
      if (refreshVersions.current.get(postId) === version) {
        refreshInFlight.current.delete(postId);
        setRefreshingIds((current) => {
          const next = new Set(current);
          next.delete(postId);
          return next;
        });
      }
    }
  }, []);

  const scrollToDeepLink = useCallback((postId: number, replyId: number | null) => {
    window.requestAnimationFrame(() => {
      window.requestAnimationFrame(() => {
        const requested = replyId == null ? null : document.getElementById(`reply-${replyId}`);
        const target = requested ?? document.getElementById(`post-${postId}`);
        if (!target) return;
        const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        target.scrollIntoView({ block: "center", behavior: reduceMotion ? "auto" : "smooth" });
        target.focus({ preventScroll: true });
      });
    });
  }, []);

  const activateDeepLink = useCallback(async () => {
    const navigationEpoch = ++deepLinkEpoch.current;
    if (window.location.hash === "#compose") {
      setDeepLinkLoading(false);
      setDeepLinkError(null);
      return;
    }
    const params = new URLSearchParams(window.location.search);
    const threadValue = params.get("thread");
    const postHash = /^#post-(\d+)$/.exec(window.location.hash);
    const replyHash = /^#reply-(\d+)$/.exec(window.location.hash);
    if (threadValue == null && postHash == null && replyHash == null) {
      setDeepLinkLoading(false);
      setDeepLinkError(null);
      return;
    }

    const rawPostId = threadValue ?? postHash?.[1] ?? "";
    const postId = /^\d+$/.test(rawPostId) ? Number(rawPostId) : 0;
    const replyId = replyHash ? Number(replyHash[1]) : null;
    if (
      !Number.isSafeInteger(postId) ||
      postId < 1 ||
      (replyId != null && (!Number.isSafeInteger(replyId) || replyId < 1))
    ) {
      setDeepLinkLoading(false);
      setDeepLinkError("帖子链接无效，请检查完整链接后重试");
      return;
    }

    const epoch = navigationEpoch;
    setDeepLinkLoading(true);
    setDeepLinkError(null);
    try {
      const result = await api.getBoardPost(postId);
      if (deepLinkEpoch.current !== epoch) return;
      const linkedPost = normalizePost(result.post);
      setPosts((current) => {
        const exists = current.some((post) => post.id === postId);
        return exists
          ? current.map((post) => (post.id === postId ? linkedPost : post))
          : [linkedPost, ...current];
      });
      setExpandedIds((current) => new Set(current).add(postId));
      if (replyId != null && !(linkedPost.replies ?? []).some((reply) => reply.id === replyId)) {
        setDeepLinkError("指定回复不存在或已被删除，已为你打开所属帖子");
      }
      scrollToDeepLink(postId, replyId);
    } catch (cause) {
      if (deepLinkEpoch.current !== epoch) return;
      setDeepLinkError(
        api.isApiError(cause, 404)
          ? "该帖子不存在或已被删除"
          : api.isApiError(cause)
            ? cause.message
            : "无法打开指定帖子，请稍后重试",
      );
    } finally {
      if (deepLinkEpoch.current === epoch) setDeepLinkLoading(false);
    }
  }, [scrollToDeepLink]);

  useEffect(() => {
    if (loading) return;
    const activate = () => void activateDeepLink();
    activate();
    window.addEventListener("hashchange", activate);
    window.addEventListener("popstate", activate);
    return () => {
      window.removeEventListener("hashchange", activate);
      window.removeEventListener("popstate", activate);
    };
  }, [activateDeepLink, loading]);

  const submitPost = async () => {
    const trimmedBody = body.trim();
    const trimmedTitle = title.trim();
    // 后端允许标题-only 的短消息；提交时把标题作为正文回退，避免给 API
    // 发送空 body，同时仍保留「标题」字段用于列表层级。
    const message = trimmedBody || trimmedTitle;
    if (!message || postingRef.current) return;
    if (!user) {
      requestLogin();
      return;
    }
    const accountId = String(user.id);
    const epoch = mutationEpoch.current;
    postingRef.current = true;
    setPosting(true);
    setPostError(null);
    try {
      const result = await api.createBoardPost(trimmedTitle || null, message);
      if (!mutationIsCurrent(epoch, accountId)) return;
      invalidateBoardReads();
      const created = normalizePost(result.post);
      setPosts((previous) => [created, ...previous.filter((post) => post.id !== created.id)]);
      setTotal((value) => value + 1);
      setTitle("");
      setBody("");
      setLiveMessage(`帖子“${created.title ?? created.body.slice(0, 24)}”已发布，编号 ${created.id}`);
      setExpandedIds((previous) => {
        const next = new Set(previous);
        next.add(created.id);
        return next;
      });
      // 热门榜按已有互动排序，零回复新帖可能不在首屏；发布后切回最新，
      // 确保成功反馈不会马上被热门榜的服务端校正覆盖掉。
      if (sortRef.current === "popular") setSort("latest");
      else setRetry((value) => value + 1);
    } catch (cause) {
      if (!mutationIsCurrent(epoch, accountId)) return;
      if (api.isApiError(cause, 401)) {
        requestLogin();
        setPostError("登录已失效，请重新登录后再试");
      } else {
        setPostError(api.isApiError(cause) ? cause.message : "发布失败，请稍后重试");
      }
    } finally {
      if (mutationIsCurrent(epoch, accountId)) {
        postingRef.current = false;
        setPosting(false);
      }
    }
  };

  const startReply = (postId: number, reply: api.ApiBoardReply | null) => {
    const wasExpanded = expandedIdsRef.current.has(postId);
    setExpandedIds((current) => new Set(current).add(postId));
    if (!wasExpanded) void refreshPost(postId);
    if (identityChanging) return;
    if (!user) {
      requestLogin();
      return;
    }
    setReplyErrors((current) => {
      if (!(postId in current)) return current;
      const next = { ...current };
      delete next[postId];
      return next;
    });
    setReplyDrafts((current) => ({
      ...current,
      [postId]: {
        ...(current[postId] ?? EMPTY_REPLY_DRAFT),
        targetId: reply?.id ?? null,
        targetNickname: reply?.nickname ?? null,
      },
    }));
  };

  const submitReply = async (postId: number) => {
    const draft = replyDraftsRef.current[postId] ?? EMPTY_REPLY_DRAFT;
    const text = draft.body.trim();
    if (!text || replyPostingRef.current.has(postId)) return;
    if (!user) {
      requestLogin();
      return;
    }
    const accountId = String(user.id);
    const epoch = mutationEpoch.current;
    replyPostingRef.current.add(postId);
    setReplyPostingIds((current) => new Set(current).add(postId));
    setReplyErrors((current) => {
      if (!(postId in current)) return current;
      const next = { ...current };
      delete next[postId];
      return next;
    });
    try {
      const result = await api.createBoardReply(postId, text, draft.targetId);
      if (!mutationIsCurrent(epoch, accountId)) return;
      invalidateBoardReads(postId);
      const reply = normalizeReply(result.reply);
      setPosts((previous) =>
        previous.map((post) => {
          if (post.id !== postId) return post;
          const replies = post.replies ?? [];
          return {
            ...post,
            replies: [...replies.filter((item) => item.id !== reply.id), reply],
            replyCount: Math.max(post.replyCount + (replies.some((item) => item.id === reply.id) ? 0 : 1), replies.length + 1),
          };
        }),
      );
      setReplyDrafts((current) => {
        const next = { ...current };
        delete next[postId];
        return next;
      });
      setLiveMessage(`已回复${reply.replyToNickname ? ` @${reply.replyToNickname}` : "该帖子"}`);
      setExpandedIds((previous) => new Set(previous).add(postId));
      // Re-read after the committed mutation. This also restores the thread
      // if a concurrent sort change had already cleared the previous list.
      void refreshPost(postId);
      setRetry((value) => value + 1);
    } catch (cause) {
      if (!mutationIsCurrent(epoch, accountId)) return;
      if (api.isApiError(cause, 401)) {
        requestLogin();
        setReplyErrors((current) => ({ ...current, [postId]: "登录已失效，请重新登录后再试" }));
      } else if (api.isApiError(cause, 400) && draft.targetId != null) {
        setReplyDrafts((current) => ({
          ...current,
          [postId]: {
            ...(current[postId] ?? draft),
            targetId: null,
            targetNickname: null,
          },
        }));
        setReplyErrors((current) => ({
          ...current,
          [postId]: "目标回复不存在或不属于该帖子，请重新选择",
        }));
        void refreshPost(postId);
      } else {
        setReplyErrors((current) => ({
          ...current,
          [postId]: api.isApiError(cause) ? cause.message : "回复失败，请稍后重试",
        }));
      }
    } finally {
      if (mutationIsCurrent(epoch, accountId)) {
        replyPostingRef.current.delete(postId);
        setReplyPostingIds((current) => {
          const next = new Set(current);
          next.delete(postId);
          return next;
        });
      }
    }
  };

  const toggleExpanded = (postId: number, expanded: boolean) => {
    if (expanded) {
      setExpandedIds((current) => {
        const next = new Set(current);
        next.delete(postId);
        return next;
      });
      return;
    }
    setExpandedIds((current) => new Set(current).add(postId));
    void refreshPost(postId);
  };

  const updateReplyBody = (postId: number, value: string) => {
    setReplyDrafts((current) => ({
      ...current,
      [postId]: { ...(current[postId] ?? EMPTY_REPLY_DRAFT), body: value },
    }));
  };

  const cancelReplyTarget = (postId: number) => {
    setReplyDrafts((current) => ({
      ...current,
      [postId]: {
        ...(current[postId] ?? EMPTY_REPLY_DRAFT),
        targetId: null,
        targetNickname: null,
      },
    }));
    setReplyErrors((current) => {
      if (!(postId in current)) return current;
      const next = { ...current };
      delete next[postId];
      return next;
    });
  };

  const requestDelete = (key: string) => {
    if (deletingKeyRef.current) return;
    setDeleteConfirmKey(key);
    setDeleteErrors((current) => {
      if (!(key in current)) return current;
      const next = { ...current };
      delete next[key];
      return next;
    });
  };

  const deletePost = async (postId: number) => {
    const key = `post:${postId}`;
    const post = postsRef.current.find((item) => item.id === postId);
    if (!user || !post || String(post.userId) !== String(user.id) || deletingKeyRef.current) return;
    const accountId = String(user.id);
    const epoch = mutationEpoch.current;
    deletingKeyRef.current = key;
    setDeletingKey(key);
    setDeleteErrors((current) => {
      const next = { ...current };
      delete next[key];
      return next;
    });
    try {
      await api.deleteBoardPost(postId);
      if (!mutationIsCurrent(epoch, accountId)) return;
      invalidateBoardReads(postId);
      setPosts((current) => current.filter((item) => item.id !== postId));
      setTotal((current) => Math.max(0, current - 1));
      setExpandedIds((current) => {
        const next = new Set(current);
        next.delete(postId);
        return next;
      });
      setReplyDrafts((current) => {
        const next = { ...current };
        delete next[postId];
        return next;
      });
      setReplyErrors((current) => {
        const next = { ...current };
        delete next[postId];
        return next;
      });
      setRefreshErrors((current) => {
        const next = { ...current };
        delete next[postId];
        return next;
      });
      setShareFeedback((current) => {
        const next = { ...current };
        delete next[postId];
        return next;
      });
      setDeleteErrors((current) => {
        const next = { ...current };
        delete next[key];
        return next;
      });
      setDeleteConfirmKey(null);
      setLiveMessage("帖子已删除");
      setRetry((value) => value + 1);
    } catch (cause) {
      if (!mutationIsCurrent(epoch, accountId)) return;
      if (api.isApiError(cause, 401)) requestLogin();
      setDeleteErrors((current) => ({
        ...current,
        [key]: api.isApiError(cause, 401)
          ? "登录已失效，请重新登录后再试"
          : api.isApiError(cause, 404)
            ? "该帖子已不存在，刷新列表后可同步最新状态"
            : api.isApiError(cause)
              ? cause.message
              : "删除失败，请稍后重试",
      }));
    } finally {
      if (mutationIsCurrent(epoch, accountId)) {
        deletingKeyRef.current = null;
        setDeletingKey(null);
      }
    }
  };

  const deleteReply = async (postId: number, replyId: number) => {
    const key = `reply:${replyId}`;
    const post = postsRef.current.find((item) => item.id === postId);
    const reply = post?.replies?.find((item) => item.id === replyId);
    if (!user || !reply || String(reply.userId) !== String(user.id) || deletingKeyRef.current) return;
    const accountId = String(user.id);
    const epoch = mutationEpoch.current;
    deletingKeyRef.current = key;
    setDeletingKey(key);
    setDeleteErrors((current) => {
      const next = { ...current };
      delete next[key];
      return next;
    });
    try {
      await api.deleteBoardReply(replyId);
      if (!mutationIsCurrent(epoch, accountId)) return;
      invalidateBoardReads(postId);
      setPosts((current) =>
        current.map((item) => {
          if (item.id !== postId) return item;
          const replies = item.replies ?? [];
          const existed = replies.some((candidate) => candidate.id === replyId);
          return {
            ...item,
            replies: replies.filter((candidate) => candidate.id !== replyId),
            replyCount: Math.max(0, item.replyCount - (existed ? 1 : 0)),
          };
        }),
      );
      const draft = replyDraftsRef.current[postId];
      if (draft?.targetId === replyId) {
        const nextDraft = { ...draft, targetId: null, targetNickname: null };
        replyDraftsRef.current = { ...replyDraftsRef.current, [postId]: nextDraft };
        setReplyDrafts((current) => ({ ...current, [postId]: nextDraft }));
      }
      setDeleteConfirmKey(null);
      setLiveMessage("回复已删除");
      void refreshPost(postId);
      setRetry((value) => value + 1);
    } catch (cause) {
      if (!mutationIsCurrent(epoch, accountId)) return;
      if (api.isApiError(cause, 401)) requestLogin();
      setDeleteErrors((current) => ({
        ...current,
        [key]: api.isApiError(cause, 401)
          ? "登录已失效，请重新登录后再试"
          : api.isApiError(cause, 404)
            ? "该回复已不存在，请刷新帖子"
            : api.isApiError(cause)
              ? cause.message
              : "删除失败，请稍后重试",
      }));
    } finally {
      if (mutationIsCurrent(epoch, accountId)) {
        deletingKeyRef.current = null;
        setDeletingKey(null);
      }
    }
  };

  const sharePost = async (post: api.ApiBoardPost) => {
    if (sharingRef.current.has(post.id)) return;
    const epoch = mutationEpoch.current;
    const accountId = currentUserIdRef.current;
    const shareIsCurrent = () =>
      mutationEpoch.current === epoch && currentUserIdRef.current === accountId;
    const url = new URL("/board/", window.location.origin);
    url.searchParams.set("thread", String(post.id));
    url.hash = `post-${post.id}`;
    const value = url.toString();
    sharingRef.current.add(post.id);
    setSharingIds((current) => new Set(current).add(post.id));
    setShareFeedback((current) => {
      const next = { ...current };
      delete next[post.id];
      return next;
    });
    let shared = false;
    try {
      if (typeof navigator.share === "function") {
        try {
          await navigator.share({
            title: post.title ?? "autoNews 帖子",
            text: post.title ?? post.body.slice(0, 80),
            url: value,
          });
          if (!shareIsCurrent()) return;
          shared = true;
          setShareFeedback((current) => ({
            ...current,
            [post.id]: { message: "已完成系统分享" },
          }));
        } catch (cause) {
          if (isAbortError(cause)) {
            // 取消是一个已完成的用户选择，不能再偷偷改写剪贴板。
            shared = true;
            if (shareIsCurrent()) {
              setShareFeedback((current) => ({
                ...current,
                [post.id]: { message: "已取消分享" },
              }));
            }
          }
          // 其他失败通常来自不支持该 URL，继续尝试剪贴板降级。
        }
      }
      if (shareIsCurrent() && !shared && navigator.clipboard?.writeText) {
        try {
          await navigator.clipboard.writeText(value);
          if (!shareIsCurrent()) return;
          shared = true;
          setShareFeedback((current) => ({
            ...current,
            [post.id]: { message: "链接已复制" },
          }));
        } catch {
          // HTTP 内网与权限策略经常禁用 Clipboard API，继续用旧复制路径。
        }
      }
      if (shareIsCurrent() && !shared && copyWithLegacyTextarea(value)) {
        shared = true;
        setShareFeedback((current) => ({
          ...current,
          [post.id]: { message: "链接已复制" },
        }));
      }
      if (shareIsCurrent() && !shared) {
        setShareFeedback((current) => ({
          ...current,
          [post.id]: {
            message: "自动复制失败，请手动复制下面的完整链接",
            manualUrl: value,
            error: true,
          },
        }));
      }
    } finally {
      sharingRef.current.delete(post.id);
      if (shareIsCurrent()) {
        setSharingIds((current) => {
          const next = new Set(current);
          next.delete(post.id);
          return next;
        });
      }
    }
  };

  return (
    <div className="mx-auto w-full max-w-6xl">
      <p className="sr-only" role="status" aria-live="polite" aria-atomic="true">
        {liveMessage}
      </p>
      <motion.header
        initial={{ opacity: 0, y: 10 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.42, ease: [0.16, 1, 0.3, 1] }}
        className="card-holo relative isolate overflow-hidden rounded-pop shadow-pop"
      >
        <span aria-hidden="true" className="bg-grid-fade pointer-events-none absolute inset-0 -z-10 opacity-50" />
        <span aria-hidden="true" className="pointer-events-none absolute -right-12 -top-20 -z-10 size-64 rounded-full bg-brand/10 blur-3xl" />
        <div className="flex flex-col gap-5 px-5 py-7 sm:flex-row sm:items-end sm:justify-between sm:px-8 sm:py-9">
          <div>
            <div className="flex items-center gap-2 text-brand-ink">
              <span className="flex size-9 items-center justify-center rounded-[11px] border border-brand/30 bg-brand-soft/70">
                <BubbleIcon className="size-5" />
              </span>
              <span className="font-data text-[10px] font-medium uppercase tracking-[0.3em]">
                Post
              </span>
            </div>
            <h1 className="mt-4 font-display text-[clamp(2rem,5vw,3.25rem)] font-bold leading-[1.08] tracking-[-0.035em] text-ink">
              我要发帖
            </h1>
            <p className="mt-3 max-w-xl text-[14px] leading-relaxed text-ink-2 sm:text-[15px]">
              写下你的发现、追问一条信号，或把正在验证的想法发出来。
            </p>
          </div>
          <div className="flex shrink-0 items-center gap-5 sm:pb-1">
            <div>
              <p className="font-data text-[10px] uppercase tracking-[0.22em] text-ink-3">Threads</p>
              <p className="mt-1 font-data text-2xl font-semibold tabular-nums text-ink">{total}</p>
            </div>
            <div className="h-9 w-px bg-line-2/70" aria-hidden="true" />
            <div>
              <p className="font-data text-[10px] uppercase tracking-[0.22em] text-ink-3">Open to all</p>
              <p className="mt-1 text-sm font-medium text-success">开放讨论</p>
            </div>
          </div>
        </div>
      </motion.header>

      <div className="mt-5 grid gap-5 lg:grid-cols-[minmax(0,1fr)_260px] lg:items-start">
        <div className="min-w-0">
          <section
            id="compose"
            ref={composeRef}
            className="rounded-pop border border-line bg-surface/90 p-4 shadow-card backdrop-blur-sm sm:p-5"
          >
            <div className="flex items-start gap-3">
              {identityChanging ? (
                <span className="size-9 shrink-0 animate-shimmer rounded-full bg-surface-2 sm:size-10" aria-hidden="true" />
              ) : (
                <UserAvatar
                  userId={user?.id}
                  nickname={user?.nickname ?? "访客"}
                  version={user?.avatarVersion}
                  className="size-9 sm:size-10"
                  badgeClassName="bg-surface-2 text-sm font-semibold text-ink-3 ring-1 ring-line-2"
                />
              )}
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <div>
                    <p className="font-data text-[10px] uppercase tracking-[0.25em] text-brand/75">
                      Write a post
                    </p>
                    <h2 className="mt-1 text-[15px] font-semibold text-ink">写一篇帖子</h2>
                  </div>
                  {!user && !identityChanging && (
                    <button
                      type="button"
                      onClick={requestLogin}
                      className={`rounded-chip border border-brand/35 bg-brand-soft/65 px-3 py-1.5 text-xs font-medium text-brand-ink transition-all duration-[180ms] hover:border-brand/60 hover:glow-brand ${FOCUS_RING}`}
                    >
                      登录后发帖
                    </button>
                  )}
                </div>
                {identityChanging ? (
                  <div
                    className="mt-3 h-24 animate-shimmer rounded-card bg-surface-2/70"
                    aria-label="正在确认登录状态"
                  />
                ) : user ? (
                  <form
                    className="mt-3"
                    onSubmit={(event) => {
                      event.preventDefault();
                      void submitPost();
                    }}
                  >
                    <input
                      ref={titleInputRef}
                      value={title}
                      onChange={(event) => setTitle(event.target.value)}
                      maxLength={120}
                      disabled={posting}
                      placeholder="标题（可选）"
                      aria-label="讨论标题"
                      className="w-full rounded-card border border-line bg-surface-2/45 px-3 py-2 text-sm font-medium text-ink outline-none transition-colors duration-[180ms] placeholder:font-normal placeholder:text-ink-3 focus:border-brand/50 focus-visible:ring-2 focus-visible:ring-brand/50 disabled:cursor-wait disabled:opacity-60"
                    />
                    <textarea
                      value={body}
                      onChange={(event) => setBody(event.target.value)}
                      rows={3}
                      maxLength={2000}
                      disabled={posting}
                      placeholder={`以「${user.nickname}」的身份说点什么…`}
                      aria-label="讨论正文"
                      className="mt-2 w-full resize-y rounded-card border border-line bg-surface px-3 py-2.5 text-sm leading-relaxed text-ink outline-none transition-colors duration-[180ms] placeholder:text-ink-3 focus:border-brand/50 focus-visible:ring-2 focus-visible:ring-brand/50 disabled:cursor-wait disabled:opacity-60"
                    />
                    {postError && <p role="alert" className="mt-1.5 text-xs text-danger">{postError}</p>}
                    <div className="mt-2 flex items-center justify-between gap-3">
                      <span className="text-[11px] text-ink-3">保持友善，分享可验证的线索</span>
                      <div className="flex items-center gap-3">
                        <span className="font-data text-[10px] tabular-nums text-ink-3">{body.length}/2000</span>
                        <button
                          type="submit"
                          disabled={posting || (!body.trim() && !title.trim())}
                          className={`rounded-lg bg-brand px-4 py-2 text-xs font-semibold text-canvas transition-all duration-[180ms] hover:bg-brand-ink hover:glow-brand disabled:cursor-not-allowed disabled:opacity-45 ${FOCUS_RING}`}
                        >
                          {posting ? "发布中…" : "发帖"}
                        </button>
                      </div>
                    </div>
                  </form>
                ) : (
                  <button
                    ref={guestCtaRef}
                    type="button"
                    onClick={requestLogin}
                    className={`mt-3 flex min-h-16 w-full items-center justify-between rounded-card border border-dashed border-line-2/80 bg-surface-2/35 px-3.5 text-left text-sm text-ink-3 transition-colors duration-[180ms] hover:border-brand/50 hover:bg-brand-soft/30 hover:text-brand-ink ${FOCUS_RING}`}
                  >
                    <span>登录后就可以发帖，和大家交流。</span>
                    <span aria-hidden="true" className="text-lg text-brand-ink">→</span>
                  </button>
                )}
              </div>
            </div>
          </section>

          <div className="mt-5 flex flex-wrap items-center justify-between gap-3">
            <div>
              <p className="font-data text-[10px] uppercase tracking-[0.26em] text-brand/75">The Feed</p>
              <h2 className="mt-1 text-lg font-semibold tracking-[-0.01em] text-ink">大家的帖子</h2>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => void load(true)}
                disabled={loading || loadingMore}
                className={`min-h-8 rounded-chip border border-line bg-surface px-3 text-xs text-ink-3 transition-all duration-[180ms] hover:border-brand/50 hover:text-brand-ink disabled:cursor-wait disabled:opacity-50 ${FOCUS_RING}`}
              >
                {loading ? "刷新中…" : "刷新"}
              </button>
              <div className="inline-flex rounded-chip border border-line bg-surface-2/70 p-1" role="group" aria-label="帖子排序">
                <button
                  type="button"
                  onClick={() => setSort("latest")}
                  aria-pressed={sort === "latest"}
                  className={`inline-flex min-h-8 items-center gap-1.5 rounded-chip px-3 text-xs transition-all duration-[180ms] ${
                    sort === "latest" ? "bg-surface font-semibold text-brand-ink shadow-card" : "text-ink-3 hover:text-ink"
                  } ${FOCUS_RING}`}
                >
                  <SortIcon /> 最新
                </button>
                <button
                  type="button"
                  onClick={() => setSort("popular")}
                  aria-pressed={sort === "popular"}
                  className={`inline-flex min-h-8 items-center gap-1.5 rounded-chip px-3 text-xs transition-all duration-[180ms] ${
                    sort === "popular" ? "bg-surface font-semibold text-brand-ink shadow-card" : "text-ink-3 hover:text-ink"
                  } ${FOCUS_RING}`}
                >
                  <span aria-hidden="true">✦</span> 热门
                </button>
              </div>
            </div>
          </div>

          <div className="mt-3">
            {(deepLinkLoading || deepLinkError) && (
              <div
                role={deepLinkError ? "alert" : "status"}
                className={`mb-3 rounded-card border px-3 py-2 text-xs ${
                  deepLinkError
                    ? "border-danger/25 bg-danger/8 text-danger"
                    : "border-brand/25 bg-brand-soft/40 text-brand-ink"
                }`}
              >
                {deepLinkLoading ? "正在打开指定帖子…" : deepLinkError}
              </div>
            )}
            {loadError && posts.length === 0 ? (
              <div role="alert" className="rounded-pop border border-danger/25 bg-danger/8 px-4 py-4 text-sm text-danger">
                <p>{loadError}</p>
                <button
                  type="button"
                  onClick={() => setRetry((value) => value + 1)}
                  className={`mt-3 rounded-lg border border-danger/35 px-3 py-1.5 text-xs transition-colors hover:bg-danger/10 ${FOCUS_RING}`}
                >
                  重试
                </button>
              </div>
            ) : loading && posts.length === 0 ? (
              <BoardSkeleton />
            ) : posts.length === 0 ? (
              <div className="rounded-pop border border-dashed border-line-2/80 bg-surface/65 px-6 py-14 text-center">
                <BubbleIcon className="mx-auto size-9 text-ink-3/60" />
                <p className="mt-4 text-sm font-medium text-ink">还没有帖子</p>
                <p className="mt-1.5 text-xs text-ink-3">成为第一个发帖的人吧。</p>
              </div>
            ) : (
              <motion.div
                variants={listVariants}
                initial="hidden"
                animate="show"
                className="space-y-3"
              >
                {posts.map((post) => (
                  <BoardPostCard
                    key={post.id}
                    post={post}
                    expanded={expandedIds.has(post.id)}
                    onToggle={() => toggleExpanded(post.id, expandedIds.has(post.id))}
                    onRefresh={() => void refreshPost(post.id)}
                    refreshing={refreshingIds.has(post.id)}
                    refreshError={refreshErrors[post.id] ?? null}
                    replyDraft={replyDrafts[post.id] ?? EMPTY_REPLY_DRAFT}
                    onReply={(reply) => startReply(post.id, reply)}
                    onReplyBodyChange={(value) => updateReplyBody(post.id, value)}
                    onCancelReplyTarget={() => cancelReplyTarget(post.id)}
                    onSubmitReply={() => void submitReply(post.id)}
                    replyPosting={replyPostingIds.has(post.id)}
                    replyError={replyErrors[post.id] ?? null}
                    user={!identityChanging && user ? { id: String(user.id), nickname: user.nickname } : null}
                    authLoading={identityChanging}
                    deleteConfirmKey={deleteConfirmKey}
                    deletingKey={deletingKey}
                    deleteErrors={deleteErrors}
                    onRequestDelete={requestDelete}
                    onCancelDelete={() => setDeleteConfirmKey(null)}
                    onDeletePost={() => void deletePost(post.id)}
                    onDeleteReply={(replyId) => void deleteReply(post.id, replyId)}
                    onShare={() => void sharePost(post)}
                    sharing={sharingIds.has(post.id)}
                    shareFeedback={shareFeedback[post.id] ?? null}
                  />
                ))}
              </motion.div>
            )}
          </div>

          {loadError && posts.length > 0 && (
            <p role="alert" className="mt-3 rounded-card border border-danger/25 bg-danger/8 px-3 py-2 text-xs text-danger">
              {loadError} · <button type="button" onClick={() => void load(true)} className={`underline underline-offset-2 ${FOCUS_RING}`}>重试</button>
            </p>
          )}
          {nextCursor && posts.length > 0 && (
            <div className="mt-5 flex justify-center">
              <button
                type="button"
                onClick={() => void load(false)}
                disabled={loadingMore}
                className={`min-h-9 rounded-chip border border-line-2/80 bg-surface px-5 text-xs font-medium text-ink-2 transition-all duration-[180ms] hover:border-brand/60 hover:text-brand-ink hover:glow-brand disabled:cursor-wait disabled:opacity-60 ${FOCUS_RING}`}
              >
                {loadingMore ? "加载更多帖子…" : "加载更多"}
              </button>
            </div>
          )}
        </div>

        <aside className="space-y-3 lg:sticky lg:top-24">
          <section className="rounded-pop border border-line bg-surface/80 p-4 shadow-card backdrop-blur-sm">
            <p className="font-data text-[10px] uppercase tracking-[0.24em] text-accent/75">How it works</p>
            <h2 className="mt-1.5 text-sm font-semibold text-ink">把好帖子留在这里</h2>
            <ol className="mt-3 space-y-3 text-xs leading-relaxed text-ink-2">
              <li className="flex gap-2.5"><span className="font-data text-brand-ink">01</span><span>从一条新闻、一个研究发现或一个正在验证的想法开始。</span></li>
              <li className="flex gap-2.5"><span className="font-data text-brand-ink">02</span><span>用回复补充证据、提出不同观点，保持讨论清晰。</span></li>
              <li className="flex gap-2.5"><span className="font-data text-brand-ink">03</span><span>尊重彼此，不发布个人隐私和未经证实的敏感信息。</span></li>
            </ol>
          </section>
          <section className="rounded-pop border border-brand/20 bg-brand-soft/35 p-4">
            <div className="flex items-start gap-2.5">
              <BubbleIcon className="mt-0.5 size-4 shrink-0 text-brand-ink" />
              <p className="text-xs leading-relaxed text-ink-2">
                帖子对所有人开放阅读。登录后，你可以发帖并回复其他成员。
              </p>
            </div>
          </section>
        </aside>
      </div>
    </div>
  );
}
