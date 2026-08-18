"use client";

// 👍/👎 反馈按钮组：显示实时计数，自己已选的高亮，再点取消；
// like/dislike 互斥由服务端处理（前端乐观镜像同一语义）。未登录点击会唤起登录框。
// 状态走 useUser() 的覆盖层，行卡片（sm）与详情区（md）天然同步。
// 视觉（设计规范 §3.2/§3.3）：sm = 28px 行尾小图标，md = 32px 描边按钮；
// 激活态实心着色——👍 brand、👎 danger，未激活 hover 时落 surface-2 底。

import { useUser, type FeedbackTarget } from "@/lib/auth/user";

function ThumbIcon({ down = false, filled = false }: { down?: boolean; filled?: boolean }) {
  return (
    <svg
      viewBox="0 0 20 20"
      fill={filled ? "currentColor" : "none"}
      stroke="currentColor"
      strokeWidth="1.4"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className={`size-3.5 shrink-0 ${down ? "rotate-180" : ""}`}
    >
      <path d="M6.9 8.2 9.7 2.8c.45-.88 1.75-.58 1.78.41l.1 3.12h3.05c1.28 0 2.22 1.2 1.92 2.45l-1.35 5.55a1.98 1.98 0 0 1-1.92 1.51H6.9V8.2Z" />
      <path d="M3.4 8.2h3.5v7.62H3.4a.9.9 0 0 1-.9-.9V9.1a.9.9 0 0 1 .9-.9Z" />
    </svg>
  );
}

export default function FeedbackButtons({
  item,
  size = "md",
}: {
  item: FeedbackTarget;
  size?: "sm" | "md";
}) {
  const { feedbackFor, toggleFeedback } = useUser();
  const fb = feedbackFor(item);
  const likeOn = fb.my.includes("like");
  const dislikeOn = fb.my.includes("dislike");

  const base =
    size === "sm"
      ? "inline-flex h-7 items-center gap-1 rounded-md px-1.5 text-[11px] font-data transition-colors duration-[180ms] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
      : "inline-flex h-8 items-center gap-1 rounded-lg border px-2.5 text-xs font-data transition-colors duration-[180ms] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand";

  const likeCls = likeOn
    ? size === "sm"
      ? "bg-brand text-canvas"
      : "border-transparent bg-brand text-canvas"
    : size === "sm"
      ? "text-ink-3 hover:bg-surface-2 hover:text-ink"
      : "border-line text-ink-2 hover:bg-surface-2 hover:text-ink";

  const dislikeCls = dislikeOn
    ? size === "sm"
      ? "bg-danger text-canvas"
      : "border-transparent bg-danger text-canvas"
    : size === "sm"
      ? "text-ink-3 hover:bg-surface-2 hover:text-ink"
      : "border-line text-ink-2 hover:bg-surface-2 hover:text-ink";

  return (
    <span className="inline-flex items-center gap-1" role="group" aria-label="反馈">
      <button
        type="button"
        aria-pressed={likeOn}
        aria-label={`${likeOn ? "取消点赞" : "点赞"}，当前 ${fb.likeCount} 个赞`}
        title={likeOn ? "取消点赞" : "点赞（下次更懂你的口味）"}
        onClick={(e) => {
          e.stopPropagation();
          toggleFeedback(item, "like");
        }}
        className={`${base} ${likeCls}`}
      >
        <ThumbIcon filled={likeOn} />
        {fb.likeCount > 0 ? fb.likeCount : ""}
      </button>
      <button
        type="button"
        aria-pressed={dislikeOn}
        aria-label={`${dislikeOn ? "取消点踩" : "点踩"}，当前 ${fb.dislikeCount} 个踩`}
        title={dislikeOn ? "取消点踩" : "点踩（减少此类内容）"}
        onClick={(e) => {
          e.stopPropagation();
          toggleFeedback(item, "dislike");
        }}
        className={`${base} ${dislikeCls}`}
      >
        <ThumbIcon down filled={dislikeOn} />
        {fb.dislikeCount > 0 ? fb.dislikeCount : ""}
      </button>
    </span>
  );
}
