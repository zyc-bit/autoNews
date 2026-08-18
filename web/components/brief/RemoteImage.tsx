"use client";

import { useState } from "react";
import { safeHttpUrl } from "@/lib/shared/url";

export type RemoteImageFit = "cover" | "contain";
export type RemoteImageVariant = "thumbnail" | "lead";

/** Remote article art must remain HTTPS and must not embed URL credentials. */
export function safeRemoteImageUrl(value: unknown): string | null {
  const safe = safeHttpUrl(value);
  if (!safe) return null;
  const url = new URL(safe);
  const hostname = url.hostname.toLowerCase().replace(/\.$/, "");
  const localName =
    hostname === "localhost" || hostname.endsWith(".localhost") || hostname.endsWith(".local");
  // Browser-side code cannot safely resolve and pin arbitrary hosts. Reject
  // literal IP targets outright; non-trusted personal feeds never receive an
  // image URL from the backend in the first place.
  const literalAddress = /^\d{1,3}(?:\.\d{1,3}){3}$/.test(hostname) || hostname.includes(":");
  return url.protocol === "https:" &&
    !url.username &&
    !url.password &&
    !localName &&
    !literalAddress
    ? url.href
    : null;
}

export function imageAltForContext(
  alt: string | null | undefined,
  ...nearbyText: Array<string | null | undefined>
): string {
  const value = alt?.trim() ?? "";
  if (!value) return "";
  const normalized = value.replace(/\s+/g, " ").toLowerCase();
  const duplicatesNearbyText = nearbyText.some(
    (text) => text?.trim().replace(/\s+/g, " ").toLowerCase() === normalized,
  );
  return duplicatesNearbyText ? "" : value;
}

/**
 * 论文图和正文 figure 通常是图表或截图，裁切会丢失信息；新闻配图则适合铺满。
 * sourceType 作为论文聚合源的兜底，imageSource 优先识别明确的 figure。
 */
export function remoteImageFit(
  sourceType: string | null | undefined,
  imageSource: string | null | undefined,
): RemoteImageFit {
  const kind = `${sourceType ?? ""} ${imageSource ?? ""}`.toLowerCase();
  return /(?:arxiv|paper|openalex|semantic|crossref|figure)/.test(kind) ? "contain" : "cover";
}

/**
 * 原生 HTTPS 远程图片：不经过 Next 图片优化，也不把第三方域名固化进构建配置。
 * 加载失败后整块退出布局，调用方的弹性文字栏会自然恢复为全宽。
 */
export default function RemoteImage({
  src,
  alt,
  fit = "cover",
  variant = "thumbnail",
  className = "",
  onUnavailable,
}: {
  src: string | null | undefined;
  alt?: string | null;
  fit?: RemoteImageFit;
  variant?: RemoteImageVariant;
  className?: string;
  onUnavailable?: () => void;
}) {
  const safeSrc = safeRemoteImageUrl(src);
  const [failedSrc, setFailedSrc] = useState<string | null>(null);

  if (!safeSrc || failedSrc === safeSrc) return null;

  const ratio = variant === "lead" ? "aspect-[16/10]" : "aspect-[4/3]";
  const fitClass =
    fit === "contain" ? "bg-white object-contain p-1.5" : "object-cover";

  return (
    <div
      className={`${ratio} shrink-0 overflow-hidden rounded-lg border border-line bg-surface-2 ${className}`}
    >
      <img
        src={safeSrc}
        alt={alt?.trim() ?? ""}
        width={variant === "lead" ? 1600 : 400}
        height={variant === "lead" ? 1000 : 300}
        loading="lazy"
        decoding="async"
        referrerPolicy="no-referrer"
        className={`h-full w-full ${fitClass}`}
        onError={() => {
          setFailedSrc(safeSrc);
          onUnavailable?.();
        }}
      />
    </div>
  );
}
