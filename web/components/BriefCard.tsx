import type { BriefRun } from "@/lib/types";
import { formatDate } from "@/lib/format";
import { splitBriefOverview } from "@/lib/brief";

/** 卡片内最多展示的分点数，避免「每日速递」卡片比一条信号行还高。 */
const MAX_PREVIEW_POINTS = 4;

/**
 * 窄栏顶部的「每日速递」入口卡；点击后在右侧阅读区展开全文。
 * 头版化处理（设计规范 §3.2）：card-holo 青紫渐变描边 + 顶部 3px 品牌条 + font-data 日期 kicker，
 * 比普通信号行更挺；选中态叠 glow-brand 辉光（与 Loading 骨架的占位造型一致）。
 * 正文复用阅读区同款的 splitBriefOverview 分点规则，把「引导句 + 其一/其二…」的整段导读
 * 拆成一行导语 + 分点列表；历史数据没有语篇标记时退回整段截断。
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
      className={`card-holo relative block w-full overflow-hidden rounded-card p-3.5 pt-4 text-left shadow-card transition-all duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand ${
        active ? "glow-brand" : "hover:-translate-y-px"
      }`}
    >
      {/* 头版顶条：3px 品牌渐变（设计规范 §3.2） */}
      <span aria-hidden="true" className="absolute inset-x-0 top-0 h-[3px] bg-gradient-brand" />
      <span className="flex items-baseline gap-2">
        <span className={`text-[15px] font-semibold ${active ? "text-brand-ink" : "text-ink"}`}>
          每日速递
        </span>
        {/* kicker：日期 + 条数（font-data 等宽数字） */}
        <span className="ml-auto shrink-0 font-data text-[11px] font-medium tracking-[0.08em] text-ink-3">
          {formatDate(run.report_date)}
          {hasPoints ? ` · ${overview.points.length} 条主线` : ""}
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
