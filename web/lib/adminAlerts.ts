// 告警派生：把 /api/admin/overview 的一堆字段翻译成「现在有什么不对」。
//
// 面板改成仪表盘之前，这些判断散落在各个卡片的角落（新鲜度徽标在站点状态里、
// 失败信源要展开运行历史才看得到、同步失败只在展开的详情里），运营者得逐块扫。
// 这里把它们收成一条按严重度排序的清单放进左栏常驻。
//
// 全是纯函数，没有 React、没有取数：输入 overview + 用户列表，输出可渲染的清单。
// 所以新增一条规则只要在这里加一个 push，不用碰组件。
//
// 分级口径：
//   critical = 站点当下就是坏的（今天没日报、前端产物没了、落库/同步失败）
//   warning  = 还能用但明显退化，需要今天看一眼
//   info     = 有待办或有新情况，不代表故障

import type { AdminOverview, AdminUserSummary } from "./adminApi";
import type { AdminTab } from "./adminTabs";
import { arxivOverTarget, joinCapped, reviewCounts, sourceRatio } from "./adminMetrics";

export type AlertSeverity = "critical" | "warning" | "info";

export type AdminAlert = {
  id: string;
  severity: AlertSeverity;
  title: string;
  detail: string;
  /** 点击后跳到哪个 tab；不填表示这条没有对应的下钻位置。 */
  tab?: AdminTab;
};

const SEVERITY_ORDER: Record<AlertSeverity, number> = {
  critical: 0,
  warning: 1,
  info: 2,
};

/** 同步字段名 → 中文标签，用于「哪一路同步失败了」。 */
const SYNC_LABELS: Record<string, string> = {
  localdb: "落库",
  larkWiki: "飞书 Wiki",
  larkBase: "飞书 Base",
};

/**
 * 失败信源、缺日等名单在告警里只列前几个，剩下的折成计数——完整名单在对应 tab。
 * 复用 adminMetrics.joinCapped，两边的截断口径保持一致。
 */
const summarize = (names: string[]): string => joinCapped(names, 3, "个");

export function buildAlerts(
  overview: AdminOverview,
  users: AdminUserSummary[],
): AdminAlert[] {
  const alerts: AdminAlert[] = [];
  const { site, totals, activity, runs, pendingSourceRequests } = overview;
  const latest = site.latestRun;
  const age =
    site.latestRunAgeHours === null ? "" : `已 ${site.latestRunAgeHours.toFixed(1)} 小时`;

  // ---- 日报新鲜度 ----
  if (site.freshness === "missing") {
    alerts.push({
      id: "freshness-missing",
      severity: "critical",
      title: "日报缺失",
      detail: `最新一期是 ${latest?.reportDate ?? "无"}，距今${age || "过久"}，管线可能已经停了。`,
      tab: "pipeline",
    });
  } else if (site.freshness === "stale") {
    alerts.push({
      id: "freshness-stale",
      severity: "warning",
      title: "日报滞后",
      detail: `最新一期 ${latest?.reportDate ?? "无"}，${age}没有新日报。`,
      tab: "pipeline",
    });
  } else if (site.freshness === "none") {
    alerts.push({
      id: "freshness-none",
      severity: "warning",
      title: "尚无日报",
      detail: "库里还没有任何一期日报，管线可能从未成功跑完过。",
      tab: "pipeline",
    });
  }

  // ---- 前端静态产物 ----
  if (!site.staticBuild.present) {
    alerts.push({
      id: "static-missing",
      severity: "critical",
      title: "前端产物缺失",
      detail: `${site.staticBuild.path} 不存在，访客拿不到页面。需要重新 npm run build。`,
      tab: "config",
    });
  }

  // ---- 落库与外部同步 ----
  const syncErrors = Object.entries(latest?.errors ?? {});
  if (syncErrors.length > 0) {
    alerts.push({
      id: "sync-failed",
      severity: "critical",
      title: "同步失败",
      detail: syncErrors
        .map(([key, message]) => `${SYNC_LABELS[key] ?? key}：${message}`)
        .join("；"),
      tab: "pipeline",
    });
  }

  // ---- 信源成功率 ----
  const ratio = sourceRatio(latest);
  if (ratio !== null && ratio < 0.5) {
    alerts.push({
      id: "sources-critical",
      severity: "critical",
      title: "信源大面积失败",
      detail: `最新一期只有 ${latest?.sourcesOk ?? 0}/${latest?.sourcesTotal ?? 0} 个源有产出（${(
        ratio * 100
      ).toFixed(0)}%）。`,
      tab: "sources",
    });
  } else if (ratio !== null && ratio < 0.8) {
    alerts.push({
      id: "sources-warning",
      severity: "warning",
      title: "信源成功率偏低",
      detail: `最新一期 ${latest?.sourcesOk ?? 0}/${latest?.sourcesTotal ?? 0} 个源有产出（${(
        ratio * 100
      ).toFixed(0)}%）。`,
      tab: "sources",
    });
  }
  if (latest && latest.sourcesFailed.length > 0) {
    alerts.push({
      id: "sources-failed",
      severity: "warning",
      title: `${latest.sourcesFailed.length} 个信源抓取失败`,
      detail: summarize(latest.sourcesFailed),
      tab: "sources",
    });
  }

  // ---- 日报本身的产出质量 ----
  if (latest && latest.editionItems === 0) {
    alerts.push({
      id: "edition-empty",
      severity: "critical",
      title: "最新日报没有条目",
      detail: `${latest.reportDate} 的日报入选 0 条，等于当天没有内容可读。`,
      tab: "pipeline",
    });
  } else if (latest && (latest.markdownLength === 0 || latest.briefLength === 0)) {
    alerts.push({
      id: "edition-body-empty",
      severity: "warning",
      title: "日报正文或导读为空",
      detail: `${latest.reportDate}：正文 ${latest.markdownLength} 字、导读 ${latest.briefLength} 字。`,
      tab: "pipeline",
    });
  }

  if (arxivOverTarget(latest)) {
    alerts.push({
      id: "arxiv-over",
      severity: "warning",
      title: "arXiv 占比超标",
      detail: `最新一期 ${((latest?.arxivRatio ?? 0) * 100).toFixed(1)}%，目标上限 ${(
        (latest?.maxArxivRatioTarget ?? 0) * 100
      ).toFixed(0)}%。`,
      tab: "pipeline",
    });
  }

  const reviews = reviewCounts(latest);
  if (reviews.failed > 0) {
    alerts.push({
      id: "reviews-failed",
      severity: "warning",
      title: `${reviews.failed} 条稿件核查未通过`,
      detail: `最新一期通过 ${reviews.passed} 条、修订 ${reviews.revised} 条、失败 ${reviews.failed} 条。`,
      tab: "pipeline",
    });
  }

  // ---- 缺日 ----
  if (site.missingDates.length > 0) {
    alerts.push({
      id: "missing-dates",
      severity: "warning",
      title: `近 ${activity.length} 天缺 ${site.missingDates.length} 期日报`,
      detail: summarize(site.missingDates),
      tab: "pipeline",
    });
  }

  // ---- 个人版物化 ----
  const today = activity[activity.length - 1];
  if (
    today?.personalEditions &&
    today.completePersonalEditions < today.personalEditions
  ) {
    alerts.push({
      id: "personal-degraded",
      severity: "warning",
      title: "个人版存在兼容模式",
      detail: `${today.date}：物化 ${today.personalEditions} 份，其中只有 ${today.completePersonalEditions} 份是完整版。`,
      tab: "users",
    });
  }
  if (totals.users > 0 && today?.hasRun && today.personalEditions === 0) {
    alerts.push({
      id: "personal-none",
      severity: "warning",
      title: "当天没有物化任何个人版",
      detail: `${today.date} 有日报，但 ${totals.users} 位用户一份个人版都没生成。`,
      tab: "users",
    });
  }

  // ---- 待办 ----
  if (pendingSourceRequests.length >= 5) {
    alerts.push({
      id: "requests-backlog",
      severity: "warning",
      title: `${pendingSourceRequests.length} 条信息源请求积压`,
      detail: `最早一条来自 ${pendingSourceRequests[pendingSourceRequests.length - 1]?.createdAt.slice(0, 10) ?? "—"}。`,
      tab: "users",
    });
  } else if (pendingSourceRequests.length > 0) {
    alerts.push({
      id: "requests-pending",
      severity: "info",
      title: `${pendingSourceRequests.length} 条信息源请求待处理`,
      detail: summarize(pendingSourceRequests.map((entry) => entry.name)),
      tab: "users",
    });
  }

  if (latest && latest.riskFlagCount > 0) {
    alerts.push({
      id: "risk-flags",
      severity: "info",
      title: `${latest.riskFlagCount} 条风险标记`,
      detail: "最新一期有条目被打上风险标记，可在运行历史里核对。",
      tab: "pipeline",
    });
  }

  // 面板没建模的新元数据键：提醒的是「面板落后于管线」，不是站点故障。
  const extraKeys = latest?.extraKeys ?? [];
  if (extraKeys.length > 0) {
    alerts.push({
      id: "extra-keys",
      severity: "info",
      title: "管线有面板未建模的元数据",
      detail: `新键：${summarize(extraKeys)}。面板不会展示它们，值得补一版。`,
      tab: "pipeline",
    });
  }

  if (users.length > 0 && runs.length > 0) {
    const dormant = users.filter(
      (user) => user.lastActiveAgeHours === null || user.lastActiveAgeHours > 24 * 30,
    ).length;
    if (dormant === users.length) {
      alerts.push({
        id: "all-dormant",
        severity: "info",
        title: "全部用户已 30 天无互动",
        detail: `${users.length} 位注册用户近 30 天都没有任何反馈或点击。`,
        tab: "users",
      });
    }
  }

  return alerts.sort(
    (a, b) => SEVERITY_ORDER[a.severity] - SEVERITY_ORDER[b.severity],
  );
}

/** 各级告警条数，用于顶栏/侧栏的计数徽标。 */
export function countBySeverity(alerts: AdminAlert[]): Record<AlertSeverity, number> {
  return alerts.reduce(
    (counts, alert) => {
      counts[alert.severity] += 1;
      return counts;
    },
    { critical: 0, warning: 0, info: 0 } as Record<AlertSeverity, number>,
  );
}
