"use client";

// 管线分区：日报是怎么产出来的，以及最近哪几期不正常。
//
// 这一栏的读法是「先看 30 期趋势里哪一天塌了 → 在运行历史里点开那一期看细节」。
// 所以趋势图和表格用的是同一批 runs，日期能直接对上。
//
// 比率（arXiv 占比、信源成功率）画折线而不是柱：柱子会暗示它是可累加的计数。
// 计数（抓取量、入选、深读）画柱。arXiv 那格带一条虚线目标位——虚线在本项目
// 里专属于「阈值」，网格线一律实线。

import { useState, type ReactNode } from "react";
import type { AdminRun } from "@/lib/adminApi";
import {
  arxivOverTarget,
  ascending,
  pipelineFunnel,
  providerTally,
  sourceRatio,
  stageValue,
} from "@/lib/adminMetrics";
import {
  BucketBars,
  compactNumber,
  DateAxis,
  FunnelBars,
  formatPercent,
  Meter,
  MiniColumns,
  Panel,
  SectionTitle,
  StatusBadge,
  TableScroll,
  Td,
  Th,
  TrendLine,
  type ColumnDatum,
  type TrendPoint,
} from "./Primitives";

const FOCUS_RING =
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand";
const SERIES = "var(--brand)";

/** 同步状态 → 状态徽标语气。 */
function syncTone(value: string | null): "success" | "warning" | "danger" | "neutral" {
  if (value === "synced") return "success";
  if (value === "skipped") return "warning";
  if (value === "failed") return "danger";
  return "neutral";
}

/** 阶段计数明细的展示顺序：按管线实际执行顺序，而不是字母序。 */
const STAGE_ORDER: { key: string; label: string }[] = [
  { key: "triage_scored", label: "初筛评分" },
  { key: "clusters_merged", label: "聚类合并" },
  { key: "arxiv_items_selected", label: "arXiv 入选" },
  { key: "arxiv_items_backfilled", label: "arXiv 回填" },
  { key: "enriched", label: "正文补全" },
  { key: "analyzed", label: "分析完成" },
  { key: "titles_backfilled", label: "标题回填" },
  { key: "deep_dive_target", label: "深读目标" },
  { key: "deep_dives", label: "深读完成" },
  { key: "reviews_passed", label: "核查通过" },
  { key: "reviews_revised", label: "核查修订" },
  { key: "reviews_failed", label: "核查失败" },
];

export default function PipelineTab({ runs }: { runs: AdminRun[] }) {
  const [expanded, setExpanded] = useState<string | null>(null);
  const ordered = ascending(runs);
  const labels = ordered.map((run) => run.reportDate);
  const latest = runs[0] ?? null;
  // 目标上限先落成局部量：直接写 latest?.maxArxivRatioTarget 无法把 latest 本身收窄。
  const arxivTarget = latest?.maxArxivRatioTarget ?? null;

  const columns = (
    pick: (run: AdminRun) => number | null,
    describe: (run: AdminRun) => string,
  ): ColumnDatum[] =>
    ordered.map((run) => ({
      label: run.reportDate,
      value: pick(run) ?? 0,
      tooltip: describe(run),
    }));

  const lines = (
    pick: (run: AdminRun) => number | null,
    describe: (run: AdminRun) => string,
  ): TrendPoint[] =>
    ordered.map((run) => ({
      label: run.reportDate,
      value: pick(run),
      tooltip: describe(run),
    }));

  /** 柱图右上角的量级说明。和概览一致写成「峰值 N 单位」，光写单位读不出量级。 */
  const peak = (data: ColumnDatum[], unit: string) =>
    `峰值 ${Math.max(...data.map((datum) => datum.value), 0)} ${unit}`;

  const collected = columns(
    (run) => run.recordsCollected,
    (run) =>
      `${run.reportDate}：抓取 ${run.recordsCollected ?? 0} 条 · 历史键 ${
        run.seenKeysLoaded ?? 0
      }`,
  );
  const selected = columns(
    (run) => run.editionItems,
    (run) =>
      `${run.reportDate}：入选 ${run.editionItems} 条 · 初筛通过 ${
        run.itemsSelected ?? "—"
      }`,
  );
  const deepDives = columns(
    (run) => stageValue(run, "deep_dives"),
    (run) =>
      `${run.reportDate}：深读 ${stageValue(run, "deep_dives") ?? "—"} 篇 · 目标 ${
        stageValue(run, "deep_dive_target") ?? "—"
      } 篇`,
  );
  const rework = columns(
    (run) =>
      (stageValue(run, "reviews_revised") ?? 0) +
      (stageValue(run, "reviews_failed") ?? 0),
    (run) =>
      `${run.reportDate}：通过 ${stageValue(run, "reviews_passed") ?? 0} · 修订 ${
        stageValue(run, "reviews_revised") ?? 0
      } · 失败 ${stageValue(run, "reviews_failed") ?? 0}`,
  );

  return (
    <div className="space-y-4">
      {/* 30 期趋势 */}
      <Panel>
        <SectionTitle
          kicker={`Pipeline · ${runs.length} Runs`}
          title="管线趋势"
          aside={<span className="font-data text-[11px] text-ink-3">各图独立纵轴</span>}
        />
        {runs.length === 0 ? (
          <p className="mt-3 text-[12px] text-ink-3">还没有任何日报记录。</p>
        ) : (
          <div className="mt-2 grid gap-6 sm:grid-cols-2 xl:grid-cols-3">
            <Facet title="抓取量" note={peak(collected, "条")} labels={labels}>
              <MiniColumns color={SERIES} data={collected} />
            </Facet>

            <Facet title="入选条目" note={peak(selected, "条")} labels={labels}>
              <MiniColumns color={SERIES} data={selected} />
            </Facet>

            <Facet title="深读篇数" note={peak(deepDives, "篇")} labels={labels}>
              <MiniColumns color={SERIES} data={deepDives} />
            </Facet>

            <Facet
              title="arXiv 占比"
              note={
                arxivTarget === null ? "无上限配置" : `上限 ${formatPercent(arxivTarget)}`
              }
              labels={labels}
            >
              <TrendLine
                points={lines(
                  (run) => run.arxivRatio,
                  (run) =>
                    `${run.reportDate}：arXiv ${formatPercent(run.arxivRatio, 1)}${
                      arxivOverTarget(run) ? "（超标）" : ""
                    }`,
                )}
                threshold={
                  arxivTarget === null ? null : { value: arxivTarget, label: "上限" }
                }
                formatValue={(value) => formatPercent(value, 1)}
              />
            </Facet>

            <Facet title="信源成功率" note="有产出的源占比" labels={labels}>
              <TrendLine
                points={lines(
                  (run) => sourceRatio(run),
                  (run) =>
                    `${run.reportDate}：${run.sourcesOk ?? 0}/${run.sourcesTotal ?? 0} 个源有产出`,
                )}
                max={1}
                formatValue={(value) => formatPercent(value)}
              />
            </Facet>

            <Facet
              title="需要返工的稿件"
              note={`修订 + 失败 · ${peak(rework, "条")}`}
              labels={labels}
            >
              <MiniColumns color={SERIES} data={rework} />
            </Facet>
          </div>
        )}
      </Panel>

      {/* 最新一期的漏斗 + provider 分布 + 阶段计数 */}
      <div className="grid gap-4 xl:grid-cols-3">
        <Panel>
          <SectionTitle
            kicker="Funnel"
            title="最新一期漏斗"
            aside={
              <span className="font-data text-[11px] text-ink-3">
                {latest?.reportDate ?? "无"}
              </span>
            }
          />
          {latest ? (
            <FunnelBars stages={pipelineFunnel(latest)} />
          ) : (
            <p className="mt-3 text-[12px] text-ink-3">还没有任何日报记录。</p>
          )}
        </Panel>

        <Panel>
          <SectionTitle
            kicker="Providers"
            title="各 provider 抓取量"
            aside={
              <span className="font-data text-[11px] text-ink-3">
                {latest?.reportDate ?? "无"}
              </span>
            }
          />
          <BucketBars
            items={providerTally(latest).map((entry) => ({
              key: entry.provider,
              label: entry.provider,
              value: entry.count,
            }))}
            labelClassName="w-24"
            emptyText="最新一期没有 provider 明细。"
          />
        </Panel>

        <Panel>
          <SectionTitle
            kicker="Stages"
            title="阶段计数明细"
            aside={
              <span className="font-data text-[11px] text-ink-3">
                「—」= 该阶段无记录
              </span>
            }
          />
          <dl className="mt-3.5 grid grid-cols-2 gap-x-4 gap-y-1">
            {STAGE_ORDER.map((stage) => {
              const value = stageValue(latest, stage.key);
              return (
                <div
                  key={stage.key}
                  className="flex items-baseline justify-between gap-2"
                >
                  <dt className="truncate text-[11px] text-ink-3" title={stage.label}>
                    {stage.label}
                  </dt>
                  <dd
                    className={`shrink-0 font-data text-[11px] tabular-nums ${
                      stage.key === "reviews_failed" && (value ?? 0) > 0
                        ? "text-danger"
                        : "text-ink-2"
                    }`}
                  >
                    {value === null ? "—" : compactNumber(value)}
                  </dd>
                </div>
              );
            })}
          </dl>
          {latest ? (
            <p className="mt-3 border-t border-line-2/50 pt-2.5 font-data text-[10px] leading-relaxed text-ink-3">
              正文 {compactNumber(latest.markdownLength)} 字 · 导读{" "}
              {compactNumber(latest.briefLength)} 字 · 探索位 {latest.exploreItems ?? "—"} ·
              风险标记 {latest.riskFlagCount}
            </p>
          ) : null}
        </Panel>
      </div>

      {/* 运行历史 */}
      <Panel>
        <SectionTitle
          kicker="Run History"
          title="运行历史"
          aside={
            <span className="font-data text-[11px] text-ink-3">最近 {runs.length} 期</span>
          }
        />
        {runs.length === 0 ? (
          <p className="mt-3 text-[12px] text-ink-3">还没有任何日报记录。</p>
        ) : (
          <TableScroll>
            <thead>
              <tr>
                <Th>日期</Th>
                <Th numeric>抓取</Th>
                <Th numeric>入选</Th>
                <Th numeric>深读</Th>
                <Th numeric>arXiv 占比</Th>
                <Th>信源</Th>
                <Th>核查</Th>
                <Th>同步</Th>
                <Th />
              </tr>
            </thead>
            <tbody>
              {runs.map((run) => {
                const reviewsFailed = stageValue(run, "reviews_failed") ?? 0;
                const ratio = sourceRatio(run);
                const isOpen = expanded === run.reportDate;
                return (
                  <tr key={run.reportDate} className="align-top">
                    <Td>
                      <span className="font-data text-[11px] tabular-nums text-ink-2">
                        {run.reportDate}
                      </span>
                      <span className="mt-0.5 block font-data text-[10px] text-ink-3">
                        {run.runId.slice(0, 8)}
                      </span>
                    </Td>
                    <Td numeric>{compactNumber(run.recordsCollected)}</Td>
                    <Td numeric>{run.editionItems}</Td>
                    <Td numeric>{stageValue(run, "deep_dives") ?? "—"}</Td>
                    <Td numeric>
                      <span className={arxivOverTarget(run) ? "text-gold" : undefined}>
                        {formatPercent(run.arxivRatio, 1)}
                      </span>
                    </Td>
                    <Td>
                      <span className="flex items-center gap-2">
                        <Meter
                          ratio={ratio ?? 0}
                          tone={ratio !== null && ratio < 0.5 ? "warning" : "brand"}
                          width={48}
                        />
                        <span className="font-data text-[11px] tabular-nums text-ink-3">
                          {run.sourcesOk ?? 0}/{run.sourcesTotal ?? 0}
                        </span>
                      </span>
                    </Td>
                    <Td>
                      <span className="font-data text-[11px] tabular-nums text-ink-3">
                        {stageValue(run, "reviews_passed") ?? 0}✓
                        {(stageValue(run, "reviews_revised") ?? 0) > 0
                          ? ` ${stageValue(run, "reviews_revised")}↻`
                          : ""}
                        {reviewsFailed > 0 ? (
                          <span className="text-danger"> {reviewsFailed}✗</span>
                        ) : null}
                      </span>
                    </Td>
                    <Td>
                      <span className="flex flex-wrap gap-1">
                        {run.sync.fromReportJson ? (
                          <>
                            <StatusBadge tone={syncTone(run.sync.localdb)}>库</StatusBadge>
                            <StatusBadge tone={syncTone(run.sync.larkWiki)}>Wiki</StatusBadge>
                            <StatusBadge tone={syncTone(run.sync.larkBase)}>Base</StatusBadge>
                          </>
                        ) : (
                          <StatusBadge tone="neutral">无本地报告</StatusBadge>
                        )}
                      </span>
                    </Td>
                    <Td>
                      {run.sourcesFailed.length > 0 ||
                      Object.keys(run.errors).length > 0 ||
                      run.themes.length > 0 ? (
                        <button
                          type="button"
                          onClick={() => setExpanded(isOpen ? null : run.reportDate)}
                          className={`rounded px-1.5 py-0.5 text-[11px] text-brand-ink hover:bg-brand-soft/60 ${FOCUS_RING}`}
                          aria-expanded={isOpen}
                        >
                          {isOpen ? "收起" : "详情"}
                        </button>
                      ) : null}
                    </Td>
                  </tr>
                );
              })}
            </tbody>
          </TableScroll>
        )}

        {/* 展开的单期详情：失败信源与同步错误是运维最关心的两项 */}
        {expanded
          ? runs
              .filter((run) => run.reportDate === expanded)
              .map((run) => (
                <div
                  key={run.reportDate}
                  className="mt-4 rounded-lg border border-line-2/60 bg-surface-2/40 px-4 py-3"
                >
                  <p className="font-data text-[11px] text-ink-2">
                    {run.reportDate} · {run.runId}
                  </p>
                  {Object.keys(run.errors).length > 0 ? (
                    <ul className="mt-2 space-y-1">
                      {Object.entries(run.errors).map(([key, message]) => (
                        <li key={key} className="text-[12px] leading-relaxed text-danger">
                          <span className="font-data text-[10px] uppercase">{key}</span>{" "}
                          {message}
                        </li>
                      ))}
                    </ul>
                  ) : null}
                  {run.sync.larkWikiUrl ? (
                    <p className="mt-2 text-[12px]">
                      <a
                        href={run.sync.larkWikiUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="text-brand-ink hover:underline"
                      >
                        飞书文档 ↗
                      </a>
                    </p>
                  ) : null}
                  {Object.keys(run.recordsByType).length > 0 ? (
                    <div className="mt-3">
                      <p className="text-[11px] text-ink-3">各 provider 抓取量</p>
                      <BucketBars
                        items={providerTally(run).map((entry) => ({
                          key: entry.provider,
                          label: entry.provider,
                          value: entry.count,
                        }))}
                        labelClassName="w-24"
                      />
                    </div>
                  ) : null}
                  {run.sourcesFailed.length > 0 ? (
                    <div className="mt-3">
                      <p className="text-[11px] text-ink-3">
                        抓取失败的信源（{run.sourcesFailed.length} 个）
                      </p>
                      <p className="mt-1 text-[12px] leading-relaxed text-ink-2">
                        {run.sourcesFailed.join("、")}
                      </p>
                    </div>
                  ) : null}
                  {run.themes.length > 0 ? (
                    <div className="mt-3">
                      <p className="text-[11px] text-ink-3">当日主题</p>
                      <p className="mt-1 text-[12px] leading-relaxed text-ink-2">
                        {run.themes.join(" · ")}
                      </p>
                    </div>
                  ) : null}
                  {run.extraKeys.length > 0 ? (
                    <p className="mt-3 font-data text-[10px] text-ink-3">
                      面板未建模的元数据键：{run.extraKeys.join(", ")}
                    </p>
                  ) : null}
                </div>
              ))
          : null}
      </Panel>
    </div>
  );
}

/** 小图组的一格：标题 + 右上角量级说明 + 图 + 共享日期轴。 */
function Facet({
  title,
  note,
  labels,
  children,
}: {
  title: string;
  note: string;
  labels: string[];
  children: ReactNode;
}) {
  return (
    <div>
      <div className="flex items-baseline justify-between gap-2">
        <span className="text-[12px] font-medium text-ink-2">{title}</span>
        <span className="font-data text-[10px] text-ink-3">{note}</span>
      </div>
      {children}
      <DateAxis labels={labels} />
    </div>
  );
}
