import type { BriefRun } from "@/lib/types";
import { formatDate } from "@/lib/format";
import { splitBriefOverview } from "@/lib/brief";

/** 卡片内最多展示的分点数，避免「每日速递」卡片比一条信号行还高。 */
const MAX_PREVIEW_POINTS = 4;

/**
 * 窄栏顶部的「每日速递」入口卡；点击后在右侧阅读区展开全文。
 * 品牌化处理：品牌浅底渐变常驻（区别于普通信号行），选中态描边转实心品牌色。
 * 正文复用阅读区同款的 splitBriefOverview 分点规则，把「引导句 + 其一/其二…」的整段导读
 * 拆成一行导语 + 分点列表，比整段堆文字更易扫读；历史数据没有语篇标记时退回整段截断。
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
  const overview = splitBriefOverview(run.brief_zh);
  const hasPoints = overview.points.length >= 2;
  const visiblePoints = overview.points.slice(0, MAX_PREVIEW_POINTS);
  const hiddenCount = overview.points.length - visiblePoints.length;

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
      {hasPoints ? (
        <>
          {overview.lead && (
            <span className="mt-1.5 block truncate text-xs text-ink-3">{overview.lead}</span>
          )}
          <ul className="mt-1 list-disc space-y-1 pl-4 marker:text-brand">
            {visiblePoints.map((point, i) => (
              <li key={i} className="line-clamp-1 text-xs leading-5 text-ink-2">
                {point}
              </li>
            ))}
          </ul>
          {hiddenCount > 0 && (
            <span className="mt-1 block text-xs text-ink-3">
              还有 {hiddenCount} 条主线 · 点击查看完整速递
            </span>
          )}
        </>
      ) : (
        (overview.points[0] ?? overview.lead) && (
          <span className="mt-1.5 line-clamp-3 block text-xs leading-5 text-ink-2">
            {overview.points[0] ?? overview.lead}
          </span>
        )
      )}
    </button>
  );
}
