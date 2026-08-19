"use client";

// 首页的社区动态摘要。这里只展示最新三帖，并把完整阅读、回复等交互留给
// /board；数据仍统一经过 lib/api.ts，避免首页形成第二套留言板访问逻辑。

import { useCallback, useEffect, useRef, useState } from "react";
import * as api from "@/lib/api";
import { formatDateTime, relativeTime } from "@/lib/shared/format";
import UserAvatar from "@/components/auth/UserAvatar";

const POLL_INTERVAL_MS = 60_000;
const REQUEST_TIMEOUT_MS = 15_000;
const EVENT_DEDUPE_MS = 1_000;
const BODY_EXCERPT_LENGTH = 72;

function BubbleIcon({ className = "size-4" }: { className?: string }) {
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
      <path d="M21 11.5a8.38 8.38 0 0 1-9 8.5 9.6 9.6 0 0 1-4.1-.9L3 21l1.9-4.1A8.2 8.2 0 0 1 3 11.5 8.38 8.38 0 0 1 12 3a8.38 8.38 0 0 1 9 8.5Z" />
    </svg>
  );
}

function ReplyIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.7}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className="size-3.5"
    >
      <path d="m9 17-5-5 5-5" />
      <path d="M4 12h10a6 6 0 0 1 6 6v1" />
    </svg>
  );
}

function bodyExcerpt(body: string): string {
  const compact = body.replace(/\s+/g, " ").trim();
  const characters = Array.from(compact);
  if (characters.length <= BODY_EXCERPT_LENGTH) return compact;
  return `${characters.slice(0, BODY_EXCERPT_LENGTH).join("").trimEnd()}…`;
}

function postHeadline(post: api.ApiBoardPost): string {
  return post.title?.trim() || bodyExcerpt(post.body) || "未命名讨论";
}

function postAuthor(post: api.ApiBoardPost) {
  return {
    id: post.userId ?? post.author?.id ?? null,
    nickname: post.nickname?.trim() || post.author?.nickname?.trim() || "匿名用户",
    avatarVersion: post.avatarVersion ?? post.author?.avatarVersion ?? null,
  };
}

function LatestPostsSkeleton() {
  return (
    <div role="status" aria-live="polite" className="grid sm:grid-cols-3">
      <span className="sr-only">正在加载社区新帖</span>
      {[0, 1, 2].map((index) => (
        <div
          key={index}
          aria-hidden="true"
          className="border-t border-line/70 px-4 py-4 first:border-t-0 sm:border-l sm:border-t-0 sm:first:border-l-0"
        >
          <div className="flex items-center gap-2.5">
            <span className="size-7 animate-shimmer rounded-full bg-surface-2" />
            <span className="h-2.5 w-24 animate-shimmer rounded bg-surface-2" />
          </div>
          <span className="mt-3 block h-3 w-5/6 animate-shimmer rounded bg-surface-2" />
          <span className="mt-2 block h-3 w-2/3 animate-shimmer rounded bg-surface-2" />
        </div>
      ))}
    </div>
  );
}

function LatestPostCard({ post }: { post: api.ApiBoardPost }) {
  const author = postAuthor(post);
  const headline = postHeadline(post);
  const exactTime = formatDateTime(post.createdAt);
  const timeLabel = relativeTime(post.createdAt) || exactTime || "最近";
  const replyCount = Number.isFinite(Number(post.replyCount))
    ? Math.max(0, Number(post.replyCount))
    : 0;
  const postId = Number(post.id);
  const href = `/board/?thread=${encodeURIComponent(String(postId))}#post-${postId}`;

  return (
    <a
      href={href}
      aria-label={`查看${author.nickname}发布的帖子：${headline}`}
      className="group flex min-w-0 flex-col border-t border-line/70 px-4 py-4 transition-colors duration-[180ms] first:border-t-0 hover:bg-accent/5 focus-visible:z-10 focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-brand sm:border-l sm:border-t-0 sm:first:border-l-0"
    >
      <div className="flex min-w-0 items-center gap-2.5">
        <UserAvatar
          userId={author.id}
          nickname={author.nickname}
          version={author.avatarVersion}
          className="size-7"
        />
        <span className="min-w-0 truncate text-xs font-semibold text-ink-2">
          {author.nickname}
        </span>
        <time
          dateTime={post.createdAt}
          title={exactTime || undefined}
          className="ml-auto shrink-0 font-data text-[10px] text-ink-3"
        >
          {timeLabel}
        </time>
      </div>

      <h3 className="mt-3 line-clamp-2 min-h-[2.8rem] break-words text-[14px] font-semibold leading-[1.55] text-ink transition-colors duration-[180ms] group-hover:text-accent">
        {headline}
      </h3>

      <div className="mt-3 flex items-center justify-between gap-3 text-[11px] text-ink-3">
        <span className="inline-flex items-center gap-1.5">
          <ReplyIcon />
          {replyCount > 0 ? `${replyCount} 条回复` : "等待回应"}
        </span>
        <span className="font-medium text-accent transition-transform duration-[180ms] group-hover:translate-x-0.5">
          查看帖子 <span aria-hidden="true">→</span>
        </span>
      </div>
    </a>
  );
}

export default function LatestBoardPosts() {
  const [posts, setPosts] = useState<api.ApiBoardPost[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [liveMessage, setLiveMessage] = useState("");
  const mountedRef = useRef(false);
  const inFlightRef = useRef(false);
  const loadedOnceRef = useRef(false);
  const latestPostIdRef = useRef<number | null>(null);
  const lastRequestStartedAtRef = useRef(0);
  const requestEpochRef = useRef(0);
  const requestControllerRef = useRef<AbortController | null>(null);

  const loadPosts = useCallback(async (options?: { foreground?: boolean; force?: boolean }) => {
    if (inFlightRef.current) return;
    const now = Date.now();
    if (!options?.force && now - lastRequestStartedAtRef.current < EVENT_DEDUPE_MS) return;

    inFlightRef.current = true;
    lastRequestStartedAtRef.current = now;
    const requestEpoch = ++requestEpochRef.current;
    const controller = new AbortController();
    requestControllerRef.current = controller;
    const timeout = window.setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
    if (options?.foreground) {
      setLoading(true);
      setError(null);
    }

    try {
      const result = await api.listBoardPosts({
        sort: "latest",
        limit: 3,
        includeReplies: false,
        signal: controller.signal,
      });
      if (!mountedRef.current || requestEpoch !== requestEpochRef.current) return;

      const nextPosts = Array.isArray(result.posts) ? result.posts.slice(0, 3) : [];
      const nextLatestId = nextPosts[0] ? Number(nextPosts[0].id) : null;
      if (
        loadedOnceRef.current &&
        nextLatestId !== null &&
        (latestPostIdRef.current === null || nextLatestId > latestPostIdRef.current)
      ) {
        setLiveMessage(`社区有新帖：${postHeadline(nextPosts[0])}`);
      }
      latestPostIdRef.current = nextLatestId;
      loadedOnceRef.current = true;
      setPosts(nextPosts);
      setError(null);
    } catch (cause) {
      if (!mountedRef.current || requestEpoch !== requestEpochRef.current) return;
      setError(
        controller.signal.aborted
          ? "加载社区新帖超时，请重试"
          : api.isApiError(cause)
            ? cause.message
            : "加载社区新帖失败，请稍后重试",
      );
    } finally {
      window.clearTimeout(timeout);
      if (requestEpoch === requestEpochRef.current) {
        requestControllerRef.current = null;
        inFlightRef.current = false;
        if (mountedRef.current) setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    void loadPosts({ foreground: true, force: true });

    const refreshWhenVisible = () => {
      if (document.visibilityState === "visible") void loadPosts();
    };
    const pollTimer = window.setInterval(refreshWhenVisible, POLL_INTERVAL_MS);
    window.addEventListener("focus", refreshWhenVisible);
    document.addEventListener("visibilitychange", refreshWhenVisible);

    return () => {
      mountedRef.current = false;
      requestEpochRef.current += 1;
      requestControllerRef.current?.abort();
      requestControllerRef.current = null;
      inFlightRef.current = false;
      window.clearInterval(pollTimer);
      window.removeEventListener("focus", refreshWhenVisible);
      document.removeEventListener("visibilitychange", refreshWhenVisible);
    };
  }, [loadPosts]);

  const retry = () => {
    void loadPosts({ foreground: posts.length === 0, force: true });
  };

  return (
    <section aria-labelledby="latest-board-posts-title" className="py-4 sm:py-5">
      <p className="sr-only" role="status" aria-live="polite" aria-atomic="true">
        {liveMessage}
      </p>
      <div className="overflow-hidden rounded-pop border border-accent/25 bg-surface/85 shadow-card backdrop-blur-sm">
        <header className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-line/70 px-4 py-3 sm:px-5">
          <span className="flex size-8 shrink-0 items-center justify-center rounded-[10px] border border-accent/30 bg-accent/10 text-accent">
            <BubbleIcon />
          </span>
          <div>
            <p className="font-data text-[9px] font-medium uppercase tracking-[0.24em] text-accent/75">
              Community pulse
            </p>
            <h2 id="latest-board-posts-title" className="mt-0.5 text-sm font-semibold text-ink">
              社区新帖
            </h2>
          </div>
          <p className="hidden text-xs text-ink-3 md:block">看看大家刚刚分享了什么</p>
          {error && posts.length > 0 && (
            <p role="alert" className="ml-auto text-[11px] text-danger">
              更新失败 ·{" "}
              <button
                type="button"
                onClick={retry}
                className="rounded-sm underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
              >
                重试
              </button>
            </p>
          )}
          <a
            href="/board/"
            className={`${error && posts.length > 0 ? "" : "ml-auto"} rounded-chip border border-accent/30 bg-accent/8 px-3 py-1.5 text-xs font-semibold text-accent transition-colors duration-[180ms] hover:border-accent/55 hover:bg-accent/12 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand`}
          >
            查看全部
          </a>
        </header>

        {loading && posts.length === 0 ? (
          <LatestPostsSkeleton />
        ) : error && posts.length === 0 ? (
          <div role="alert" className="flex flex-wrap items-center justify-between gap-3 px-4 py-5 sm:px-5">
            <div>
              <p className="text-sm font-medium text-ink">暂时无法读取社区新帖</p>
              <p className="mt-1 text-xs text-danger">{error}</p>
            </div>
            <button
              type="button"
              onClick={retry}
              className="rounded-chip border border-danger/30 px-3 py-1.5 text-xs font-medium text-danger transition-colors hover:bg-danger/8 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
            >
              重新加载
            </button>
          </div>
        ) : posts.length === 0 ? (
          <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-5 sm:px-5">
            <div>
              <p className="text-sm font-medium text-ink">社区还没有帖子</p>
              <p className="mt-1 text-xs text-ink-3">分享一条发现，开启今天的讨论。</p>
            </div>
            <a
              href="/board/#compose"
              className="rounded-chip bg-accent px-3.5 py-2 text-xs font-semibold text-white transition-all duration-[180ms] hover:glow-accent focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
            >
              成为第一个发帖的人
            </a>
          </div>
        ) : (
          <div
            className={`grid ${
              posts.length === 1
                ? "sm:grid-cols-1"
                : posts.length === 2
                  ? "sm:grid-cols-2"
                  : "sm:grid-cols-3"
            }`}
          >
            {posts.map((post) => (
              <LatestPostCard key={post.id} post={post} />
            ))}
          </div>
        )}
      </div>
    </section>
  );
}
