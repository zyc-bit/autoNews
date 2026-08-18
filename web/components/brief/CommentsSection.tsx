"use client";

// 条目评论区：两级回复树（顶层评论 + 归并后的回复层；更深层级挂到所属顶层下，
// 并标注「回复 @昵称」）。挂载时按 itemId 实时拉取（详情缓存可能陈旧），发表/回复
// 成功后静默整树刷新。需登录才能提交；未登录点「回复」或「发表」时唤起昵称登录框。

import { useEffect, useRef, useState } from "react";
import { motion, type Variants } from "framer-motion";
import * as api from "@/lib/api";
import { relativeTime } from "@/lib/shared/format";
import { useUser } from "@/lib/auth/user";
import UserAvatar from "@/components/auth/UserAvatar";
import type { ItemComment } from "@/lib/brief/types";

/** 入场编排：评论列表交错淡入上移，缓动与设计令牌 --ease-emphasized 一致。 */
const listVariants: Variants = {
  hidden: {},
  show: { transition: { staggerChildren: 0.06 } },
};
const itemVariants: Variants = {
  hidden: { opacity: 0, y: 10 },
  show: { opacity: 1, y: 0, transition: { duration: 0.4, ease: [0.16, 1, 0.3, 1] } },
};

type CommentNode = { comment: ItemComment; replies: ItemComment[] };

function mapComment(c: api.ApiComment): ItemComment {
  return {
    id: c.id,
    nickname: c.nickname,
    body: c.body,
    created_at: c.createdAt,
    parent_id: c.parentId ?? null,
    reply_to_nickname: c.replyToNickname ?? null,
    user_id: c.userId,
    avatar_version: c.avatarVersion ?? null,
  };
}

/**
 * 平铺列表 → 两级树：parent_id 缺失/悬空按顶层计；更深层级的评论沿父链向上
 * 找到顶层祖先，归并到其回复层（展示时以「回复 @昵称」标注原始对话对象）。
 */
function buildTree(comments: ItemComment[]): CommentNode[] {
  const byId = new Map(comments.map((c) => [c.id, c]));
  const isTop = (c: ItemComment) => !c.parent_id || !byId.has(c.parent_id);
  const nodes: CommentNode[] = [];
  const nodeOf = new Map<number, CommentNode>();
  for (const c of comments) {
    if (!isTop(c)) continue;
    const node: CommentNode = { comment: c, replies: [] };
    nodes.push(node);
    nodeOf.set(c.id, node);
  }
  for (const c of comments) {
    if (isTop(c)) continue;
    // 沿父链找顶层祖先；步数上限兜底防止异常数据里的父链环（-1 是不存在的 id，仅作空值兜底）。
    let ancestor = byId.get(c.parent_id ?? -1);
    let guard = comments.length;
    while (ancestor && !isTop(ancestor) && guard > 0) {
      ancestor = byId.get(ancestor.parent_id ?? -1);
      guard -= 1;
    }
    const node = ancestor ? nodeOf.get(ancestor.id) : undefined;
    if (node) node.replies.push(c);
    else nodes.push({ comment: c, replies: [] }); // 父链成环等异常情况：按顶层显示，不丢评论
  }
  return nodes;
}

/** 头像位：有自定义头像则显示，否则回落昵称首字徽章。 */
function Avatar({ comment, small = false }: { comment: ItemComment; small?: boolean }) {
  return (
    <UserAvatar
      userId={comment.user_id}
      nickname={comment.nickname}
      version={comment.avatar_version}
      className={small ? "size-6" : "size-7"}
      badgeClassName={`bg-linear-to-br from-brand/25 to-accent/20 font-semibold text-brand-ink ring-1 ring-brand/30 ${
        small ? "text-[10px]" : "text-xs"
      }`}
    />
  );
}

export default function CommentsSection({ itemId }: { itemId: string }) {
  const { user, requestLogin } = useUser();
  const activeIdentity = useRef(`${user?.id ?? "anonymous"}:${itemId}`);
  activeIdentity.current = `${user?.id ?? "anonymous"}:${itemId}`;
  const loadEpoch = useRef(0);
  const [comments, setComments] = useState<ItemComment[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  const [body, setBody] = useState("");
  const [posting, setPosting] = useState(false);
  const [postError, setPostError] = useState<string | null>(null);
  // 行内回复框：同一时间只展开一个；target 为被回复的评论。
  const [replyTarget, setReplyTarget] = useState<{ id: number; nickname: string } | null>(null);
  const [replyBody, setReplyBody] = useState("");
  const [replyPosting, setReplyPosting] = useState(false);
  const [replyError, setReplyError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    const identity = activeIdentity.current;
    const epoch = ++loadEpoch.current;
    setComments(null);
    setLoadError(null);
    setPosting(false);
    setReplyPosting(false);
    setPostError(null);
    setReplyError(null);
    setReplyTarget(null);
    api
      .listComments(itemId)
      .then((data) => {
        if (active && activeIdentity.current === identity && loadEpoch.current === epoch) {
          setComments(data.comments.map(mapComment));
        }
      })
      .catch((cause) => {
        if (active && activeIdentity.current === identity && loadEpoch.current === epoch) {
          setLoadError(api.isApiError(cause) ? cause.message : "加载评论失败");
        }
      });
    return () => {
      active = false;
    };
  }, [itemId, retry, user?.id]);

  // 发表/回复成功后整树静默刷新（保留当前列表，不清空重排）。
  const refresh = async () => {
    const identity = activeIdentity.current;
    const epoch = loadEpoch.current;
    try {
      const data = await api.listComments(itemId);
      if (activeIdentity.current === identity && loadEpoch.current === epoch) {
        setComments(data.comments.map(mapComment));
      }
    } catch {
      // 刷新失败保持现状，下次操作时再试
    }
  };

  const submit = async () => {
    const text = body.trim();
    if (!text || posting) return;
    if (!user) {
      requestLogin();
      return;
    }
    setPosting(true);
    setPostError(null);
    const identity = activeIdentity.current;
    try {
      await api.postComment(itemId, text);
      if (activeIdentity.current !== identity) return;
      setBody("");
      await refresh();
    } catch (cause) {
      if (activeIdentity.current !== identity) return;
      if (api.isApiError(cause, 401)) {
        requestLogin();
        setPostError("登录已失效，请重新登录后再试");
      } else {
        setPostError(api.isApiError(cause) ? cause.message : "发表评论失败，请稍后重试");
      }
    } finally {
      if (activeIdentity.current === identity) setPosting(false);
    }
  };

  const startReply = (c: ItemComment) => {
    if (!user) {
      requestLogin();
      return;
    }
    setReplyError(null);
    setReplyBody("");
    setReplyTarget((prev) => (prev?.id === c.id ? null : { id: c.id, nickname: c.nickname }));
  };

  const submitReply = async () => {
    const text = replyBody.trim();
    if (!text || replyPosting || !replyTarget) return;
    if (!user) {
      requestLogin();
      return;
    }
    setReplyPosting(true);
    setReplyError(null);
    const identity = activeIdentity.current;
    try {
      await api.postComment(itemId, text, replyTarget.id);
      if (activeIdentity.current !== identity) return;
      setReplyBody("");
      setReplyTarget(null);
      await refresh();
    } catch (cause) {
      if (activeIdentity.current !== identity) return;
      if (api.isApiError(cause, 401)) {
        requestLogin();
        setReplyError("登录已失效，请重新登录后再试");
      } else {
        setReplyError(api.isApiError(cause) ? cause.message : "回复失败，请稍后重试");
      }
    } finally {
      if (activeIdentity.current === identity) setReplyPosting(false);
    }
  };

  const tree = comments ? buildTree(comments) : [];
  const nicknameOf = (id: number | null | undefined) =>
    id != null ? (comments?.find((c) => c.id === id)?.nickname ?? null) : null;

  // 行内回复输入框：挂在被回复的评论下方。
  const replyForm = replyTarget && (
    <form
      className="mt-2.5"
      onSubmit={(e) => {
        e.preventDefault();
        void submitReply();
      }}
    >
      <textarea
        autoFocus
        value={replyBody}
        onChange={(e) => setReplyBody(e.target.value)}
        rows={2}
        maxLength={2000}
        placeholder={`回复 @${replyTarget.nickname}…`}
        aria-label={`回复 ${replyTarget.nickname}`}
        className="w-full resize-y rounded-card border border-line bg-surface-2/60 px-3 py-2 text-sm text-ink outline-none transition-colors duration-[180ms] placeholder:text-ink-3 focus:border-brand/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/50"
      />
      {replyError && (
        <p role="alert" className="mt-1.5 text-xs text-danger">
          {replyError}
        </p>
      )}
      <div className="mt-2 flex justify-end gap-2">
        <button
          type="button"
          onClick={() => setReplyTarget(null)}
          className="rounded-lg px-3 py-1.5 text-sm text-ink-3 transition-colors duration-[180ms] hover:bg-surface-2 hover:text-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
        >
          取消
        </button>
        <button
          type="submit"
          disabled={replyPosting || !replyBody.trim()}
          className="rounded-lg bg-brand px-3.5 py-1.5 text-sm font-medium text-canvas transition-all duration-[180ms] hover:bg-brand-ink hover:glow-brand disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
        >
          {replyPosting ? "回复中…" : "回复"}
        </button>
      </div>
    </form>
  );

  return (
    <motion.section
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.4, ease: [0.16, 1, 0.3, 1] }}
      className="mt-10"
    >
      <div className="mb-3 flex items-center gap-2">
        <h2 className="text-[11px] font-medium uppercase tracking-[0.08em] text-ink-3">评论</h2>
        {comments && comments.length > 0 && (
          <span className="rounded-chip bg-brand-soft px-2 py-0.5 font-data text-[10px] font-medium text-brand-ink">
            {comments.length}
          </span>
        )}
      </div>

      {loadError ? (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-card border border-danger/30 bg-danger/8 px-3 py-2 text-xs text-danger"
        >
          <p className="min-w-0 flex-1 break-words">{loadError}</p>
          <button
            type="button"
            onClick={() => setRetry((v) => v + 1)}
            className="shrink-0 rounded-md border border-danger/40 px-2 py-1 transition-colors duration-[180ms] hover:bg-danger/10 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-danger"
          >
            重试
          </button>
        </div>
      ) : comments === null ? (
        <ul className="space-y-2.5" aria-hidden="true">
          {[0, 1].map((i) => (
            <li key={i} className="flex gap-2.5 rounded-card border border-line bg-surface px-3.5 py-3">
              <span className="size-7 shrink-0 animate-shimmer rounded-full bg-surface-2" />
              <div className="min-w-0 flex-1 space-y-2 py-0.5">
                <div className="h-2.5 w-24 animate-shimmer rounded bg-surface-2" />
                <div className="h-2.5 w-full animate-shimmer rounded bg-surface-2" />
              </div>
            </li>
          ))}
        </ul>
      ) : comments.length === 0 ? (
        <div className="rounded-card border border-dashed border-line-2/70 bg-surface/50 px-4 py-6 text-center">
          <svg
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth={1.5}
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
            className="mx-auto size-6 text-ink-3"
          >
            <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
          </svg>
          <p className="mt-2 text-sm text-ink-3">还没有评论，来说两句。</p>
        </div>
      ) : (
        <motion.ul
          variants={listVariants}
          initial="hidden"
          animate="show"
          className="space-y-2.5"
        >
          {tree.map((node) => (
            <motion.li
              key={node.comment.id}
              variants={itemVariants}
              className="rounded-card border border-line bg-surface px-3.5 py-3 transition-colors duration-[180ms] hover:border-line-2"
            >
              <div className="flex gap-2.5">
                <Avatar comment={node.comment} />
                <div className="min-w-0 flex-1">
                  <p className="flex items-baseline gap-2 text-xs">
                    <span className="font-medium text-ink-2">{node.comment.nickname}</span>
                    <span className="font-data text-[11px] text-ink-3">
                      {relativeTime(node.comment.created_at)}
                    </span>
                  </p>
                  <p className="mt-1 whitespace-pre-wrap break-words text-sm leading-relaxed text-ink">
                    {node.comment.body}
                  </p>
                  <button
                    type="button"
                    onClick={() => startReply(node.comment)}
                    className="mt-1.5 text-xs text-ink-3 transition-colors duration-[180ms] hover:text-brand-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
                  >
                    {replyTarget?.id === node.comment.id ? "取消回复" : "回复"}
                  </button>
                  {replyTarget?.id === node.comment.id && replyForm}
                </div>
              </div>

              {node.replies.length > 0 && (
                <ul className="ml-3.5 mt-2.5 space-y-2 border-l border-line pl-3">
                  {node.replies.map((r) => {
                    // 归并到第二层的深层回复：标注原始对话对象。
                    const showReplyTo = r.parent_id != null && r.parent_id !== node.comment.id;
                    const replyToName = showReplyTo
                      ? (r.reply_to_nickname ?? nicknameOf(r.parent_id))
                      : null;
                    return (
                      <li key={r.id} className="flex gap-2.5 rounded-card bg-surface-2/50 px-3 py-2.5">
                        <Avatar comment={r} small />
                        <div className="min-w-0 flex-1">
                          <p className="flex flex-wrap items-baseline gap-x-2 text-xs">
                            <span className="font-medium text-ink-2">{r.nickname}</span>
                            {replyToName && (
                              <span className="text-brand-ink">回复 @{replyToName}</span>
                            )}
                            <span className="font-data text-[11px] text-ink-3">
                              {relativeTime(r.created_at)}
                            </span>
                          </p>
                          <p className="mt-1 whitespace-pre-wrap break-words text-sm leading-relaxed text-ink">
                            {r.body}
                          </p>
                          <button
                            type="button"
                            onClick={() => startReply(r)}
                            className="mt-1.5 text-xs text-ink-3 transition-colors duration-[180ms] hover:text-brand-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
                          >
                            {replyTarget?.id === r.id ? "取消回复" : "回复"}
                          </button>
                          {replyTarget?.id === r.id && replyForm}
                        </div>
                      </li>
                    );
                  })}
                </ul>
              )}
            </motion.li>
          ))}
        </motion.ul>
      )}

      {user ? (
        <form
          className="mt-4"
          onSubmit={(e) => {
            e.preventDefault();
            void submit();
          }}
        >
          <textarea
            value={body}
            onChange={(e) => setBody(e.target.value)}
            rows={2}
            maxLength={2000}
            placeholder={`以「${user.nickname}」的身份发表评论…`}
            aria-label="发表评论"
            className="w-full resize-y rounded-card border border-line bg-surface px-3 py-2 text-sm text-ink outline-none transition-colors duration-[180ms] placeholder:text-ink-3 focus:border-brand/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/50"
          />
          {postError && (
            <p role="alert" className="mt-1.5 text-xs text-danger">
              {postError}
            </p>
          )}
          <div className="mt-2 flex justify-end">
            <button
              type="submit"
              disabled={posting || !body.trim()}
              className="rounded-lg bg-brand px-3.5 py-1.5 text-sm font-medium text-canvas transition-all duration-[180ms] hover:bg-brand-ink hover:glow-brand disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
            >
              {posting ? "发表中…" : "发表"}
            </button>
          </div>
        </form>
      ) : (
        <p className="mt-4 text-sm text-ink-3">
          <button
            type="button"
            onClick={requestLogin}
            className="font-medium text-brand-ink underline decoration-line-2 underline-offset-4 transition-colors duration-[180ms] hover:decoration-brand focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
          >
            登录
          </button>{" "}
          后即可发表评论
        </p>
      )}
    </motion.section>
  );
}
