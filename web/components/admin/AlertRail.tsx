"use client";

// 左栏：告警中心 + 系统健康。
//
// 这一栏在五个 tab 之间常驻，是面板的「第一眼」——运营者打开 /admin 不需要先
// 决定看哪个分区，异常会自己找上来。告警条目点击后切到能下钻的那个 tab。
//
// 告警的判定逻辑全在 lib/adminAlerts.ts，这里只负责呈现。

import { motion, useReducedMotion } from "framer-motion";
import type { AdminAlert, AlertSeverity } from "@/lib/admin/adminAlerts";
import type { AdminOverview } from "@/lib/admin/adminApi";
import type { AdminTab } from "@/lib/admin/adminTabs";
import { editionCompleteness, joinCapped, sourceRatio } from "@/lib/admin/adminMetrics";
import { formatDateTime, relativeTime } from "@/lib/shared/format";
import {
  Dial,
  RailCard,
  RailTitle,
  StatusBadge,
  formatBytes,
} from "./Primitives";

const FOCUS_RING =
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand";

/** 严重度 → 语气 + 字形。字形是必需的：颜色不能单独承载「有多严重」。 */
const SEVERITY: Record<
  AlertSeverity,
  { tone: "danger" | "warning" | "neutral"; glyph: string; label: string; text: string }
> = {
  critical: { tone: "danger", glyph: "■", label: "严重", text: "text-danger" },
  warning: { tone: "warning", glyph: "▲", label: "警告", text: "text-gold" },
  info: { tone: "neutral", glyph: "○", label: "提示", text: "text-ink-3" },
};

const FRESHNESS: Record<
  AdminOverview["site"]["freshness"],
  { tone: "success" | "warning" | "danger" | "neutral"; label: string }
> = {
  fresh: { tone: "success", label: "日报正常" },
  stale: { tone: "warning", label: "日报滞后" },
  missing: { tone: "danger", label: "日报缺失" },
  none: { tone: "neutral", label: "尚无日报" },
};

function AlertRow({
  alert,
  index,
  onJump,
}: {
  alert: AdminAlert;
  index: number;
  onJump: (tab: AdminTab) => void;
}) {
  const reduce = useReducedMotion();
  const style = SEVERITY[alert.severity];
  const body = (
    <>
      <span className="flex items-baseline gap-1.5">
        <span aria-hidden="true" className={`text-[9px] leading-4 ${style.text}`}>
          {style.glyph}
        </span>
        <span className="sr-only">{style.label}：</span>
        <span className="min-w-0 flex-1 text-[12px] font-medium leading-snug text-ink-2">
          {alert.title}
        </span>
      </span>
      <span className="mt-0.5 block pl-3.5 text-[11px] leading-relaxed text-ink-3">
        {alert.detail}
      </span>
    </>
  );

  return (
    <motion.li
      initial={reduce ? false : { opacity: 0, x: -6 }}
      animate={{ opacity: 1, x: 0 }}
      transition={{ duration: 0.3, delay: 0.03 * index, ease: [0.16, 1, 0.3, 1] }}
      className={`rounded-lg border px-2.5 py-2 ${
        alert.severity === "critical"
          ? "border-danger/35 bg-danger/[0.06]"
          : alert.severity === "warning"
            ? "border-gold/30 bg-gold/[0.05]"
            : "border-line-2/50 bg-surface-2/30"
      }`}
    >
      {alert.tab ? (
        <button
          type="button"
          onClick={() => onJump(alert.tab as AdminTab)}
          className={`block w-full text-left ${FOCUS_RING}`}
          title="跳到对应分区"
        >
          {body}
        </button>
      ) : (
        body
      )}
    </motion.li>
  );
}

export default function AlertRail({
  overview,
  alerts,
  onJump,
}: {
  overview: AdminOverview;
  alerts: AdminAlert[];
  onJump: (tab: AdminTab) => void;
}) {
  const { site, activity, totals } = overview;
  const freshness = FRESHNESS[site.freshness];
  const latest = site.latestRun;
  const ratio = sourceRatio(latest);
  const completeness = editionCompleteness(activity);

  return (
    <div className="space-y-3">
      <RailCard
        className={
          alerts.some((alert) => alert.severity === "critical")
            ? "border-danger/40"
            : undefined
        }
      >
        <RailTitle
          title="告警中心"
          aside={
            alerts.length === 0 ? (
              <StatusBadge tone="success">正常</StatusBadge>
            ) : (
              <span className="font-data text-[11px] text-ink-3">{alerts.length} 条</span>
            )
          }
        />
        {alerts.length === 0 ? (
          <p className="mt-2.5 text-[11px] leading-relaxed text-ink-3">
            没有检测到异常：日报新鲜、信源与落库都正常、也没有待处理的请求。
          </p>
        ) : (
          <ul className="mt-2.5 space-y-1.5">
            {alerts.map((alert, index) => (
              <AlertRow
                key={alert.id}
                alert={alert}
                index={index}
                onJump={onJump}
              />
            ))}
          </ul>
        )}
      </RailCard>

      <RailCard>
        <RailTitle
          title="系统健康"
          aside={<StatusBadge tone={freshness.tone}>{freshness.label}</StatusBadge>}
        />

        <div className="mt-3 space-y-3">
          <Dial
            ratio={ratio}
            tone={
              ratio === null
                ? "brand"
                : ratio < 0.5
                  ? "danger"
                  : ratio < 0.8
                    ? "warning"
                    : "success"
            }
            caption="信源成功率"
            detail={
              latest?.sourcesTotal
                ? `${latest.sourcesOk ?? 0}/${latest.sourcesTotal} 个源有产出`
                : "最新一期没有信源统计"
            }
          />
          <Dial
            ratio={completeness}
            tone={
              completeness === null
                ? "brand"
                : completeness < 0.8
                  ? "warning"
                  : "brand"
            }
            caption={`近 ${activity.length} 天日报完备率`}
            detail={
              site.missingDates.length > 0
                ? `缺 ${site.missingDates.length} 天：${joinCapped(site.missingDates)}`
                : "窗口内每天都有日报"
            }
          />
        </div>

        <dl className="mt-3.5 space-y-1.5 border-t border-line-2/50 pt-3">
          <Row
            label="最新日报"
            value={latest ? `${latest.reportDate} · ${latest.editionItems} 条` : "无"}
            hint={
              site.latestRunAgeHours === null
                ? undefined
                : `${site.latestRunAgeHours.toFixed(1)}h 前`
            }
          />
          <Row
            label="业务库"
            value={formatBytes(site.database.sizeBytes)}
            hint={
              site.databaseWal.present
                ? `WAL ${formatBytes(site.databaseWal.sizeBytes)}`
                : "无 WAL"
            }
          />
          {/* 头像占用：每人至多一张，上限 = 用户数 × 256 KB */}
          <Row
            label="头像占用"
            value={formatBytes(totals.avatarBytes)}
            hint={`${totals.avatars}/${totals.users} 人已设置`}
          />
          <Row
            label="前端产物"
            value={site.staticBuild.present ? formatBytes(site.staticBuild.sizeBytes) : "缺失"}
            hint={
              site.staticBuild.modifiedAt
                ? relativeTime(site.staticBuild.modifiedAt)
                : undefined
            }
            tone={site.staticBuild.present ? undefined : "danger"}
          />
          <Row label="服务器时间" value={formatDateTime(site.serverTime)} hint="UTC+8 显示" />
        </dl>
      </RailCard>
    </div>
  );
}

/** 侧栏的键值行：左标签、右值 + 更浅的脚注。 */
function Row({
  label,
  value,
  hint,
  tone,
}: {
  label: string;
  value: string;
  hint?: string;
  tone?: "danger";
}) {
  return (
    <div className="flex items-baseline justify-between gap-2">
      <dt className="shrink-0 text-[11px] text-ink-3">{label}</dt>
      <dd className="min-w-0 text-right">
        <span
          className={`font-data text-[11px] tabular-nums ${
            tone === "danger" ? "text-danger" : "text-ink-2"
          }`}
        >
          {value}
        </span>
        {hint ? (
          <span className="ml-1.5 font-data text-[10px] text-ink-3">{hint}</span>
        ) : null}
      </dd>
    </div>
  );
}
