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

/** 数据错误态：与 EmptyState 同一套「图标 + 主文案 + 次文案」布局语言；compact 用于列表/详情内联提示。 */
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
      <div
        role="alert"
        className="flex items-start gap-2 rounded-md border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700 dark:border-rose-900 dark:bg-rose-950/40 dark:text-rose-300"
      >
        <AlertIcon className="mt-0.5 size-3.5 shrink-0" />
        <div className="min-w-0 flex-1">
          <p className="break-words">{message}</p>
          {onRetry && (
            <button
              type="button"
              onClick={onRetry}
              className="mt-1.5 rounded-md border border-line px-2 py-1 text-xs text-ink-2 transition-colors hover:bg-surface-2"
            >
              重试
            </button>
          )}
        </div>
      </div>
    );
  }

  return (
    <div
      role="alert"
      className="mx-4 my-6 flex flex-col items-center rounded-xl border border-line bg-surface px-8 py-10 text-center shadow-card"
    >
      <AlertIcon className="size-9 text-rose-500 dark:text-rose-400" />
      <p className="mt-4 max-w-sm break-words text-sm font-medium text-ink">{message}</p>
      <p className="mt-1.5 text-sm text-ink-3">请检查网络连接，或稍后重试</p>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="mt-4 rounded-md border border-line px-3 py-1.5 text-sm text-ink-2 transition-colors hover:bg-surface-2"
        >
          重试
        </button>
      )}
    </div>
  );
}
