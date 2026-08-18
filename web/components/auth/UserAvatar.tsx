"use client";

// 全站唯一的头像组件：有 version 时渲染同源 <img>，否则渲染昵称首字徽章。
// 图片加载失败（版本标记漂移、并发删除、网络抖动）自动退回徽章，页面不会出现
// 破图。version 变化时重置失败态，所以上传后立刻就会重试新图。
//
// 刻意不走 RemoteImage 的 safeRemoteImageUrl：那个校验要求绝对 https 地址且
// 拒绝字面 IP，会把同源的 /api 头像地址拒掉。头像是本站资源，不是外链。

import { useEffect, useState } from "react";
import { avatarUrl } from "@/lib/api";
import { AVATAR_EDGE } from "@/lib/auth/avatarImage";

/** 兜底徽章的默认外观：品牌青→霓虹紫低饱和渐变描边（阅读侧各处沿用）。 */
export const DEFAULT_AVATAR_BADGE =
  "bg-linear-to-br from-brand/25 to-accent/20 text-xs font-semibold text-brand-ink ring-1 ring-brand/30";

export type UserAvatarProps = {
  userId: number | string | null | undefined;
  nickname: string | null | undefined;
  /** 头像内容版本；null/空 表示未设置头像，渲染首字徽章。 */
  version: string | null | undefined;
  /** 尺寸与几何类，两个分支都会应用（各处从 size-5 到 size-14 不等）。 */
  className?: string;
  /** 兜底徽章的配色与字号；后台面板用的是另一套（实心渐变 + 白字）。 */
  badgeClassName?: string;
};

export default function UserAvatar({
  userId,
  nickname,
  version,
  className = "size-7",
  badgeClassName = DEFAULT_AVATAR_BADGE,
}: UserAvatarProps) {
  const [failed, setFailed] = useState(false);
  useEffect(() => setFailed(false), [userId, version]);

  const initial = (nickname ?? "").trim().charAt(0).toUpperCase() || "?";
  const hasImage =
    !failed && version != null && version !== "" && userId != null && userId !== "";

  const base = `flex shrink-0 items-center justify-center overflow-hidden rounded-full ${className}`;
  if (!hasImage) {
    return (
      <span aria-hidden="true" className={`${base} ${badgeClassName}`}>
        {initial}
      </span>
    );
  }
  return (
    <span aria-hidden="true" className={`${base} bg-surface-2 ring-1 ring-brand/30`}>
      {/* 普通 <img>：next.config.ts 已设 images.unoptimized，next/image 没有增益 */}
      <img
        src={avatarUrl(userId, version)}
        alt=""
        width={AVATAR_EDGE}
        height={AVATAR_EDGE}
        loading="lazy"
        decoding="async"
        onError={() => setFailed(true)}
        className="size-full object-cover"
      />
    </span>
  );
}
