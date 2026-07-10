import type { BriefRun } from "@/lib/types";
import { formatDate } from "@/lib/format";
import { briefPicks } from "@/lib/brief";

/** 窄栏顶部的「每日速递」入口卡；点击后在右侧阅读区展开全文。 */
export default function BriefCard({
  run,
  active,
  onSelect,
}: {
  run: BriefRun | null;
  active: boolean;
  onSelect: () => void;
}) {
  if (!run?.summary_markdown) return null;
  const picks = briefPicks(run.summary_markdown);
  const preview = run.brief_zh?.trim();
  return (
    <button
      onClick={onSelect}
      aria-current={active}
      className={`block w-full rounded-xl border p-3 text-left transition-colors ${
        active
          ? "border-indigo-300 bg-indigo-50/70 dark:border-indigo-800 dark:bg-indigo-950/35"
          : "border-slate-200 bg-white hover:bg-slate-50 dark:border-slate-800 dark:bg-slate-900 dark:hover:bg-slate-800/60"
      }`}
    >
      <span className="flex items-baseline gap-2 text-sm">
        <span className="font-semibold">每日速递</span>
        <span className="ml-auto shrink-0 text-xs font-normal text-slate-400">
          {formatDate(run.report_date)}
        </span>
      </span>
      {picks.length > 0 && (
        <span className="mt-1 line-clamp-2 text-xs leading-5 text-slate-400 dark:text-slate-500">
          {picks.length} 条精选：{picks.join(" · ")}
        </span>
      )}
      {picks.length === 0 && preview && (
        <span className="mt-1 line-clamp-2 text-xs leading-5 text-slate-400 dark:text-slate-500">
          {preview}
        </span>
      )}
    </button>
  );
}
