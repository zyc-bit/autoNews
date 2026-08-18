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

function BoardReply({ reply }: { reply: api.ApiBoardReply }) {
  return (
    <li className="flex gap-2.5 rounded-card bg-surface-2/55 px-3 py-2.5">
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
      </div>
    </li>
  );
}

function BoardPostCard({
  post,
  expanded,
  onToggle,
  replyTarget,
  onReply,
  replyBody,
  onReplyBodyChange,
  onCancelReply,
  onSubmitReply,
  replyPosting,
  replyError,
  user,
}: {
  post: api.ApiBoardPost;
  expanded: boolean;
  onToggle: () => void;
  replyTarget: number | null;
  onReply: () => void;
  replyBody: string;
  onReplyBodyChange: (value: string) => void;
  onCancelReply: () => void;
  onSubmitReply: () => void;
  replyPosting: boolean;
  replyError: string | null;
  user: { nickname: string } | null;
}) {
  const replies = post.replies ?? [];
  const hasReplies = replies.length > 0;
  const replyLabel = post.replyCount === 0 ? "回复" : `${post.replyCount} 条回复`;
  const showBody = !post.title || post.body !== post.title;

  return (
    <motion.article
      variants={postVariants}
      className="group rounded-pop border border-line bg-surface/90 shadow-card backdrop-blur-sm transition-all duration-[180ms] hover:-translate-y-px hover:border-line-2 hover:shadow-pop"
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

        <div className="mt-4 flex items-center justify-between gap-3 border-t border-line/70 pt-3">
          <button
            type="button"
            onClick={onToggle}
            aria-expanded={expanded}
            className={`inline-flex min-h-8 items-center gap-1.5 rounded-lg px-2.5 text-xs transition-colors duration-[180ms] ${
              expanded
                ? "bg-brand-soft font-medium text-brand-ink"
                : "text-ink-3 hover:bg-surface-2 hover:text-brand-ink"
            } ${FOCUS_RING}`}
          >
            <ReplyIcon />
            <span>{expanded ? "收起回复" : replyLabel}</span>
          </button>
          <span className="font-data text-[10px] uppercase tracking-[0.18em] text-ink-3/75">
            Thread · {String(post.id).padStart(3, "0")}
          </span>
        </div>

        {expanded && (
          <div className="mt-3 border-l border-brand/35 pl-3 sm:pl-4">
            {hasReplies ? (
              <ul className="space-y-2.5">
                {replies.map((reply) => (
                  <BoardReply key={reply.id} reply={reply} />
                ))}
              </ul>
            ) : (
              <p className="rounded-card border border-dashed border-line-2/70 bg-surface-2/35 px-3 py-3 text-xs text-ink-3">
                还没有回复，来开启这段讨论。
              </p>
            )}

            {user ? (
              <form
                className="mt-3"
                onSubmit={(event) => {
                  event.preventDefault();
                  onSubmitReply();
                }}
              >
                <textarea
                  value={replyTarget === post.id ? replyBody : ""}
                  onChange={(event) => onReplyBodyChange(event.target.value)}
                  onFocus={() => {
                    // 点击已经激活的输入框时不要再次 toggle，否则会把受控值清空。
                    if (replyTarget !== post.id) onReply();
                  }}
                  rows={2}
                  maxLength={1000}
                  placeholder={`以「${user.nickname}」回复这条讨论…`}
                  aria-label={`回复主题 ${post.title ?? post.body.slice(0, 24)}`}
                  className="w-full resize-y rounded-card border border-line bg-surface px-3 py-2 text-sm text-ink outline-none transition-colors duration-[180ms] placeholder:text-ink-3 focus:border-brand/50 focus-visible:ring-2 focus-visible:ring-brand/50"
                />
                {replyError && <p role="alert" className="mt-1.5 text-xs text-danger">{replyError}</p>}
                <div className="mt-2 flex items-center justify-end gap-2">
                  {replyTarget === post.id && (
                    <span className="mr-auto text-[11px] text-ink-3">{replyBody.length}/1000</span>
                  )}
                  {replyTarget === post.id && (
                    <button
                      type="button"
                      onClick={onCancelReply}
                      className={`rounded-lg px-3 py-1.5 text-xs text-ink-3 transition-colors duration-[180ms] hover:bg-surface-2 hover:text-ink ${FOCUS_RING}`}
                    >
                      取消
                    </button>
                  )}
                  <button
                    type="submit"
                    disabled={replyPosting || replyTarget !== post.id || !replyBody.trim()}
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
                  onClick={onReply}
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

  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [posting, setPosting] = useState(false);
  const [postError, setPostError] = useState<string | null>(null);
  const [expandedIds, setExpandedIds] = useState<Set<number>>(new Set());
  const [replyTarget, setReplyTarget] = useState<number | null>(null);
  const [replyBody, setReplyBody] = useState("");
  const [replyPosting, setReplyPosting] = useState(false);
  const [replyError, setReplyError] = useState<string | null>(null);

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
        setPosts((previous) => (reset ? incoming : [...previous, ...incoming]));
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
    setExpandedIds(new Set());
    setReplyTarget(null);
    void load(true);
  }, [load, retry]);

  useEffect(() => {
    const activateCompose = () => {
      if (window.location.hash !== "#compose") return;
      if (authLoading) return;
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
  }, [user, authLoading]);

  const submitPost = async () => {
    const trimmedBody = body.trim();
    const trimmedTitle = title.trim();
    // 后端允许标题-only 的短消息；提交时把标题作为正文回退，避免给 API
    // 发送空 body，同时仍保留「标题」字段用于列表层级。
    const message = trimmedBody || trimmedTitle;
    if (!message || posting) return;
    if (!user) {
      requestLogin();
      return;
    }
    setPosting(true);
    setPostError(null);
    try {
      const result = await api.createBoardPost(trimmedTitle || null, message);
      const created = normalizePost(result.post);
      setPosts((previous) => [created, ...previous.filter((post) => post.id !== created.id)]);
      setTotal((value) => value + 1);
      setTitle("");
      setBody("");
      setExpandedIds((previous) => {
        const next = new Set(previous);
        next.add(created.id);
        return next;
      });
      // 先展示新主题，再静默从服务端校正排序/游标与总数（热门排序尤其需要这一步）。
      void load(true);
    } catch (cause) {
      if (api.isApiError(cause, 401)) {
        requestLogin();
        setPostError("登录已失效，请重新登录后再试");
      } else {
        setPostError(api.isApiError(cause) ? cause.message : "发布失败，请稍后重试");
      }
    } finally {
      setPosting(false);
    }
  };

  const startReply = (postId: number) => {
    if (!user) {
      requestLogin();
      return;
    }
    setReplyError(null);
    if (replyTarget === postId) {
      setReplyTarget(null);
      setReplyBody("");
      return;
    }
    setReplyBody("");
    setReplyTarget(postId);
  };

  const submitReply = async (postId: number) => {
    const text = replyBody.trim();
    if (!text || replyPosting || replyTarget !== postId) return;
    if (!user) {
      requestLogin();
      return;
    }
    setReplyPosting(true);
    setReplyError(null);
    try {
      const result = await api.createBoardReply(postId, text);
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
      setReplyBody("");
      setReplyTarget(null);
      setExpandedIds((previous) => new Set(previous).add(postId));
    } catch (cause) {
      if (api.isApiError(cause, 401)) {
        requestLogin();
        setReplyError("登录已失效，请重新登录后再试");
      } else {
        setReplyError(api.isApiError(cause) ? cause.message : "回复失败，请稍后重试");
      }
    } finally {
      setReplyPosting(false);
    }
  };

  const toggleExpanded = (postId: number) => {
    setExpandedIds((previous) => {
      const next = new Set(previous);
      if (next.has(postId)) next.delete(postId);
      else next.add(postId);
      return next;
    });
  };

  return (
    <div className="mx-auto w-full max-w-6xl">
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
              <UserAvatar
                userId={user?.id}
                nickname={user?.nickname ?? "访客"}
                version={user?.avatarVersion}
                className="size-9 sm:size-10"
                badgeClassName="bg-surface-2 text-sm font-semibold text-ink-3 ring-1 ring-line-2"
              />
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <div>
                    <p className="font-data text-[10px] uppercase tracking-[0.25em] text-brand/75">
                      Write a post
                    </p>
                    <h2 className="mt-1 text-[15px] font-semibold text-ink">写一篇帖子</h2>
                  </div>
                  {!user && !authLoading && (
                    <button
                      type="button"
                      onClick={requestLogin}
                      className={`rounded-chip border border-brand/35 bg-brand-soft/65 px-3 py-1.5 text-xs font-medium text-brand-ink transition-all duration-[180ms] hover:border-brand/60 hover:glow-brand ${FOCUS_RING}`}
                    >
                      登录后发帖
                    </button>
                  )}
                </div>
                {user ? (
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
                      placeholder="标题（可选）"
                      aria-label="讨论标题"
                      className="w-full rounded-card border border-line bg-surface-2/45 px-3 py-2 text-sm font-medium text-ink outline-none transition-colors duration-[180ms] placeholder:font-normal placeholder:text-ink-3 focus:border-brand/50 focus-visible:ring-2 focus-visible:ring-brand/50"
                    />
                    <textarea
                      value={body}
                      onChange={(event) => setBody(event.target.value)}
                      rows={3}
                      maxLength={2000}
                      placeholder={`以「${user.nickname}」的身份说点什么…`}
                      aria-label="讨论正文"
                      className="mt-2 w-full resize-y rounded-card border border-line bg-surface px-3 py-2.5 text-sm leading-relaxed text-ink outline-none transition-colors duration-[180ms] placeholder:text-ink-3 focus:border-brand/50 focus-visible:ring-2 focus-visible:ring-brand/50"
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

          <div className="mt-3">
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
                    onToggle={() => toggleExpanded(post.id)}
                    replyTarget={replyTarget}
                    onReply={() => startReply(post.id)}
                    replyBody={replyBody}
                    onReplyBodyChange={setReplyBody}
                    onCancelReply={() => {
                      setReplyTarget(null);
                      setReplyBody("");
                      setReplyError(null);
                    }}
                    onSubmitReply={() => void submitReply(post.id)}
                    replyPosting={replyPosting}
                    replyError={replyTarget === post.id ? replyError : null}
                    user={user ? { nickname: user.nickname } : null}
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
