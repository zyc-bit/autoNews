// 管理面板的派生指标。
//
// 全部是纯函数：输入是 /api/admin/* 原样下发的 DTO，输出是可以直接喂给图元的
// 数字与序列。放在组件外面有两个原因——面板有五个 tab 会重复用同一批派生量，
// 以及这些是唯一有真实逻辑（除零、缺日、缺阶段键）的地方，独立出来才好核对。
//
// 三条贯穿全文件的口径：
//   * runs 从后端来是 report_date 倒序（最新在前），画图前一律先 ascending()。
//   * 「没有记录」和「记录为 0」必须区分：前者返回 null（图上是「—」或断线），
//     后者是真实的 0。把缺失画成 0 会让读者以为管线掉到零。
//   * 比率一律在分母 > 0 时才计算，否则 null。

import type {
  AdminActivityDay,
  AdminOverview,
  AdminRun,
  AdminSourceHealth,
  AdminTotals,
  AdminUserSummary,
} from "./adminApi";
import type { FunnelStage, HeatCell } from "@/components/admin/Primitives";

const HOUR = 3_600_000;

/** runs 反转成时间正序（画图方向）。后端给的是最新在前。 */
export function ascending(runs: AdminRun[]): AdminRun[] {
  return [...runs].reverse();
}

/** 管线阶段计数：阶段键不存在时返回 null，而不是 0。 */
export function stageValue(run: AdminRun | null, key: string): number | null {
  const value = run?.stageStats?.[key];
  return typeof value === "number" ? value : null;
}

function ratio(numerator: number | null, denominator: number | null): number | null {
  if (numerator === null || denominator === null || denominator <= 0) return null;
  return numerator / denominator;
}

// ---------------------------------------------------------------------------
// 单期运行的派生量
// ---------------------------------------------------------------------------

/** 信源成功率 = 有产出的源 / 总源数。 */
export function sourceRatio(run: AdminRun | null): number | null {
  if (!run) return null;
  return ratio(run.sourcesOk, run.sourcesTotal);
}

/** 入选转化率 = 当期日报条目 / 抓取到的原始记录。 */
export function selectionRate(run: AdminRun | null): number | null {
  if (!run) return null;
  return ratio(run.editionItems, run.recordsCollected);
}

/** arXiv 占比是否超过当期配置的目标上限。 */
export function arxivOverTarget(run: AdminRun | null): boolean {
  return (
    !!run &&
    run.arxivRatio !== null &&
    run.maxArxivRatioTarget !== null &&
    run.arxivRatio > run.maxArxivRatioTarget
  );
}

/**
 * 管线漏斗的五级。
 *
 * 去重（clusters_merged）与 arXiv 回填不占一级：它们是在某一级内部做的增删，
 * 画成一级会让「漏斗每级都比上一级小」这个读法失效，所以挂成旁注。
 */
export function pipelineFunnel(run: AdminRun | null): FunnelStage[] {
  const merged = stageValue(run, "clusters_merged");
  const backfilled = stageValue(run, "arxiv_items_backfilled");
  const deepTarget = stageValue(run, "deep_dive_target");
  return [
    {
      key: "collected",
      label: "抓取",
      value: run?.recordsCollected ?? null,
      hint: run?.seenKeysLoaded ? `已去重历史键 ${run.seenKeysLoaded}` : undefined,
    },
    {
      key: "triage",
      label: "初筛",
      value: stageValue(run, "triage_scored"),
      hint: merged ? `聚类合并掉 ${merged} 条重复` : undefined,
    },
    {
      key: "analyzed",
      label: "分析",
      value: stageValue(run, "analyzed"),
      hint: (() => {
        const enriched = stageValue(run, "enriched");
        return enriched === null ? undefined : `正文补全 ${enriched} 条`;
      })(),
    },
    {
      key: "selected",
      label: "入选",
      value: run?.editionItems ?? null,
      hint: backfilled ? `arXiv 回填 ${backfilled} 条` : undefined,
    },
    {
      key: "deep",
      label: "深读",
      value: stageValue(run, "deep_dives"),
      hint: deepTarget === null ? undefined : `目标 ${deepTarget} 条`,
    },
  ];
}

/** 单期的核查结果，用于「有没有稿子没过审」。 */
export function reviewCounts(run: AdminRun | null): {
  passed: number;
  revised: number;
  failed: number;
} {
  return {
    passed: stageValue(run, "reviews_passed") ?? 0,
    revised: stageValue(run, "reviews_revised") ?? 0,
    failed: stageValue(run, "reviews_failed") ?? 0,
  };
}

// ---------------------------------------------------------------------------
// 序列（sparkline / 折线 / 柱）
// ---------------------------------------------------------------------------

/** 从时间正序的 runs 里取一列数字，缺失记 0（sparkline 只看形状）。 */
export function runSeries(
  runs: AdminRun[],
  pick: (run: AdminRun) => number | null,
): number[] {
  return ascending(runs).map((run) => pick(run) ?? 0);
}

/** 从 activity 取一列数字。 */
export function activitySeries(
  activity: AdminActivityDay[],
  pick: (day: AdminActivityDay) => number,
): number[] {
  return activity.map(pick);
}

/** 末值相对前一个值的差；不足两点时为 undefined（不显示环比）。 */
export function lastDelta(series: number[]): number | undefined {
  if (series.length < 2) return undefined;
  return series[series.length - 1] - series[series.length - 2];
}

/** 逐日日报状态色带：有日报 / 缺日 / 有日报但个人版不完整。 */
export function editionDayCells(activity: AdminActivityDay[]): HeatCell[] {
  return activity.map((day) => {
    if (!day.hasRun) {
      return {
        key: day.date,
        tone: "danger" as const,
        filled: false,
        tooltip: `${day.date}：没有日报`,
      };
    }
    const degraded =
      day.personalEditions > 0 && day.completePersonalEditions < day.personalEditions;
    return {
      key: day.date,
      tone: degraded ? ("warning" as const) : ("success" as const),
      filled: true,
      tooltip: degraded
        ? `${day.date}：${day.editionItems} 条 · 个人版 ${day.completePersonalEditions}/${day.personalEditions} 完整`
        : `${day.date}：${day.editionItems} 条`,
    };
  });
}

// ---------------------------------------------------------------------------
// 全站汇总与用户
// ---------------------------------------------------------------------------

/** 好评率 = 赞 /（赞 + 踩）。只有赞踩都没有时才是 null。 */
export function likeRatio(totals: AdminTotals): number | null {
  const likes = totals.feedbackBySignal.like ?? 0;
  const dislikes = totals.feedbackBySignal.dislike ?? 0;
  return ratio(likes, likes + dislikes);
}

/** 近 `days` 天注册的用户数。 */
export function newUsersWithin(users: AdminUserSummary[], days: number): number {
  const cutoff = Date.now() - days * 24 * HOUR;
  return users.filter((user) => {
    const created = new Date(user.createdAt).getTime();
    return !Number.isNaN(created) && created >= cutoff;
  }).length;
}

/**
 * 近 `hours` 小时内有过互动的用户数。
 *
 * 用 users[].lastActiveAgeHours 而不是把 activity[].activeUsers 逐日相加：
 * 后者是每天各自去重的计数，跨天相加会把同一个人算多次。
 */
export function activeUsersWithin(users: AdminUserSummary[], hours: number): number {
  return users.filter(
    (user) => user.lastActiveAgeHours !== null && user.lastActiveAgeHours <= hours,
  ).length;
}

/** 已生成 LLM 画像的用户占比。 */
export function profileCoverage(users: AdminUserSummary[]): number | null {
  return ratio(users.filter((user) => user.hasProfile).length, users.length);
}

export type Bucket = { key: string; label: string; count: number };

/** 活跃度分桶（横轴有序，所以画柱图而不是分类色）。 */
export function activityBuckets(users: AdminUserSummary[]): Bucket[] {
  const buckets: Bucket[] = [
    { key: "day", label: "<24h", count: 0 },
    { key: "week", label: "1–7d", count: 0 },
    { key: "month", label: "7–30d", count: 0 },
    { key: "cold", label: ">30d", count: 0 },
    { key: "never", label: "从未", count: 0 },
  ];
  for (const user of users) {
    const age = user.lastActiveAgeHours;
    if (age === null) buckets[4].count += 1;
    else if (age <= 24) buckets[0].count += 1;
    else if (age <= 24 * 7) buckets[1].count += 1;
    else if (age <= 24 * 30) buckets[2].count += 1;
    else buckets[3].count += 1;
  }
  return buckets;
}

/** 订阅量（订阅源 + 保存检索）分桶。 */
export function subscriptionBuckets(users: AdminUserSummary[]): Bucket[] {
  const buckets: Bucket[] = [
    { key: "0", label: "0 项", count: 0 },
    { key: "1-2", label: "1–2 项", count: 0 },
    { key: "3-5", label: "3–5 项", count: 0 },
    { key: "6+", label: "≥6 项", count: 0 },
  ];
  for (const user of users) {
    const total = user.sourceCount + user.interestCount;
    if (total === 0) buckets[0].count += 1;
    else if (total <= 2) buckets[1].count += 1;
    else if (total <= 5) buckets[2].count += 1;
    else buckets[3].count += 1;
  }
  return buckets;
}

/** Wilson 下界分桶：低分区间越厚，说明越多信源口碑可疑。 */
export function wilsonBuckets(health: AdminSourceHealth[]): Bucket[] {
  const buckets: Bucket[] = [
    { key: "bad", label: "<0.4", count: 0 },
    { key: "weak", label: "0.4–0.6", count: 0 },
    { key: "ok", label: "0.6–0.75", count: 0 },
    { key: "good", label: "≥0.75", count: 0 },
  ];
  for (const entry of health) {
    if (entry.wilsonLower < 0.4) buckets[0].count += 1;
    else if (entry.wilsonLower < 0.6) buckets[1].count += 1;
    else if (entry.wilsonLower < 0.75) buckets[2].count += 1;
    else buckets[3].count += 1;
  }
  return buckets;
}

// ---------------------------------------------------------------------------
// 跨期聚合
// ---------------------------------------------------------------------------

export type FailedSource = { source: string; count: number; lastDate: string };

/** 近若干期里抓取失败的信源出现频次，降序。反复失败的排在最前。 */
export function failedSourceTally(runs: AdminRun[]): FailedSource[] {
  const tally = new Map<string, FailedSource>();
  for (const run of runs) {
    for (const source of run.sourcesFailed) {
      const entry = tally.get(source);
      if (entry) {
        entry.count += 1;
        // 取最大日期而不是依赖遍历顺序，这样传倒序或正序的 runs 结果都一样。
        if (run.reportDate > entry.lastDate) entry.lastDate = run.reportDate;
      } else {
        tally.set(source, { source, count: 1, lastDate: run.reportDate });
      }
    }
  }
  return [...tally.values()].sort(
    (a, b) => b.count - a.count || b.lastDate.localeCompare(a.lastDate),
  );
}

/** 各 provider 的抓取量，降序。 */
export function providerTally(run: AdminRun | null): { provider: string; count: number }[] {
  if (!run) return [];
  return Object.entries(run.recordsByType)
    .map(([provider, count]) => ({ provider, count }))
    .sort((a, b) => b.count - a.count);
}

/**
 * 名单拼接，超过 limit 条就折成计数。
 *
 * 空库时「近 14 天缺 14 期」会把 14 个日期全列出来，在 300px 侧栏里能撑成八行，
 * 把整张卡挤走——名单的作用是提示，不是台账。
 */
export function joinCapped(names: string[], limit = 3, unit = "项"): string {
  if (names.length <= limit) return names.join("、");
  return `${names.slice(0, limit).join("、")} 等 ${names.length} ${unit}`;
}

/** 近 14 天日报完备率（有日报的天数 / 窗口天数）。 */
export function editionCompleteness(activity: AdminActivityDay[]): number | null {
  return ratio(activity.filter((day) => day.hasRun).length, activity.length);
}

/** 最新一天的个人版覆盖：当天物化份数 / 注册用户数。 */
export function personalCoverage(overview: AdminOverview): {
  coverage: number | null;
  materialized: number;
  complete: number;
} {
  const latest = overview.activity[overview.activity.length - 1];
  const materialized = latest?.personalEditions ?? 0;
  return {
    coverage: ratio(materialized, overview.totals.users),
    materialized,
    complete: latest?.completePersonalEditions ?? 0,
  };
}
