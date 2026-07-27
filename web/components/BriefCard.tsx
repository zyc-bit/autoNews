import type { BriefRun, ItemSummary } from "@/lib/types";
import { formatDate } from "@/lib/format";
import { briefOverviewFromPicks, splitBriefOverview } from "@/lib/brief";

/** 卡片内最多展示的分点数，避免「每日速递」卡片比一条信号行还高。 */
const MAX_PREVIEW_POINTS = 3;

/**
 * 窄栏顶部的「每日速递」入口卡；点击后在右侧阅读区展开全文。
 * 头版化处理（设计规范 §3.2）：card-holo 青紫渐变描边 + 顶部 3px 品牌条 + font-data 日期 kicker，
 * 比普通信号行更挺；选中态叠 glow-brand 辉光（与 Loading 骨架的占位造型一致）。
 * 游客版把编辑导读按主题/句界拆成主线；登录版直接复用服务端画像排序后的前四条，
 * 因此入口卡、今日导读与今日精选始终使用同一份内容顺序。
 */
export default function BriefCard({
  run,
  picks,
  personalizedFor,
  active,
  onSelect,
}: {
  run: BriefRun | null;
  picks: ItemSummary[];
  personalizedFor: string | null;
  active: boolean;
  onSelect: () => void;
}) {
  if (!run?.summary_markdown && !run?.brief_zh) return null;
  const globalOverview = splitBriefOverview(run.brief_zh, run.metadata);
  const overview =
    personalizedFor && picks.length > 0
      ? briefOverviewFromPicks(picks, personalizedFor, 4)
      : globalOverview;
  const visibleSections = overview.sections.slice(0, MAX_PREVIEW_POINTS);
  const hiddenCount = overview.sections.length - visibleSections.length;

  return (
    <button
      onClick={onSelect}
      data-signal-trigger="true"
      aria-current={active}
      className={`brief-card interactive-lift group card-holo relative block w-full overflow-hidden rounded-card p-3.5 pt-4 text-left shadow-card transition-all duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand ${
        active ? "glow-brand" : ""
      }`}
    >
      <span
        aria-hidden="true"
        className={`scan-beam pointer-events-none absolute inset-0 transition-opacity duration-300 ${
          active ? "opacity-35" : "opacity-0 group-hover:opacity-20"
        }`}
      />
      {/* 头版顶条：3px 品牌渐变（设计规范 §3.2） */}
      <span aria-hidden="true" className="absolute inset-x-0 top-0 h-[3px] bg-gradient-brand" />
      <span className="brief-card-heading relative flex flex-wrap items-center gap-2">
        <span aria-hidden="true" className="relative grid size-7 shrink-0 place-items-center rounded-[9px] border border-brand/30 bg-brand/10 text-brand">
          <span className="absolute size-4 rounded-full border border-current/25" />
          <span className="size-1 rounded-full bg-current shadow-[0_0_8px_currentColor]" />
        </span>
        <span className={`text-[15px] font-semibold ${active ? "text-brand-ink" : "text-ink"}`}>
          每日情报速递
        </span>
        {personalizedFor && picks.length > 0 && (
          <span className="shrink-0 whitespace-nowrap rounded-chip border border-accent/30 bg-accent/8 px-1.5 py-px font-data text-[9px] uppercase tracking-[0.12em] text-accent">
            For You
          </span>
        )}
        {/* kicker：日期 + 条数（font-data 等宽数字） */}
        <span className="brief-card-date ml-auto shrink-0 font-data text-[11px] font-medium tracking-[0.08em] text-ink-3">
          {formatDate(run.report_date)}
          {overview.sections.length > 0 ? ` · ${overview.sections.length} 条主线` : ""}
        </span>
      </span>
      {visibleSections.length > 0 ? (
        <>
          {overview.lead && (
            <span className="relative mt-1.5 block truncate text-xs text-ink-3">{overview.lead}</span>
          )}
          <ul className="relative mt-2 space-y-1.5">
            {visibleSections.map((section, index) => (
              <li key={section.itemId ?? `${section.topicId ?? "section"}-${index}`} className="flex min-w-0 items-center gap-2">
                <span className="shrink-0 rounded-chip border border-line bg-surface-2/70 px-1.5 py-px font-data text-[9px] text-brand-ink">
                  {section.label ?? String(index + 1).padStart(2, "0")}
                </span>
                <span className="min-w-0 flex-1 truncate text-xs leading-5 text-ink-2">
                  {section.title ?? section.text}
                </span>
              </li>
            ))}
          </ul>
          {hiddenCount > 0 && (
            <span className="relative mt-1 block text-xs text-ink-3">
              还有 {hiddenCount} 条主线 · 点击查看完整速递
            </span>
          )}
        </>
      ) : (
        overview.lead && (
          <span className="relative mt-1.5 line-clamp-3 text-xs leading-5 text-ink-2">
            {overview.lead}
          </span>
        )
      )}
    </button>
  );
}
