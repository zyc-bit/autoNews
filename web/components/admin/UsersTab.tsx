"use client";

// 用户分区：谁在用、用得多深、有什么待办。
//
// 上排三块是分布（回答「整体是什么形状」），下面两张表是明细（回答「具体是谁」）。
// 明细表点「详情」进单用户下钻（UserDetail），仍然渲染在中栏，左右侧栏不动。
//
// 分桶一律画横条：类目名是中文短语，柱状图的斜标签在 300px 侧栏旁边读不动。

import { useState } from "react";
import type {
  AdminPendingRequest,
  AdminRegistrationRequest,
  AdminUserSummary,
} from "@/lib/admin/adminApi";
import {
  activeUsersWithin,
  activityBuckets,
  newUsersWithin,
  profileCoverage,
  subscriptionBuckets,
} from "@/lib/admin/adminMetrics";
import { formatDateTime, relativeTime } from "@/lib/shared/format";
import UserAvatar from "@/components/auth/UserAvatar";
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
type SortKey =
  | "id"
  | "visited"
  | "pageViews"
  | "active"
  | "feedback"
  | "subscriptions";

const SORTS: { key: SortKey; label: string }[] = [
  { key: "id", label: "注册顺序" },
  { key: "visited", label: "最近访问" },
  { key: "pageViews", label: "访问 PV" },
  { key: "active", label: "最近互动" },
  { key: "feedback", label: "反馈量" },
  { key: "subscriptions", label: "订阅量" },
];

type RegistrationDecision = "approve" | "reject";

const REGISTRATION_STATUS = {
  pending: { label: "待审核", tone: "warning" },
  approved: { label: "已通过", tone: "success" },
  rejected: { label: "已拒绝", tone: "danger" },
} as const;

function sortUsers(users: AdminUserSummary[], key: SortKey): AdminUserSummary[] {
  const sorted = [...users];
  if (key === "visited") {
    // 从未访问的排在最后。
    sorted.sort((a, b) => (b.lastVisitedAt ?? "").localeCompare(a.lastVisitedAt ?? ""));
  } else if (key === "pageViews") {
    sorted.sort((a, b) => b.pageViewCount30d - a.pageViewCount30d);
  } else if (key === "active") {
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
  registrationRequests,
  pendingRequests,
  totalsByStatus,
  onSelect,
  onReviewRegistration,
}: {
  users: AdminUserSummary[];
  registrationRequests: AdminRegistrationRequest[];
  pendingRequests: AdminPendingRequest[];
  /** 订阅源 / 保存检索 / 源请求 的各状态计数，来自 totals。 */
  totalsByStatus: {
    sources: Record<string, number>;
    interests: Record<string, number>;
    requests: Record<string, number>;
  };
  onSelect: (userId: number) => void;
  onReviewRegistration: (
    requestId: number,
    decision: RegistrationDecision,
  ) => Promise<void>;
}) {
  const [sortKey, setSortKey] = useState<SortKey>("id");
  const [reviewing, setReviewing] = useState<{
    id: number;
    decision: RegistrationDecision;
  } | null>(null);
  const [reviewError, setReviewError] = useState<string | null>(null);
  const [reviewNotice, setReviewNotice] = useState<string | null>(null);
  const [confirmingRejectId, setConfirmingRejectId] = useState<number | null>(null);
  const sorted = sortUsers(users, sortKey);
  const coverage = profileCoverage(users);
  const active7d = activeUsersWithin(users, 24 * 7);
  const active24h = activeUsersWithin(users, 24);
  const visitors30d = users.filter((user) => user.pageViewCount30d > 0).length;
  const pageViews30d = users.reduce((sum, user) => sum + user.pageViewCount30d, 0);
  const sessions30d = users.reduce((sum, user) => sum + user.sessionCount30d, 0);
  const visitDays30d = users.reduce((sum, user) => sum + user.visitActiveDays30d, 0);
  const confirmingReject = registrationRequests.find(
    (request) => request.id === confirmingRejectId,
  );

  async function reviewRegistration(
    request: AdminRegistrationRequest,
    decision: RegistrationDecision,
  ) {
    if (reviewing) return;
    setConfirmingRejectId(null);
    setReviewing({ id: request.id, decision });
    setReviewError(null);
    setReviewNotice(null);
    try {
      await onReviewRegistration(request.id, decision);
      setReviewNotice(
        decision === "approve"
          ? `已通过“${request.nickname}”的申请；对方再次使用该姓名即可登录。`
          : request.rejectionCount === 2
            ? `已拒绝“${request.nickname}”；该 IP 已累计被拒 3 次，后续申请将不再接收。`
            : request.rejectionCount >= 3
              ? `已拒绝“${request.nickname}”；该 IP 此前已达拒绝上限，后续申请仍不接收。`
            : `已拒绝“${request.nickname}”的申请。`,
      );
    } catch (cause) {
      setReviewError(cause instanceof Error ? cause.message : "审核操作失败");
    } finally {
      setReviewing(null);
    }
  }

  return (
    <div className="space-y-4">
      {/* 名单外姓名的注册申请：批准会创建用户，拒绝会计入该 IP 的三次上限。 */}
      <Panel
        className={registrationRequests.length > 0 ? "border-gold/40" : undefined}
      >
        <SectionTitle
          kicker="Registration Review"
          title="用户注册待审核"
          aside={
            <span className="font-data text-[11px] text-ink-3">
              {registrationRequests.length} 条待审
            </span>
          }
        />
        {registrationRequests.length === 0 ? (
          <p className="mt-3 text-[12px] text-ink-3">当前没有待审核的注册申请。</p>
        ) : (
          <TableScroll>
            <thead>
              <tr>
                <Th>姓名</Th>
                <Th>来源 IP</Th>
                <Th>该 IP 已拒</Th>
                <Th>提交时间</Th>
                <Th>状态</Th>
                <Th />
              </tr>
            </thead>
            <tbody>
              {registrationRequests.map((request) => {
                const status = REGISTRATION_STATUS[request.status];
                const busy = reviewing?.id === request.id;
                const confirmingThisReject = confirmingRejectId === request.id;
                return (
                  <tr key={request.id}>
                    <Td>
                      <span className="font-medium text-ink">{request.nickname}</span>
                    </Td>
                    <Td>
                      <span className="whitespace-nowrap font-data text-[11px] tabular-nums text-ink-2">
                        {request.ipAddress}
                      </span>
                    </Td>
                    <Td>
                      <span
                        className={`font-data text-[11px] tabular-nums ${
                          request.rejectionCount >= 2 ? "text-danger" : "text-ink-3"
                        }`}
                        title="同一 IP 累计被拒 3 次后，系统不再接收新申请"
                      >
                        {request.rejectionCount} / 3
                      </span>
                    </Td>
                    <Td>
                      <span className="whitespace-nowrap font-data text-[11px] tabular-nums text-ink-3">
                        {formatDateTime(request.createdAt)}
                      </span>
                    </Td>
                    <Td>
                      <StatusBadge tone={status.tone}>{status.label}</StatusBadge>
                    </Td>
                    <Td>
                      {request.status === "pending" ? (
                        <div className="flex min-w-max items-center justify-end gap-1.5">
                          {confirmingThisReject ? (
                            <>
                              <button
                                type="button"
                                onClick={() => setConfirmingRejectId(null)}
                                className={`rounded-lg border border-line-2/60 px-2.5 py-1 text-[11px] text-ink-2 transition-colors hover:border-brand/60 ${FOCUS_RING}`}
                              >
                                取消
                              </button>
                              <button
                                type="button"
                                onClick={() => void reviewRegistration(request, "reject")}
                                className="rounded-lg bg-danger px-2.5 py-1 text-[11px] font-medium text-white transition-opacity hover:opacity-90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-danger"
                              >
                                确认拒绝
                              </button>
                            </>
                          ) : (
                            <>
                              <button
                                type="button"
                                onClick={() => void reviewRegistration(request, "approve")}
                                disabled={reviewing !== null || confirmingReject !== undefined}
                                className={`rounded-lg border border-success/35 bg-success/5 px-2.5 py-1 text-[11px] font-medium text-success transition-colors hover:border-success/60 hover:bg-success/10 disabled:cursor-not-allowed disabled:opacity-45 ${FOCUS_RING}`}
                              >
                                {busy && reviewing?.decision === "approve" ? "通过中…" : "通过"}
                              </button>
                              <button
                                type="button"
                                onClick={() => {
                                  if (request.rejectionCount >= 2) {
                                    setReviewError(null);
                                    setReviewNotice(null);
                                    setConfirmingRejectId(request.id);
                                  } else {
                                    void reviewRegistration(request, "reject");
                                  }
                                }}
                                disabled={reviewing !== null || confirmingReject !== undefined}
                                className="rounded-lg border border-danger/35 bg-danger/5 px-2.5 py-1 text-[11px] font-medium text-danger transition-colors hover:border-danger/60 hover:bg-danger/10 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-danger disabled:cursor-not-allowed disabled:opacity-45"
                              >
                                {busy && reviewing?.decision === "reject" ? "拒绝中…" : "拒绝"}
                              </button>
                            </>
                          )}
                        </div>
                      ) : request.resolvedAt ? (
                        <span className="whitespace-nowrap font-data text-[11px] text-ink-3">
                          {formatDateTime(request.resolvedAt)}
                        </span>
                      ) : null}
                    </Td>
                  </tr>
                );
              })}
            </tbody>
          </TableScroll>
        )}
        <div aria-live="polite" className="mt-3 min-h-4 text-[11px] leading-relaxed">
          {reviewError ? (
            <p role="alert" className="text-danger">
              审核失败：{reviewError}
            </p>
          ) : reviewNotice ? (
            <p className="text-success">{reviewNotice}</p>
          ) : confirmingReject ? (
            <p role="alert" className="text-danger">
              {confirmingReject.rejectionCount === 2
                ? "再次拒绝会使该 IP 达到 3 次上限，此后系统将不再接收其注册申请。请确认操作。"
                : "该 IP 已达拒绝上限；此申请是在封禁前进入队列，是否仍要拒绝？"}
            </p>
          ) : (
            <p className="text-ink-3">
              通过后用户需再次登录；同一 IP 累计被拒 3 次后不再接收申请。
            </p>
          )}
        </div>
      </Panel>

      {/* 访问与互动分开：前者是 page view，后者是点赞/展开/收藏等内容行为。 */}
      <div className="grid gap-4 xl:grid-cols-4">
        <Panel>
          <SectionTitle
            kicker="Visits · 30 Days"
            title="注册用户访问"
            aside={
              <span className="font-data text-[11px] text-ink-3">
                {visitors30d} / {users.length} 位访问过
              </span>
            }
          />
          <div className="mt-4 grid grid-cols-2 gap-2.5">
            <StatTile label="页面 PV" value={compactNumber(pageViews30d)} tone="brand" />
            <StatTile label="会话" value={compactNumber(sessions30d)} />
            <StatTile label="访问用户" value={String(visitors30d)} />
            <StatTile
              label="人均访问天"
              value={visitors30d > 0 ? (visitDays30d / visitors30d).toFixed(1) : "—"}
            />
          </div>
          <p className="mt-3 text-[11px] leading-relaxed text-ink-3">
            这里只含可下钻到账号的注册访客；匿名 UV 见概览。
          </p>
        </Panel>

        <Panel>
          <SectionTitle
            kicker="Recency"
            title="互动活跃度分布"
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
            <StatTile label="24 小时互动" value={String(active24h)} tone="brand" />
            <StatTile
              label="7 天互动"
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
              <Th numeric>访问 PV · 30天</Th>
              <Th numeric>会话 · 30天</Th>
              <Th numeric>访问日 · 30天</Th>
              <Th>常访页面</Th>
              <Th>最后访问</Th>
              <Th numeric>赞</Th>
              <Th numeric>踩</Th>
              <Th numeric>原文去重</Th>
              <Th numeric>原文打开 · 30天</Th>
              <Th numeric>展开 · 30天</Th>
              <Th numeric>收藏</Th>
              <Th numeric>评论</Th>
              <Th numeric>源</Th>
              <Th numeric>检索</Th>
              <Th numeric>主题</Th>
              <Th>个人版</Th>
              <Th>注册</Th>
              <Th>最后互动</Th>
              <Th />
            </tr>
          </thead>
          <tbody>
            {sorted.map((user) => (
              <tr key={user.id}>
                <Td>
                  <span className="flex items-center gap-2">
                    <UserAvatar
                      userId={user.id}
                      nickname={user.nickname}
                      version={user.avatarVersion}
                      className="size-5"
                      badgeClassName="bg-gradient-brand text-[10px] font-semibold text-white"
                    />
                    <span
                      className="max-w-[160px] truncate text-ink"
                      title={user.nickname}
                    >
                      {user.nickname}
                    </span>
                    {user.isAdmin ? (
                      <span
                        className="font-data text-[9px] font-semibold text-brand-ink"
                        title="管理员用户"
                      >
                        ADMIN
                      </span>
                    ) : null}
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
                <Td numeric>{user.pageViewCount30d || "—"}</Td>
                <Td numeric>{user.sessionCount30d || "—"}</Td>
                <Td numeric>{user.visitActiveDays30d || "—"}</Td>
                <Td>
                  {user.topPaths30d[0] ? (
                    <span
                      className="block max-w-[150px] truncate font-data text-[11px] text-ink-3"
                      title={`${user.topPaths30d[0].path} · ${user.topPaths30d[0].pageViews} PV`}
                    >
                      {user.topPaths30d[0].path}
                    </span>
                  ) : (
                    <span className="text-[11px] text-ink-3">—</span>
                  )}
                </Td>
                <Td>
                  <span className="whitespace-nowrap text-[11px] text-ink-3">
                    {user.lastVisitedAt ? relativeTime(user.lastVisitedAt) : "从未"}
                  </span>
                </Td>
                <Td numeric>{user.likeCount || "—"}</Td>
                <Td numeric>{user.dislikeCount || "—"}</Td>
                <Td numeric>{user.clickCount || "—"}</Td>
                <Td numeric>{user.originalOpenCount30d || "—"}</Td>
                <Td numeric>{user.expandCount30d || "—"}</Td>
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
          信息源请求当前仅供查看，批准/驳回仍然走 CLI。共{" "}
          {compactNumber(users.reduce((sum, user) => sum + user.sourceRequestCount, 0))}{" "}
          条历史请求。
        </p>
      </Panel>
    </div>
  );
}
