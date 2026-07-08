import type { ItemSummary } from "@/lib/types";
import { relativeTime } from "@/lib/format";

export default function SignalRow({
  item,
  active,
  onSelect,
}: {
  item: ItemSummary;
  active: boolean;
  onSelect: (id: string) => void;
}) {
  const title = item.title_zh || item.title;
  return (
    <button
      onClick={() => onSelect(item.id)}
      className={`flex w-full items-start justify-between gap-3 border-l-2 px-4 py-2.5 text-left transition-colors ${
        active
          ? "border-blue-500 bg-slate-50 dark:bg-slate-800/60"
          : "border-transparent hover:bg-slate-50 dark:hover:bg-slate-800/40"
      }`}
    >
      <span className="text-sm leading-snug">{title}</span>
      <span className="shrink-0 pt-0.5 text-xs text-slate-400">
        {relativeTime(item.published_at || item.created_at)}
      </span>
    </button>
  );
}
