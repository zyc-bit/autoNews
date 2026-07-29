"use client";

// 用户分区：谁在用、用得多深、有什么待办。
//
// 上排三块是分布（回答「整体是什么形状」），下面两张表是明细（回答「具体是谁」）。
// 明细表点「详情」进单用户下钻（UserDetail），仍然渲染在中栏，左右侧栏不动。
//
// 分桶一律画横条：类目名是中文短语，柱状图的斜标签在 300px 侧栏旁边读不动。

import { useState } from "react";
import type { AdminPendingRequest, AdminUserSummary } from "@/lib/adminApi";
import {
  activeUsersWithin,
  activityBuckets,
  newUsersWithin,
  profileCoverage,
  subscriptionBuckets,
} from "@/lib/adminMetrics";
import { formatDateTime, relativeTime } from "@/lib/format";
import {
  BucketBars,
  compactNumber,
  Dial,
  formatPercent,
  Panel,
  SectionTitle,
  StatTile,
  StatusBadge,
  TableScroll,
  Td,
  Th,
} from "./Primitives";

const FOCUS_RING =
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand";

/** 用户表排序维度。 */
type SortKey = "id" | "active" | "feedback" | "subscriptions";

const SORTS: { key: SortKey; label: string }[] = [
  { key: "id", label: "注册顺序" },
  { key: "active", label: "最近活跃" },
  { key: "feedback", label: "反馈量" },
  { key: "subscriptions", label: "订阅量" },
];

function sortUsers(users: AdminUserSummary[], key: SortKey): AdminUserSummary[] {
  const sorted = [...users];
  if (key === "active") {
    // 从未活跃的排在最后，而不是被当成「最久未活跃」排到最前。
    sorted.sort((a, b) => (b.lastActiveAt ?? "").localeCompare(a.lastActiveAt ?? ""));
  } else if (key === "feedback") {
    sorted.sort((a, b) => b.feedbackCount - a.feedbackCount);
  } else if (key === "subscriptions") {
    sorted.sort(
      (a, b) => b.sourceCount + b.interestCount - (a.sourceCount + a.interestCount),
    );
  } else {
    sorted.sort((a, b) => a.id - b.id);
  }
  return sorted;
}

export default function UsersTab({
  users,
  pendingRequests,
  totalsByStatus,
  onSelect,
}: {
  users: AdminUserSummary[];
  pendingRequests: AdminPendingRequest[];
  /** 订阅源 / 保存检索 / 源请求 的各状态计数，来自 totals。 */
  totalsByStatus: {
    sources: Record<string, number>;
    interests: Record<string, number>;
    requests: Record<string, number>;
  };
  onSelect: (userId: number) => void;
}) {
  const [sortKey, setSortKey] = useState<SortKey>("id");
  const sorted = sortUsers(users, sortKey);
  const coverage = profileCoverage(users);
  const active7d = activeUsersWithin(users, 24 * 7);
  const active24h = activeUsersWithin(users, 24);

  return (
    <div className="space-y-4">
      {/* 分布 */}
      <div className="grid gap-4 xl:grid-cols-3">
        <Panel>
          <SectionTitle
            kicker="Recency"
            title="活跃度分布"
            aside={
              <span className="font-data text-[11px] text-ink-3">
                共 {users.length} 位
              </span>
            }
          />
          <BucketBars
            items={activityBuckets(users).map((bucket) => ({
              key: bucket.key,
              label: bucket.label,
              value: bucket.count,
              hint:
                users.length > 0
                  ? formatPercent(bucket.count / users.length)
                  : undefined,
            }))}
            labelClassName="w-14"
            emptyText="还没有用户注册。"
          />
          <div className="mt-4 grid grid-cols-2 gap-2.5">
            <StatTile label="24 小时活跃" value={String(active24h)} tone="brand" />
            <StatTile
              label="7 天活跃"
              value={String(active7d)}
              hint={
                users.length > 0
                  ? `占 ${formatPercent(active7d / users.length)}`
                  : undefined
              }
            />
          </div>
        </Panel>

        <Panel>
          <SectionTitle
            kicker="Subscriptions"
            title="订阅量分布"
            aside={
              <span className="font-data text-[11px] text-ink-3">订阅源 + 保存检索</span>
            }
          />
          <BucketBars
            items={subscriptionBuckets(users).map((bucket) => ({
              key: bucket.key,
              label: bucket.label,
              value: bucket.count,
              hint:
                users.length > 0
                  ? formatPercent(bucket.count / users.length)
                  : undefined,
            }))}
            labelClassName="w-16"
            emptyText="还没有用户注册。"
          />
          <div className="mt-4 grid grid-cols-3 gap-3">
            {(
              [
                ["订阅源", totalsByStatus.sources],
                ["保存检索", totalsByStatus.interests],
                ["源请求", totalsByStatus.requests],
              ] as const
            ).map(([label, byStatus]) => (
              <div key={label}>
                <p className="text-[11px] text-ink-3">{label}</p>
                {Object.keys(byStatus).length === 0 ? (
                  <p className="mt-1 font-data text-[11px] text-ink-3">无</p>
                ) : (
                  <ul className="mt-1 space-y-0.5">
                    {Object.entries(byStatus).map(([status, count]) => (
                      <li
                        key={status}
                        className="flex justify-between gap-2 font-data text-[11px] tabular-nums"
                      >
                        <span className="truncate text-ink-3">{status}</span>
                        <span className="text-ink-2">{count}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            ))}
          </div>
        </Panel>

        <Panel>
          <SectionTitle
            kicker="Personalization"
            title="个性化就绪度"
            aside={
              <span className="font-data text-[11px] text-ink-3">≥20 条反馈才生成画像</span>
            }
          />
          <div className="mt-4">
            <Dial
              ratio={coverage}
              tone={coverage !== null && coverage < 0.3 ? "warning" : "brand"}
              caption="已生成 LLM 画像"
              detail={`${users.filter((user) => user.hasProfile).length} / ${
                users.length
              } 位用户`}
            />
          </div>
          <div className="mt-4 grid grid-cols-2 gap-2.5">
            <StatTile
              label="有主题权重"
              value={String(users.filter((user) => user.topicWeightCount > 0).length)}
              hint="有带主题的反馈"
            />
            <StatTile
              label="已物化个人版"
              value={String(users.filter((user) => user.latestEdition !== null).length)}
              hint="至少有一期"
            />
          </div>
        </Panel>
      </div>

      {/* 用户明细 */}
      <Panel>
        <SectionTitle
          kicker="Users"
          title="用户明细"
          aside={
            <div className="flex flex-wrap items-center justify-end gap-1">
              {SORTS.map((sort) => (
                <button
                  key={sort.key}
                  type="button"
                  onClick={() => setSortKey(sort.key)}
                  aria-pressed={sortKey === sort.key}
                  className={`rounded-chip px-2 py-0.5 text-[11px] transition-colors ${
                    sortKey === sort.key
                      ? "bg-brand-soft text-brand-ink"
                      : "text-ink-3 hover:text-ink-2"
                  } ${FOCUS_RING}`}
                >
                  {sort.label}
                </button>
              ))}
            </div>
          }
        />
        <TableScroll>
          <thead>
            <tr>
              <Th>昵称</Th>
              <Th numeric>赞</Th>
              <Th numeric>踩</Th>
              <Th numeric>点击</Th>
              <Th numeric>收藏</Th>
              <Th numeric>评论</Th>
              <Th numeric>源</Th>
              <Th numeric>检索</Th>
              <Th numeric>主题</Th>
              <Th>个人版</Th>
              <Th>注册</Th>
              <Th>最后活跃</Th>
              <Th />
            </tr>
          </thead>
          <tbody>
            {sorted.map((user) => (
              <tr key={user.id}>
                <Td>
                  <span className="flex items-center gap-2">
                    <span
                      aria-hidden="true"
                      className="flex size-5 shrink-0 items-center justify-center rounded-full bg-gradient-brand text-[10px] font-semibold text-white"
                    >
                      {user.nickname.slice(0, 1)}
                    </span>
                    <span
                      className="max-w-[160px] truncate text-ink"
                      title={user.nickname}
                    >
                      {user.nickname}
                    </span>
                    {user.hasProfile ? (
                      <span
                        className="font-data text-[9px] text-accent"
                        title="已生成 LLM 画像"
                      >
                        AI
                      </span>
                    ) : null}
                    {user.pendingSourceRequestCount > 0 ? (
                      <span
                        className="font-data text-[9px] text-gold"
                        title={`${user.pendingSourceRequestCount} 条源请求待处理`}
                      >
                        ●{user.pendingSourceRequestCount}
                      </span>
                    ) : null}
                  </span>
                </Td>
                <Td numeric>{user.likeCount || "—"}</Td>
                <Td numeric>{user.dislikeCount || "—"}</Td>
                <Td numeric>{user.clickCount || "—"}</Td>
                <Td numeric>{user.favoriteCount || "—"}</Td>
                <Td numeric>{user.commentCount || "—"}</Td>
                <Td numeric>{user.sourceCount || "—"}</Td>
                <Td numeric>{user.interestCount || "—"}</Td>
                <Td numeric>{user.topicWeightCount || "—"}</Td>
                <Td>
                  {user.latestEdition?.reportDate ? (
                    <span className="font-data text-[11px] tabular-nums text-ink-3">
                      {user.latestEdition.reportDate.slice(5)} ·{" "}
                      {user.latestEdition.itemCount}
                      {user.latestEdition.isComplete === false ? " ⚠" : ""}
                    </span>
                  ) : (
                    <span className="text-[11px] text-ink-3">未物化</span>
                  )}
                </Td>
                <Td>
                  <span className="whitespace-nowrap font-data text-[11px] tabular-nums text-ink-3">
                    {user.createdAt.slice(0, 10)}
                  </span>
                </Td>
                <Td>
                  <span className="whitespace-nowrap text-[11px] text-ink-3">
                    {user.lastActiveAt ? relativeTime(user.lastActiveAt) : "从未"}
                  </span>
                </Td>
                <Td>
                  <button
                    type="button"
                    onClick={() => onSelect(user.id)}
                    className={`rounded px-1.5 py-0.5 text-[11px] text-brand-ink hover:bg-brand-soft/60 ${FOCUS_RING}`}
                  >
                    详情
                  </button>
                </Td>
              </tr>
            ))}
          </tbody>
        </TableScroll>
        {users.length === 0 ? (
          <p className="mt-3 text-[12px] text-ink-3">还没有用户注册。</p>
        ) : null}
      </Panel>

      {/* 待处理请求全量：右栏只放前几条，这里是完整清单 */}
      <Panel className={pendingRequests.length > 0 ? "border-gold/30" : undefined}>
        <SectionTitle
          kicker="Pending Requests"
          title="待处理信息源请求"
          aside={
            <span className="font-data text-[11px] text-ink-3">
              {pendingRequests.length} 条
            </span>
          }
        />
        {pendingRequests.length === 0 ? (
          <p className="mt-3 text-[12px] text-ink-3">没有待处理的请求。</p>
        ) : (
          <TableScroll>
            <thead>
              <tr>
                <Th>名称</Th>
                <Th>提交者</Th>
                <Th>类型</Th>
                <Th>时长</Th>
                <Th>备注</Th>
                <Th>提交时间</Th>
                <Th />
              </tr>
            </thead>
            <tbody>
              {pendingRequests.map((request) => (
                <tr key={request.id}>
                  <Td className="max-w-[240px]">
                    <span className="block truncate" title={request.name}>
                      {request.name}
                    </span>
                  </Td>
                  <Td>
                    <button
                      type="button"
                      onClick={() => onSelect(request.userId)}
                      className={`rounded text-[12px] text-brand-ink hover:underline ${FOCUS_RING}`}
                    >
                      {request.nickname ?? `#${request.userId}`}
                    </button>
                  </Td>
                  <Td>
                    <StatusBadge tone="warning">{request.kind}</StatusBadge>
                  </Td>
                  <Td>
                    <span className="font-data text-[11px] text-ink-3">
                      {request.duration}
                    </span>
                  </Td>
                  <Td className="max-w-[320px]">
                    <span className="block truncate text-ink-3" title={request.note ?? undefined}>
                      {request.note ?? "—"}
                    </span>
                  </Td>
                  <Td>
                    <span className="whitespace-nowrap font-data text-[11px] tabular-nums text-ink-3">
                      {formatDateTime(request.createdAt)}
                    </span>
                  </Td>
                  <Td>
                    {request.url ? (
                      <a
                        href={request.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className={`text-[11px] text-brand-ink hover:underline ${FOCUS_RING}`}
                      >
                        打开 ↗
                      </a>
                    ) : null}
                  </Td>
                </tr>
              ))}
            </tbody>
          </TableScroll>
        )}
        <p className="mt-3 text-[11px] leading-relaxed text-ink-3">
          面板是只读的：这里只能看到请求，批准/驳回仍然走 CLI。共{" "}
          {compactNumber(users.reduce((sum, user) => sum + user.sourceRequestCount, 0))}{" "}
          条历史请求。
        </p>
      </Panel>
    </div>
  );
}
