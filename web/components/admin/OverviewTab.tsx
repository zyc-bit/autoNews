"use client";

// 概览分区：一屏回答「今天站点是什么状态」。
//
// 顺序是刻意的——KPI 给结论，漏斗解释日报是怎么被筛出来的，色带说明这条链路
// 最近有没有断过，趋势给出量级变化，热门条目落到具体内容。越往下越细。
//
// 图表约定见 Primitives.tsx 顶部：小图组各格独立纵轴、共用品牌单色，
// 量级差一到两个数量级的指标绝不共用双轴。

import type { AdminOverview, AdminUserSummary } from "@/lib/adminApi";
import type { AdminTab } from "@/lib/adminTabs";
import {
  activeUsersWithin,
  activitySeries,
  editionDayCells,
  joinCapped,
  lastDelta,
  likeRatio,
  newUsersWithin,
  personalCoverage,
  pipelineFunnel,
  runSeries,
  selectionRate,
  sourceRatio,
} from "@/lib/adminMetrics";
import {
  compactNumber,
  DateAxis,
  FunnelBars,
  formatPercent,
  HeatStrip,
  Legend,
  MiniColumns,
  Panel,
  SectionTitle,
  StatTile,
  type ColumnDatum,
} from "./Primitives";

/** 小图组共用的品牌单色：每格自己就是一个单系列图。 */
const SERIES = "var(--brand)";

/** 一格小图。axis 省略时用共享的 14 天日期轴。 */
type DayChart = {
  key: string;
  title: string;
  unit: string;
  axis?: string[];
  data: ColumnDatum[];
};

export default function OverviewTab({
  overview,
  users,
  onJump,
}: {
  overview: AdminOverview;
  users: AdminUserSummary[];
  onJump: (tab: AdminTab) => void;
}) {
  const { site, totals, activity, runs, topItems } = overview;
  const latest = site.latestRun;
  const labels = activity.map((day) => day.date);

  const editionSeries = activitySeries(activity, (day) => day.editionItems);
  const feedbackSeries = activitySeries(activity, (day) => day.feedback);
  const activeSeries = activitySeries(activity, (day) => day.activeUsers);
  const personalSeries = activitySeries(activity, (day) => day.personalEditions);
  const collectedSeries = runSeries(runs, (run) => run.recordsCollected);

  const ratio = sourceRatio(latest);
  const selection = selectionRate(latest);
  const likes = likeRatio(totals);
  const personal = personalCoverage(overview);
  const newUsers = newUsersWithin(users, 7);
  const active7d = activeUsersWithin(users, 24 * 7);

  // 14 天窗口的柱图共用日期轴，所以量级不同也能横向对读同一天。
  const dayCharts: DayChart[] = [
    {
      key: "items",
      title: "入选条目",
      unit: "条",
      data: activity.map((day) => ({
        label: day.date,
        value: day.editionItems,
        missing: !day.hasRun,
        tooltip: day.hasRun
          ? `${day.date}：${day.editionItems} 条`
          : `${day.date}：当天没有日报`,
      })),
    },
    {
      key: "feedback",
      title: "反馈次数",
      unit: "次",
      data: activity.map((day) => ({
        label: day.date,
        value: day.feedback,
        tooltip: `${day.date}：${day.feedback} 次反馈 · ${day.activeUsers} 位活跃用户`,
      })),
    },
    {
      key: "active",
      title: "当日活跃用户",
      unit: "人",
      data: activity.map((day) => ({
        label: day.date,
        value: day.activeUsers,
        tooltip: `${day.date}：${day.activeUsers} 人有互动`,
      })),
    },
    {
      key: "comments",
      title: "评论数",
      unit: "条",
      data: activity.map((day) => ({
        label: day.date,
        value: day.comments,
        tooltip: `${day.date}：${day.comments} 条评论`,
      })),
    },
    {
      key: "personal",
      title: "物化个人版",
      unit: "份",
      data: activity.map((day) => ({
        label: day.date,
        value: day.personalEditions,
        tooltip: `${day.date}：${day.personalEditions} 份（完整 ${day.completePersonalEditions} 份）`,
      })),
    },
    {
      key: "collected",
      title: `抓取量（近 ${runs.length} 期）`,
      unit: "条",
      axis: runs.map((run) => run.reportDate).reverse(),
      data: [...runs]
        .reverse()
        .map((run) => ({
          label: run.reportDate,
          value: run.recordsCollected ?? 0,
          tooltip: `${run.reportDate}：抓取 ${run.recordsCollected ?? 0} 条 → 入选 ${run.editionItems} 条`,
        })),
    },
  ];

  return (
    <div className="space-y-4">
      {/* KPI：前四个是运维口径，后四个是运营口径 */}
      <Panel className="card-holo">
        <SectionTitle
          kicker="Key Metrics"
          title="关键指标"
          aside={
            <span className="font-data text-[11px] text-ink-3">
              迷你趋势为近 {activity.length} 天 / {runs.length} 期
            </span>
          }
        />
        <div className="mt-4 grid grid-cols-2 gap-2.5 sm:grid-cols-4">
          <StatTile
            label="最新日报条目"
            value={latest ? String(latest.editionItems) : "—"}
            hint={latest?.reportDate ?? "尚无日报"}
            tone={
              site.freshness === "fresh"
                ? "brand"
                : site.freshness === "stale"
                  ? "warning"
                  : site.freshness === "missing"
                    ? "danger"
                    : "neutral"
            }
            sparkline={editionSeries}
            delta={
              lastDelta(editionSeries) === undefined
                ? undefined
                : { value: lastDelta(editionSeries) as number, label: "较前一天" }
            }
            onClick={() => onJump("pipeline")}
          />
          <StatTile
            label="信源成功率"
            value={formatPercent(ratio)}
            hint={
              latest?.sourcesTotal
                ? `${latest.sourcesOk ?? 0}/${latest.sourcesTotal} 个源有产出`
                : "无信源统计"
            }
            tone={ratio !== null && ratio < 0.8 ? "warning" : "neutral"}
            onClick={() => onJump("sources")}
          />
          <StatTile
            label="抓取量"
            value={compactNumber(latest?.recordsCollected)}
            hint={`累计入库 ${compactNumber(totals.items)} 条`}
            sparkline={collectedSeries}
            delta={
              lastDelta(collectedSeries) === undefined
                ? undefined
                : { value: lastDelta(collectedSeries) as number, label: "较上一期" }
            }
            onClick={() => onJump("pipeline")}
          />
          <StatTile
            label="入选转化率"
            value={selection === null ? "—" : formatPercent(selection, 1)}
            hint={
              latest
                ? `${latest.editionItems} / ${compactNumber(latest.recordsCollected)}`
                : undefined
            }
            onClick={() => onJump("pipeline")}
          />

          <StatTile
            label="注册用户"
            value={compactNumber(totals.users)}
            hint={newUsers > 0 ? `近 7 天新增 ${newUsers} 位` : "近 7 天无新增"}
            tone="brand"
            onClick={() => onJump("users")}
          />
          <StatTile
            label="7 天活跃用户"
            value={String(active7d)}
            hint={
              totals.users > 0
                ? `占注册用户 ${formatPercent(active7d / totals.users)}`
                : undefined
            }
            sparkline={activeSeries}
            onClick={() => onJump("users")}
          />
          <StatTile
            label="好评率"
            value={likes === null ? "—" : formatPercent(likes)}
            hint={`赞 ${totals.feedbackBySignal.like ?? 0} · 踩 ${
              totals.feedbackBySignal.dislike ?? 0
            } · 评论 ${totals.comments}`}
            tone={likes !== null && likes < 0.5 ? "warning" : "neutral"}
            sparkline={feedbackSeries}
            onClick={() => onJump("users")}
          />
          <StatTile
            label="个人版覆盖"
            value={personal.coverage === null ? "—" : formatPercent(personal.coverage)}
            hint={
              personal.materialized > 0
                ? `${personal.materialized} 份物化 · ${personal.complete} 份完整`
                : "当天未物化"
            }
            tone={
              personal.materialized > 0 && personal.complete < personal.materialized
                ? "warning"
                : "neutral"
            }
            sparkline={personalSeries}
            onClick={() => onJump("users")}
          />
        </div>
      </Panel>

      {/* 管线漏斗 + 日报连续性 */}
      <div className="grid gap-4 xl:grid-cols-2">
        <Panel>
          <SectionTitle
            kicker="Pipeline Funnel"
            title="最新一期管线漏斗"
            aside={
              <span className="font-data text-[11px] text-ink-3">
                {latest?.reportDate ?? "无"}
              </span>
            }
          />
          {latest ? (
            <>
              <FunnelBars stages={pipelineFunnel(latest)} />
              <p className="mt-3 text-[11px] leading-relaxed text-ink-3">
                右侧百分比是相对上一级的转化率。「—」表示该阶段没有记录，不代表结果为零。
              </p>
            </>
          ) : (
            <p className="mt-3 text-[12px] text-ink-3">还没有任何日报记录。</p>
          )}
        </Panel>

        <Panel>
          <SectionTitle
            kicker="Continuity"
            title={`近 ${activity.length} 天日报连续性`}
            aside={
              <Legend
                entries={[
                  { key: "ok", label: "正常", color: "var(--success)" },
                  { key: "degraded", label: "个人版不完整", color: "var(--gold)" },
                  { key: "missing", label: "缺日（空心）", color: "var(--danger)" },
                ]}
              />
            }
          />
          <HeatStrip cells={editionDayCells(activity)} />
          <DateAxis labels={labels} />
          <p className="mt-3 text-[11px] leading-relaxed text-ink-3">
            {site.missingDates.length === 0
              ? "窗口内每天都有日报。"
              : `缺 ${site.missingDates.length} 天：${joinCapped(site.missingDates, 6)}。`}
          </p>
          <div className="mt-3 grid grid-cols-3 gap-2.5">
            <StatTile label="日报期数" value={compactNumber(totals.runs)} />
            <StatTile label="日报条目累计" value={compactNumber(totals.editionItems)} />
            <StatTile label="个人版累计" value={compactNumber(totals.userEditions)} />
          </div>
        </Panel>
      </div>

      {/* 趋势小图组 */}
      <Panel>
        <SectionTitle
          kicker="Trends"
          title="活跃度与产出趋势"
          aside={<span className="font-data text-[11px] text-ink-3">各图独立纵轴</span>}
        />
        <div className="mt-2 grid gap-6 sm:grid-cols-2 xl:grid-cols-3">
          {dayCharts.map((chart) => (
            <div key={chart.key}>
              <div className="flex items-baseline justify-between gap-2">
                <span className="text-[12px] font-medium text-ink-2">{chart.title}</span>
                <span className="font-data text-[10px] tabular-nums text-ink-3">
                  峰值 {Math.max(...chart.data.map((datum) => datum.value), 0)}{" "}
                  {chart.unit}
                </span>
              </div>
              <MiniColumns data={chart.data} color={SERIES} />
              <DateAxis labels={chart.axis ?? labels} />
            </div>
          ))}
        </div>
        <p className="mt-4 text-[11px] leading-relaxed text-ink-3">
          柱底出现淡红短横表示当天没有生成日报。前五格是近 {activity.length} 天的日历日，
          末格是最近 {runs.length} 期日报（缺日不占格）。
        </p>
      </Panel>

      {/* 热门条目 */}
      <Panel>
        <SectionTitle
          kicker="Top Items"
          title="互动最多的条目"
          aside={
            <span className="font-data text-[11px] text-ink-3">
              赞 / 踩 / 收藏 / 评论 合计降序
            </span>
          }
        />
        {topItems.length === 0 ? (
          <p className="mt-3 text-[12px] text-ink-3">还没有任何互动。</p>
        ) : (
          <ul className="mt-4 grid gap-2.5 xl:grid-cols-2">
            {topItems.map((topItem) => (
              <li key={topItem.id} className="flex items-baseline gap-2">
                <span className="min-w-0 flex-1">
                  <a
                    href={topItem.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="block truncate text-[12px] text-ink-2 hover:text-brand-ink"
                    title={topItem.title}
                  >
                    {topItem.title}
                  </a>
                  <span className="font-data text-[10px] text-ink-3">
                    {topItem.source ?? "—"} · {topItem.reportDate ?? "—"}
                  </span>
                </span>
                <span className="shrink-0 font-data text-[11px] tabular-nums text-ink-3">
                  {topItem.likes > 0 ? (
                    <span className="text-success">{topItem.likes}👍 </span>
                  ) : null}
                  {topItem.dislikes > 0 ? (
                    <span className="text-danger">{topItem.dislikes}👎 </span>
                  ) : null}
                  {topItem.favorites > 0 ? `${topItem.favorites}★ ` : ""}
                  {topItem.comments > 0 ? `${topItem.comments}💬` : ""}
                </span>
              </li>
            ))}
          </ul>
        )}
      </Panel>
    </div>
  );
}
