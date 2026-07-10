/** 空数据态：图标 + 主/次文案，整体偏上 1/3 摆放（非死居中），弱化视觉压迫感。 */
export default function EmptyState() {
  return (
    <div className="flex min-h-[70vh] flex-col items-center px-6 pt-[18vh] text-center">
      <svg
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth={1.5}
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
        className="size-9 text-ink-3"
      >
        <path d="M4 12h4.5l1 2h5l1-2H20" />
        <path d="M5.5 5h13l1.5 7v6a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1v-6l1.5-7z" />
      </svg>
      <p className="mt-4 text-sm font-medium text-ink">还没有数据</p>
      <p className="mt-1.5 max-w-sm text-sm text-ink-3">
        请确认后端已运行 <code className="rounded bg-surface-2 px-1 text-ink-2">autonews run</code>{" "}
        且成功 synced 到 Supabase。
      </p>
    </div>
  );
}
