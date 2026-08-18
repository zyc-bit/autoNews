"use client";

import { motion } from "framer-motion";

/** 错误图标：警示色仅用于图标本身，文案保持中性以呼应整体克制的视觉语言。 */
function AlertIcon({ className }: { className: string }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.5}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className={className}
    >
      <circle cx="12" cy="12" r="9" />
      <line x1="12" y1="7.5" x2="12" y2="13" />
      <line x1="12" y1="16" x2="12" y2="16.01" />
    </svg>
  );
}

const RETRY_BUTTON_CLASS =
  "inline-flex items-center rounded-lg border border-line-2/60 bg-surface-2/70 text-ink-2 transition-all duration-150 hover:border-brand/60 hover:text-brand-ink hover:glow-brand focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand";

/**
 * 数据错误态：与 EmptyState 同一套「图标 + 主文案 + 次文案」布局语言；
 * compact 用于列表/详情内联提示。入场用 framer-motion 淡入上移，重试按钮
 * hover 时叠加品牌辉光。props 签名保持不变。
 */
export default function DataError({
  message,
  onRetry,
  compact = false,
}: {
  message: string;
  onRetry?: () => void;
  compact?: boolean;
}) {
  if (compact) {
    return (
      <motion.div
        role="alert"
        initial={{ opacity: 0, y: 6 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.25, ease: "easeOut" }}
        className="flex items-start gap-2 rounded-card border border-danger/30 bg-danger/8 px-3 py-2 text-xs text-danger"
      >
        <AlertIcon className="mt-0.5 size-3.5 shrink-0" />
        <div className="min-w-0 flex-1">
          <p className="break-words">{message}</p>
          {onRetry && (
            <button type="button" onClick={onRetry} className={`mt-2 h-8 px-2.5 text-xs ${RETRY_BUTTON_CLASS}`}>
              重试
            </button>
          )}
        </div>
      </motion.div>
    );
  }

  return (
    <motion.div
      role="alert"
      initial={{ opacity: 0, scale: 0.96, y: 10 }}
      animate={{ opacity: 1, scale: 1, y: 0 }}
      transition={{ duration: 0.4, ease: [0.16, 1, 0.3, 1] }}
      className="mx-4 my-6 flex flex-col items-center rounded-pop border border-danger/25 bg-surface/80 px-8 py-10 text-center shadow-pop backdrop-blur-md"
    >
      <motion.div
        initial={{ scale: 0.6, opacity: 0 }}
        animate={{ scale: 1, opacity: 1 }}
        transition={{ delay: 0.08, type: "spring", stiffness: 300, damping: 18 }}
        className="flex size-14 items-center justify-center rounded-full border border-danger/30 bg-danger/10 glow-danger"
      >
        <AlertIcon className="size-7 text-danger" />
      </motion.div>
      <p className="mt-5 font-data text-[11px] uppercase tracking-[0.3em] text-danger/80">Uplink Error</p>
      <p className="mt-3 max-w-sm break-words text-sm font-medium text-ink">{message}</p>
      <p className="mt-1.5 text-sm text-ink-3">请检查网络连接，或稍后重试</p>
      {onRetry && (
        <button type="button" onClick={onRetry} className={`mt-5 h-9 px-4 text-sm ${RETRY_BUTTON_CLASS}`}>
          重试
        </button>
      )}
    </motion.div>
  );
}
