import type { BriefRun } from "@/lib/types";
import { formatDate } from "@/lib/format";
import { briefPicks } from "@/lib/brief";

/**
 * 窄栏顶部的「每日速递」入口卡；点击后在右侧阅读区展开全文。
 * 品牌化处理：品牌浅底渐变常驻（区别于普通信号行），选中态描边转实心品牌色。
 */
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
      className={`block w-full rounded-xl border bg-gradient-to-br from-brand-soft to-surface p-3 text-left shadow-card transition-colors duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand ${
        active ? "border-brand" : "border-line hover:border-line-2"
      }`}
    >
      <span className="flex items-center gap-2">
        <span className={`text-[15px] font-semibold ${active ? "text-brand-ink" : "text-ink"}`}>
          每日速递
        </span>
        <span className="ml-auto shrink-0 rounded-md bg-surface-2 px-1.5 py-0.5 text-xs tabular-nums text-ink-2">
          {formatDate(run.report_date)}
        </span>
      </span>
      {picks.length > 0 && (
        <span className="mt-1.5 line-clamp-3 block text-xs leading-5 text-ink-2">
          {picks.length} 条精选：{picks.join(" · ")}
        </span>
      )}
      {picks.length === 0 && preview && (
        <span className="mt-1.5 line-clamp-3 block text-xs leading-5 text-ink-2">{preview}</span>
      )}
    </button>
  );
}
