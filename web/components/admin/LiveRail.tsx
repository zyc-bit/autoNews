"use client";

// 右栏：实时流 + 排行。
//
// 和左栏一样在五个 tab 之间常驻，但职责相反——左栏回答「有没有出问题」，
// 右栏回答「现在有人在用吗」。三块都是「最近发生了什么」的时间序内容：
// 评论、待处理请求、谁在互动。
//
// 排行点击直达单用户下钻，所以运营者从「这个人反馈最多」到「他反馈了什么」
// 是一步，不用先切到用户 tab 再翻表格。

import type {
  AdminComment,
  AdminPendingRequest,
  AdminUserSummary,
} from "@/lib/admin/adminApi";
import { relativeTime } from "@/lib/shared/format";
import { Meter, RailCard, RailTitle } from "./Primitives";

const FOCUS_RING =
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand";

/** 侧栏只有 300px，长列表一律截断到这几条，完整数据在中栏的表里。 */
const COMMENT_LIMIT = 8;
const REQUEST_LIMIT = 6;
const LEADER_LIMIT = 8;

export default function LiveRail({
  comments,
  requests,
  users,
  onSelectUser,
  className = "space-y-3",
}: {
  comments: AdminComment[];
  requests: AdminPendingRequest[];
  users: AdminUserSummary[];
  onSelectUser: (userId: number) => void;
  /**
   * 由父级决定这三块怎么排。三栏布局下是竖着叠（默认），两栏布局下右栏落到
   * 内容底部、改成横向三格——竖着叠会拖出很长一截空白。
   */
  className?: string;
}) {
  const leaders = [...users]
    .filter((user) => user.feedbackCount + user.commentCount > 0)
    .sort(
      (a, b) =>
        b.feedbackCount + b.commentCount - (a.feedbackCount + a.commentCount),
    )
    .slice(0, LEADER_LIMIT);
  const peak = leaders.length
    ? leaders[0].feedbackCount + leaders[0].commentCount
    : 0;

  return (
    <div className={className}>
      <RailCard>
        <RailTitle
          title="评论流"
          aside={
            <span className="font-data text-[11px] text-ink-3">
              最近 {Math.min(comments.length, COMMENT_LIMIT)} 条
            </span>
          }
        />
        {comments.length === 0 ? (
          <p className="mt-2.5 text-[11px] text-ink-3">还没有评论。</p>
        ) : (
          <ul className="mt-2.5 space-y-2.5">
            {comments.slice(0, COMMENT_LIMIT).map((comment) => (
              <li key={comment.id} className="border-l-2 border-line-2/60 pl-2.5">
                <div className="flex items-baseline justify-between gap-1.5">
                  <span className="min-w-0 truncate text-[11px] font-medium text-ink-2">
                    {comment.nickname ?? `#${comment.userId}`}
                  </span>
                  <span className="shrink-0 font-data text-[10px] text-ink-3">
                    {comment.isReply ? "回复 · " : ""}
                    {relativeTime(comment.createdAt)}
                  </span>
                </div>
                <p className="mt-0.5 line-clamp-3 text-[11px] leading-relaxed text-ink-2">
                  {comment.body}
                </p>
                <p
                  className="mt-0.5 truncate font-data text-[10px] text-ink-3"
                  title={comment.itemTitle ?? comment.itemId}
                >
                  {comment.itemTitle ?? comment.itemId}
                </p>
              </li>
            ))}
          </ul>
        )}
      </RailCard>

      <RailCard className={requests.length > 0 ? "border-gold/30" : undefined}>
        <RailTitle
          title="待处理请求"
          aside={
            <span className="font-data text-[11px] text-ink-3">
              {requests.length} 条
            </span>
          }
        />
        {requests.length === 0 ? (
          <p className="mt-2.5 text-[11px] text-ink-3">没有待处理的信息源请求。</p>
        ) : (
          <ul className="mt-2.5 space-y-2">
            {requests.slice(0, REQUEST_LIMIT).map((request) => (
              <li
                key={request.id}
                className="rounded-lg border border-line-2/50 bg-surface-2/30 px-2.5 py-2"
              >
                <div className="flex items-start justify-between gap-2">
                  <span className="min-w-0">
                    <span
                      className="block truncate text-[11px] font-medium text-ink-2"
                      title={request.name}
                    >
                      {request.name}
                    </span>
                    <span className="font-data text-[10px] text-ink-3">
                      {request.nickname ?? `#${request.userId}`} · {request.kind} ·{" "}
                      {relativeTime(request.createdAt)}
                    </span>
                  </span>
                  {request.url ? (
                    <a
                      href={request.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className={`shrink-0 text-[10px] text-brand-ink hover:underline ${FOCUS_RING}`}
                    >
                      打开 ↗
                    </a>
                  ) : null}
                </div>
                {request.note ? (
                  <p className="mt-1 line-clamp-2 text-[10px] leading-relaxed text-ink-3">
                    {request.note}
                  </p>
                ) : null}
              </li>
            ))}
            {requests.length > REQUEST_LIMIT ? (
              <li className="font-data text-[10px] text-ink-3">
                另有 {requests.length - REQUEST_LIMIT} 条，见用户分区
              </li>
            ) : null}
          </ul>
        )}
      </RailCard>

      <RailCard>
        <RailTitle
          title="互动排行"
          aside={<span className="font-data text-[11px] text-ink-3">反馈+评论</span>}
        />
        {leaders.length === 0 ? (
          <p className="mt-2.5 text-[11px] text-ink-3">还没有人产生互动。</p>
        ) : (
          <ol className="mt-2.5 space-y-1.5">
            {leaders.map((user, index) => {
              const total = user.feedbackCount + user.commentCount;
              return (
                <li key={user.id}>
                  <button
                    type="button"
                    onClick={() => onSelectUser(user.id)}
                    className={`flex w-full items-center gap-2 rounded px-1 py-0.5 text-left transition-colors hover:bg-brand-soft/40 ${FOCUS_RING}`}
                  >
                    <span
                      aria-hidden="true"
                      className="w-3 shrink-0 font-data text-[10px] tabular-nums text-ink-3"
                    >
                      {index + 1}
                    </span>
                    <span
                      className="min-w-0 flex-1 truncate text-[11px] text-ink-2"
                      title={user.nickname}
                    >
                      {user.nickname}
                    </span>
                    <Meter ratio={peak > 0 ? total / peak : 0} width={40} />
                    <span className="w-6 shrink-0 text-right font-data text-[11px] tabular-nums text-ink-2">
                      {total}
                    </span>
                    <span className="w-12 shrink-0 text-right font-data text-[10px] text-ink-3">
                      {user.lastActiveAt ? relativeTime(user.lastActiveAt) : "从未"}
                    </span>
                  </button>
                </li>
              );
            })}
          </ol>
        )}
      </RailCard>
    </div>
  );
}
