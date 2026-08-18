"use client";

// 信源分区：哪些源在产出、哪些源口碑差、哪些源反复抓不到。
//
// 三块回答三个不同的问题，别混起来读：
//   * 口碑（Wilson 下界）是「用户对这个源的内容满不满意」——来自赞/踩，与抓取无关；
//   * 失败频次是「这个源抓不抓得到」——来自 runs 的 sources_failed，与内容质量无关；
//   * 一个源可以口碑很好但天天抓失败，反之亦然，所以两张表不合并。

import type { AdminRun, AdminSourceHealth } from "@/lib/admin/adminApi";
import { failedSourceTally, wilsonBuckets } from "@/lib/admin/adminMetrics";
import {
  BucketBars,
  Meter,
  Panel,
  SectionTitle,
  StatTile,
  TableScroll,
  Td,
  Th,
  formatPercent,
} from "./Primitives";

/** Wilson 下界 → 语气。低于 0.4 值得当天就去看。 */
function wilsonTone(value: number): "brand" | "success" | "warning" {
  if (value < 0.4) return "warning";
  if (value > 0.75) return "success";
  return "brand";
}

export default function SourcesTab({
  sourceHealth,
  runs,
  canonicalSources,
}: {
  sourceHealth: AdminSourceHealth[];
  runs: AdminRun[];
  canonicalSources: number;
}) {
  const failed = failedSourceTally(runs);
  const suspicious = sourceHealth.filter((entry) => entry.wilsonLower < 0.4).length;
  const latest = runs[0] ?? null;

  return (
    <div className="space-y-4">
      <div className="grid gap-4 xl:grid-cols-3">
        <Panel>
          <SectionTitle
            kicker="Coverage"
            title="信源规模"
            aside={
              <span className="font-data text-[11px] text-ink-3">
                {latest?.reportDate ?? "无"}
              </span>
            }
          />
          <div className="mt-4 grid grid-cols-2 gap-2.5">
            <StatTile
              label="最新一期有产出"
              value={
                latest?.sourcesTotal
                  ? `${latest.sourcesOk ?? 0}/${latest.sourcesTotal}`
                  : "—"
              }
              hint={
                latest?.sourcesEmpty !== null && latest?.sourcesEmpty !== undefined
                  ? `${latest.sourcesEmpty} 个源为空`
                  : undefined
              }
            />
            <StatTile
              label="去重信源"
              value={String(canonicalSources)}
              hint="canonical_sources 表"
            />
            <StatTile
              label="有口碑评估"
              value={String(sourceHealth.length)}
              hint="有赞/踩记录的源"
            />
            <StatTile
              label="口碑可疑"
              value={String(suspicious)}
              hint="Wilson 下界 <0.4"
              tone={suspicious > 0 ? "warning" : "neutral"}
            />
          </div>
        </Panel>

        <Panel>
          <SectionTitle
            kicker="Reputation"
            title="口碑分布"
            aside={
              <span className="font-data text-[11px] text-ink-3">Wilson 下界区间</span>
            }
          />
          <BucketBars
            items={wilsonBuckets(sourceHealth).map((bucket) => ({
              key: bucket.key,
              label: bucket.label,
              value: bucket.count,
              hint:
                sourceHealth.length > 0
                  ? formatPercent(bucket.count / sourceHealth.length)
                  : undefined,
            }))}
            labelClassName="w-20"
            emptyText="还没有足够的赞/踩来评估信源口碑。"
          />
          <p className="mt-3.5 text-[11px] leading-relaxed text-ink-3">
            下界而不是好评率本身：一个源只有 1 赞 0 踩时好评率是 100%，但下界很低，
            这样样本少的源不会被排到最前面。
          </p>
        </Panel>

        <Panel className={failed.length > 0 ? "border-gold/30" : undefined}>
          <SectionTitle
            kicker="Fetch Failures"
            title={`近 ${runs.length} 期抓取失败频次`}
            aside={
              <span className="font-data text-[11px] text-ink-3">{failed.length} 个源</span>
            }
          />
          <BucketBars
            items={failed.slice(0, 8).map((entry) => ({
              key: entry.source,
              label: entry.source,
              value: entry.count,
              hint: entry.lastDate.slice(5),
            }))}
            tone="warning"
            orientation="stacked"
            emptyText="近期没有信源抓取失败。"
          />
          {failed.length > 8 ? (
            <p className="mt-2 font-data text-[10px] text-ink-3">
              另有 {failed.length - 8} 个源出现过失败，完整名单见下表。
            </p>
          ) : null}
        </Panel>
      </div>

      <Panel>
        <SectionTitle
          kicker="Source Health"
          title="信源口碑"
          aside={<span className="font-data text-[11px] text-ink-3">Wilson 下界升序</span>}
        />
        {sourceHealth.length === 0 ? (
          <p className="mt-3 text-[12px] leading-relaxed text-ink-3">
            还没有足够的赞/踩来评估信源口碑。
          </p>
        ) : (
          <TableScroll>
            <thead>
              <tr>
                <Th>信源</Th>
                <Th numeric>赞</Th>
                <Th numeric>踩</Th>
                <Th numeric>人数</Th>
                <Th>Wilson 下界</Th>
                <Th>提示</Th>
              </tr>
            </thead>
            <tbody>
              {sourceHealth.map((entry) => (
                <tr key={entry.source}>
                  <Td>{entry.source}</Td>
                  <Td numeric>{entry.likes}</Td>
                  <Td numeric>{entry.dislikes}</Td>
                  <Td numeric>{entry.users}</Td>
                  <Td>
                    <span className="flex items-center gap-2">
                      <Meter
                        ratio={entry.wilsonLower}
                        tone={wilsonTone(entry.wilsonLower)}
                      />
                      <span className="font-data text-[11px] tabular-nums text-ink-3">
                        {entry.wilsonLower.toFixed(2)}
                      </span>
                    </span>
                  </Td>
                  <Td className="max-w-[320px]">
                    <span className="text-[11px] text-ink-3">
                      {entry.hint ?? "证据不足，暂不判断"}
                    </span>
                  </Td>
                </tr>
              ))}
            </tbody>
          </TableScroll>
        )}
      </Panel>

      {failed.length > 0 ? (
        <Panel>
          <SectionTitle
            kicker="Failure Log"
            title="抓取失败明细"
            aside={
              <span className="font-data text-[11px] text-ink-3">
                失败次数降序 · 窗口 {runs.length} 期
              </span>
            }
          />
          <TableScroll>
            <thead>
              <tr>
                <Th>信源</Th>
                <Th numeric>失败期数</Th>
                <Th numeric>占窗口</Th>
                <Th>最近一次</Th>
              </tr>
            </thead>
            <tbody>
              {failed.map((entry) => (
                <tr key={entry.source}>
                  <Td>{entry.source}</Td>
                  <Td numeric>{entry.count}</Td>
                  <Td numeric>
                    <span
                      className={
                        runs.length > 0 && entry.count / runs.length > 0.5
                          ? "text-danger"
                          : undefined
                      }
                    >
                      {runs.length > 0 ? formatPercent(entry.count / runs.length) : "—"}
                    </span>
                  </Td>
                  <Td>
                    <span className="font-data text-[11px] tabular-nums text-ink-3">
                      {entry.lastDate}
                    </span>
                  </Td>
                </tr>
              ))}
            </tbody>
          </TableScroll>
          <p className="mt-3 text-[11px] leading-relaxed text-ink-3">
            占窗口超过一半的源基本可以判定为已失效（改版、下线或需要登录），
            标红提示优先处理。
          </p>
        </Panel>
      ) : null}
    </div>
  );
}
