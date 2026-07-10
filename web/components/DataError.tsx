export default function DataError({
  message,
  onRetry,
  compact = false,
}: {
  message: string;
  onRetry?: () => void;
  compact?: boolean;
}) {
  return (
    <div
      role="alert"
      className={`border border-rose-200 bg-rose-50 text-rose-800 dark:border-rose-900 dark:bg-rose-950/40 dark:text-rose-300 ${
        compact ? "rounded-md px-3 py-2 text-xs" : "mx-4 my-6 rounded-lg p-6 text-sm"
      }`}
    >
      <p className="break-words">{message}</p>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="mt-3 rounded-md border border-rose-300 px-3 py-1.5 font-medium transition-colors hover:bg-rose-100 dark:border-rose-800 dark:hover:bg-rose-900/60"
        >
          重试
        </button>
      )}
    </div>
  );
}
