"use client";

// 折叠态信号的轻量评论预览。列表模式最多展示三条，头条模式只展示最新一条；
// 这里不再发起评论请求，完整评论树与发帖/回复仍由展开后的 CommentsSection 负责。

import type { ItemComment } from "@/lib/brief/types";
import { relativeTime } from "@/lib/shared/format";
import UserAvatar from "../auth/UserAvatar";

export default function CommentPreview({
  comments,
  totalCount,
  variant = "list",
}: {
  comments: ItemComment[];
  totalCount: number;
  variant?: "list" | "headline";
}) {
  if (variant === "headline") {
    const latest = comments[comments.length - 1];
    if (!latest) return null;

    return (
      <section
        aria-label="最新评论"
        data-comment-preview
        className="mt-2 border-l-2 border-brand/25 pl-3"
      >
        <div className="flex min-w-0 gap-2 text-[12.5px] leading-[1.6] text-ink-2">
          <UserAvatar
            userId={latest.user_id}
            nickname={latest.nickname}
            version={latest.avatar_version}
            className="mt-0.5 size-5"
            badgeClassName="bg-linear-to-br from-brand/25 to-accent/20 text-[9px] font-semibold text-brand-ink ring-1 ring-brand/30"
          />
          <p className="line-clamp-2 min-w-0 flex-1 break-words">
            <span className="mr-1 text-[11px] text-ink-3">评论 {totalCount} ·</span>
            <span className="font-medium text-ink-2">{latest.nickname}</span>
            {latest.reply_to_nickname && (
              <span className="text-brand-ink"> 回复 @{latest.reply_to_nickname}</span>
            )}
            <span>：{latest.body}</span>
          </p>
        </div>
      </section>
    );
  }

  const visible = comments.slice(0, 3);
  if (visible.length === 0) return null;

  return (
    <section
      aria-label="评论预览"
      data-comment-preview
      className="mt-3 border-l-2 border-brand/25 pl-3"
    >
      <div className="flex items-baseline gap-2 text-[11px] text-ink-3">
        <span className="font-medium text-ink-2">评论</span>
        <span className="font-data">{totalCount}</span>
        {totalCount > visible.length && <span>· 展示最新 {visible.length} 条</span>}
      </div>
      <ul className="mt-1.5 space-y-1.5">
        {visible.map((comment) => (
          <li
            key={comment.id}
            data-comment-id={comment.id}
            className="flex min-w-0 gap-2 text-[12.5px] leading-[1.6] text-ink-2"
          >
            <UserAvatar
              userId={comment.user_id}
              nickname={comment.nickname}
              version={comment.avatar_version}
              className="mt-0.5 size-5"
              badgeClassName="bg-linear-to-br from-brand/25 to-accent/20 text-[9px] font-semibold text-brand-ink ring-1 ring-brand/30"
            />
            <div className="min-w-0 flex-1">
              <p className="flex flex-wrap items-baseline gap-x-1.5 text-[11px] text-ink-3">
                <span className="font-medium text-ink-2">{comment.nickname}</span>
                {comment.reply_to_nickname && (
                  <span className="text-brand-ink">回复 @{comment.reply_to_nickname}</span>
                )}
                <span className="font-data">{relativeTime(comment.created_at)}</span>
              </p>
              <p className="mt-0.5 line-clamp-2 whitespace-pre-wrap break-words">{comment.body}</p>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
