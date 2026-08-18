"use client";

// 单用户下钻：管理面板里唯一会展示个人内容（LLM 画像文本、反馈明细、评论正文）
// 的区域。这是内网受信部署下的运营视图，README 的隐私边界一节说明了这一点。

import { useState } from "react";
import { motion, useReducedMotion } from "framer-motion";
import type { AdminUserDetail } from "@/lib/admin/adminApi";
import { formatDateTime, relativeTime } from "@/lib/shared/format";
import { getTopicLabel } from "@/lib/brief/topics";
import UserAvatar from "@/components/auth/UserAvatar";
import {
  DivergingBar,
  Legend,
  ORIGIN_COLORS,
  ORIGIN_KEYS,
  ORIGIN_LABELS,
  Panel,
  SectionTitle,
  StackedBar,
  StatTile,
  StatusBadge,
  Td,
  Th,
  TableScroll,
} from "./Primitives";

const SIGNAL_STYLE: Record<string, { dot: string; label: string }> = {
  like: { dot: "bg-success", label: "赞" },
  dislike: { dot: "bg-danger", label: "踩" },
  click: { dot: "bg-brand", label: "原文去重" },
};

function statusTone(status: string): "success" | "warning" | "danger" | "neutral" {
  if (status === "active" || status === "resolved") return "success";
  if (status === "pending") return "warning";
  if (status === "failed" || status === "rejected") return "danger";
  return "neutral";
}

/** 小节内的空态文案，避免每处重复写一段。 */
function Empty({ children }: { children: string }) {
  return <p className="mt-3 text-[12px] leading-relaxed text-ink-3">{children}</p>;
}

export default function UserDetail({
  detail,
  onClose,
  onDelete,
  deleting,
  onClearAvatar,
  clearingAvatar,
}: {
  detail: AdminUserDetail;
  onClose: () => void;
  onDelete: (userId: number) => void;
  deleting: boolean;
  onClearAvatar: (userId: number) => void;
  clearingAvatar: boolean;
}) {
  const reduce = useReducedMotion();
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [confirmingClearAvatar, setConfirmingClearAvatar] = useState(false);
  const user = detail.user;
  const maxAbsWeight = Math.max(
    ...detail.topicWeights.map((weight) => Math.abs(weight.weight)),
    0.01,
  );

  return (
    <motion.div
      initial={reduce ? false : { opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.4, ease: [0.16, 1, 0.3, 1] }}
      className="space-y-4"
    >
      <Panel className="card-holo">
        <div className="flex items-start justify-between gap-4">
          <div className="flex items-center gap-3">
            <UserAvatar
              userId={user?.id}
              nickname={user?.nickname}
              version={user?.avatarVersion}
              className="size-11"
              badgeClassName="bg-gradient-brand font-display text-lg font-semibold text-white"
            />
            <div>
              <p className="font-data text-[10px] uppercase tracking-[0.18em] text-ink-3">
                User #{user?.id}
              </p>
              <h2 className="font-display text-lg font-semibold text-ink">
                {user?.nickname ?? "未知用户"}
              </h2>
              {user?.isAdmin ? (
                <p className="mt-0.5 font-data text-[10px] font-semibold uppercase tracking-[0.16em] text-brand-ink">
                  Administrator
                </p>
              ) : null}
              <p className="mt-0.5 text-[11px] text-ink-3">
                注册于 {formatDateTime(user?.createdAt ?? null)}
                {user?.lastActiveAt
                  ? ` · 最后活跃 ${relativeTime(user.lastActiveAt)}`
                  : " · 尚无互动"}
              </p>
            </div>
          </div>
          <div className="flex shrink-0 flex-wrap justify-end gap-2">
            <button
              type="button"
              onClick={() => setConfirmingClearAvatar(true)}
              disabled={clearingAvatar || deleting || user?.avatarVersion == null}
              title={
                user?.avatarVersion == null
                  ? "该用户未设置头像"
                  : "清除头像，账号与其余数据不受影响"
              }
              className="rounded-lg border border-line-2/60 bg-surface-2/70 px-3 py-1.5 text-[12px] text-ink-2 transition-colors hover:border-brand/60 hover:text-brand-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand disabled:cursor-not-allowed disabled:opacity-50"
            >
              清除头像
            </button>
            <button
              type="button"
              onClick={() => setConfirmingDelete(true)}
              disabled={deleting || !user}
              className="rounded-lg border border-danger/35 bg-danger/5 px-3 py-1.5 text-[12px] text-danger transition-colors hover:border-danger/60 hover:bg-danger/10 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-danger disabled:cursor-not-allowed disabled:opacity-50"
            >
              删除用户
            </button>
            <button
              type="button"
              onClick={onClose}
              disabled={deleting}
              className="rounded-lg border border-line-2/60 bg-surface-2/70 px-3 py-1.5 text-[12px] text-ink-2 transition-colors hover:border-brand/60 hover:text-brand-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand disabled:cursor-not-allowed disabled:opacity-50"
            >
              返回列表
            </button>
          </div>
        </div>

        {confirmingClearAvatar && user ? (
          <div
            role="alert"
            className="mt-5 rounded-lg border border-line-2/60 bg-surface-2/70 px-4 py-3"
          >
            <p className="text-[13px] font-medium text-ink">
              确认清除用户“{user.nickname}”的头像？
            </p>
            <p className="mt-1 text-[12px] leading-relaxed text-ink-2">
              仅删除这张图片，账号与其余数据不受影响；该用户可以随时重新上传。
            </p>
            <div className="mt-3 flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => setConfirmingClearAvatar(false)}
                disabled={clearingAvatar}
                className="rounded-lg border border-line-2/60 px-3 py-1.5 text-[12px] text-ink-2 transition-colors hover:border-brand/60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand disabled:cursor-not-allowed disabled:opacity-50"
              >
                取消
              </button>
              <button
                type="button"
                onClick={() => {
                  onClearAvatar(user.id);
                  setConfirmingClearAvatar(false);
                }}
                disabled={clearingAvatar}
                className="rounded-lg bg-brand px-3 py-1.5 text-[12px] font-medium text-canvas transition-opacity hover:opacity-90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand disabled:cursor-not-allowed disabled:opacity-50"
              >
                {clearingAvatar ? "清除中…" : "确认清除"}
              </button>
            </div>
          </div>
        ) : null}

        {confirmingDelete && user ? (
          <div
            role="alert"
            className="mt-5 rounded-lg border border-danger/35 bg-danger/5 px-4 py-3"
          >
            <p className="text-[13px] font-medium text-danger">
              确认永久删除用户“{user.nickname}”？
            </p>
            <p className="mt-1 text-[12px] leading-relaxed text-ink-2">
              账号、历次登录记录及其全部个人数据都会被清除。此操作无法撤销。
            </p>
            <div className="mt-3 flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => setConfirmingDelete(false)}
                disabled={deleting}
                className="rounded-lg border border-line-2/60 px-3 py-1.5 text-[12px] text-ink-2 transition-colors hover:border-brand/60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand disabled:cursor-not-allowed disabled:opacity-50"
              >
                取消
              </button>
              <button
                type="button"
                onClick={() => onDelete(user.id)}
                disabled={deleting}
                className="rounded-lg bg-danger px-3 py-1.5 text-[12px] font-medium text-white transition-opacity hover:opacity-90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-danger disabled:cursor-not-allowed disabled:opacity-50"
              >
                {deleting ? "删除中…" : "确认永久删除"}
              </button>
            </div>
          </div>
        ) : null}

        <p className="mt-5 font-data text-[10px] uppercase tracking-[0.16em] text-ink-3">
          Site Visits · 站点访问
        </p>
        <div className="mt-2 grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-6">
          <StatTile
            label="页面 PV · 30天"
            value={String(user?.pageViewCount30d ?? 0)}
            tone="brand"
          />
          <StatTile label="会话 · 30天" value={String(user?.sessionCount30d ?? 0)} />
          <StatTile label="访问天数 · 30天" value={String(user?.visitActiveDays30d ?? 0)} />
          <StatTile
            label="保留期内最早"
            value={detail.firstVisitedAt ? relativeTime(detail.firstVisitedAt) : "从未"}
            hint={detail.firstVisitedAt ? formatDateTime(detail.firstVisitedAt) : undefined}
          />
          <StatTile
            label="最后留存访问"
            value={detail.lastVisitedAt ? relativeTime(detail.lastVisitedAt) : "从未"}
            hint={detail.lastVisitedAt ? formatDateTime(detail.lastVisitedAt) : undefined}
          />
          <StatTile
            label="最常访页面 · 30天"
            value={detail.topPath ? `${detail.topPath.pageViews} PV` : "—"}
            hint={detail.topPath?.path}
          />
        </div>

        <p className="mt-5 font-data text-[10px] uppercase tracking-[0.16em] text-ink-3">
          Content Engagement · 内容互动
        </p>
        <div className="mt-2 grid grid-cols-2 gap-2.5 sm:grid-cols-4 lg:grid-cols-8">
          <StatTile label="赞" value={String(user?.likeCount ?? 0)} tone="success" />
          <StatTile label="踩" value={String(user?.dislikeCount ?? 0)} tone="danger" />
          <StatTile label="原文去重" value={String(user?.clickCount ?? 0)} tone="brand" />
          <StatTile
            label="近30天原文打开"
            value={String(user?.originalOpenCount30d ?? 0)}
            tone="brand"
          />
          <StatTile
            label="近30天展开"
            value={String(user?.expandCount30d ?? 0)}
            tone="brand"
          />
          <StatTile label="收藏" value={String(user?.favoriteCount ?? 0)} />
          <StatTile label="评论" value={String(user?.commentCount ?? 0)} />
          <StatTile
            label="订阅源 / 检索"
            value={`${user?.sourceCount ?? 0} / ${user?.interestCount ?? 0}`}
          />
        </div>
      </Panel>

      {/* 逐日访问明细：只列有访问的站点日。 */}
      <Panel>
        <SectionTitle
          kicker="Visit History · 30 Days"
          title="逐日访问与页面分布"
          aside={
            <span className="font-data text-[11px] text-ink-3">
              {detail.visitHistory.length} 个访问日
            </span>
          }
        />
        {detail.visitHistory.length === 0 ? (
          <Empty>近30个站点日没有访问记录。</Empty>
        ) : (
          <TableScroll>
            <thead>
              <tr>
                <Th>日期</Th>
                <Th numeric>页面 PV</Th>
                <Th numeric>会话</Th>
              </tr>
            </thead>
            <tbody>
              {detail.visitHistory.map((entry) => (
                <tr key={entry.date}>
                  <Td>
                    <span className="whitespace-nowrap font-data text-[11px] tabular-nums text-ink-2">
                      {entry.date}
                    </span>
                  </Td>
                  <Td numeric>{entry.pageViews}</Td>
                  <Td numeric>{entry.sessions}</Td>
                </tr>
              ))}
            </tbody>
          </TableScroll>
        )}
        {user && user.topPaths30d.length > 0 ? (
          <div className="mt-4 border-t border-line pt-3">
            <p className="text-[11px] font-medium text-ink-2">常访页面</p>
            <ul className="mt-2 grid gap-x-5 gap-y-1.5 sm:grid-cols-2">
              {user.topPaths30d.map((entry) => (
                <li key={entry.path} className="flex items-baseline gap-3 text-[11px]">
                  <code
                    className="min-w-0 flex-1 truncate font-data text-ink-3"
                    title={entry.path}
                  >
                    {entry.path}
                  </code>
                  <span className="shrink-0 font-data tabular-nums text-ink-2">
                    {entry.pageViews} PV
                  </span>
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        <p className="mt-3 text-[11px] leading-relaxed text-ink-3">
          这里是页面访问；下方「历次登录 IP」只是认证审计，不等于每次访问。
        </p>
      </Panel>

      {/* 登录审计：每次成功注册或登录保留一行，同一 IP 不合并。 */}
      <Panel>
        <SectionTitle
          kicker="Login History"
          title="历次登录 IP"
          aside={
            <span className="font-data text-[11px] text-ink-3">
              {detail.loginHistory.length} 次
            </span>
          }
        />
        {detail.loginHistory.length === 0 ? (
          <Empty>还没有可用的登录记录。</Empty>
        ) : (
          <TableScroll>
            <thead>
              <tr>
                <Th>IP 地址</Th>
                <Th>登录时间</Th>
                <Th>距今</Th>
              </tr>
            </thead>
            <tbody>
              {detail.loginHistory.map((entry) => (
                <tr key={entry.id}>
                  <Td>
                    <span className="font-data text-[11px] tabular-nums text-ink-2">
                      {entry.ipAddress}
                    </span>
                  </Td>
                  <Td>
                    <span className="whitespace-nowrap font-data text-[11px] tabular-nums text-ink-3">
                      {formatDateTime(entry.loggedInAt)}
                    </span>
                  </Td>
                  <Td>
                    <span className="whitespace-nowrap text-[11px] text-ink-3">
                      {relativeTime(entry.loggedInAt)}
                    </span>
                  </Td>
                </tr>
              ))}
            </tbody>
          </TableScroll>
        )}
      </Panel>

      {/* LLM 画像文本 */}
      <Panel>
        <SectionTitle
          kicker="LLM Profile"
          title="画像文本"
          aside={
            <span className="font-data text-[11px] text-ink-3">
              {detail.profileText
                ? `更新于 ${relativeTime(user?.profileUpdatedAt ?? null)}`
                : "尚未生成"}
            </span>
          }
        />
        {detail.profileText ? (
          <p className="mt-3.5 text-[13px] leading-relaxed text-ink-2">
            {detail.profileText}
          </p>
        ) : (
          <Empty>
            累计 ≥20 条新反馈后才会生成画像文本。当前反馈游标：
          </Empty>
        )}
        {!detail.profileText ? (
          <p className="-mt-2 font-data text-[11px] text-ink-3">
            cursor = {detail.profileFeedbackCursor}
          </p>
        ) : null}
      </Panel>

      {/* 主题权重：正负双向 */}
      <Panel>
        <SectionTitle
          kicker="Topic Weights"
          title="主题权重"
          aside={<span className="font-data text-[11px] text-ink-3">EMA λ=0.2</span>}
        />
        {detail.topicWeights.length === 0 ? (
          <Empty>还没有带主题的反馈，因此没有权重。</Empty>
        ) : (
          <ul className="mt-4 space-y-2.5">
            {detail.topicWeights.map((weight) => (
              <li key={weight.topicId} className="flex items-center gap-3">
                <span
                  className="w-24 shrink-0 truncate text-[12px] text-ink-2 sm:w-40"
                  title={getTopicLabel(weight.topicId) ?? weight.topicId}
                >
                  {getTopicLabel(weight.topicId) ?? weight.topicId}
                </span>
                <DivergingBar value={weight.weight} max={maxAbsWeight} />
                <span
                  className={`w-14 shrink-0 text-right font-data text-[11px] tabular-nums ${
                    weight.weight >= 0 ? "text-ink-2" : "text-danger"
                  }`}
                >
                  {weight.weight >= 0 ? "+" : ""}
                  {weight.weight.toFixed(2)}
                </span>
                <span className="w-10 shrink-0 text-right font-data text-[11px] tabular-nums text-ink-3">
                  {weight.n}
                </span>
              </li>
            ))}
          </ul>
        )}
      </Panel>

      {/* 个人版逐日物化情况 */}
      <Panel>
        <SectionTitle
          kicker="Personal Editions"
          title="个人版物化情况"
          aside={
            <Legend
              entries={ORIGIN_KEYS.map((key) => ({
                key,
                label: ORIGIN_LABELS[key],
                color: ORIGIN_COLORS[key],
              }))}
            />
          }
        />
        {detail.editionHistory.length === 0 ? (
          <Empty>还没有为该用户物化过个人版（注册当天的日报生成之后才会有）。</Empty>
        ) : (
          <ul className="mt-4 space-y-3">
            {detail.editionHistory.map((edition) => (
              <li key={edition.reportDate}>
                <div className="flex items-center justify-between gap-3">
                  <span className="font-data text-[11px] tabular-nums text-ink-2">
                    {edition.reportDate}
                  </span>
                  <span className="flex items-center gap-2">
                    {!edition.isComplete ? (
                      <StatusBadge tone="warning">兼容模式</StatusBadge>
                    ) : null}
                    <span className="font-data text-[11px] tabular-nums text-ink-3">
                      {edition.itemCount} 条
                    </span>
                  </span>
                </div>
                <div className="mt-1.5">
                  <StackedBar
                    segments={ORIGIN_KEYS.map((key) => ({
                      key,
                      label: ORIGIN_LABELS[key],
                      value: edition.origins[key],
                      color: ORIGIN_COLORS[key],
                    }))}
                  />
                </div>
              </li>
            ))}
          </ul>
        )}
      </Panel>

      {/* 订阅源 */}
      <Panel>
        <SectionTitle
          kicker="Personal Sources"
          title="订阅源"
          aside={
            <span className="font-data text-[11px] text-ink-3">
              {detail.sources.length} 个
            </span>
          }
        />
        {detail.sources.length === 0 ? (
          <Empty>没有个人订阅源。</Empty>
        ) : (
          <TableScroll>
            <thead>
              <tr>
                <Th>名称</Th>
                <Th>类型</Th>
                <Th>状态</Th>
                <Th>到期</Th>
                <Th>添加时间</Th>
              </tr>
            </thead>
            <tbody>
              {detail.sources.map((source) => (
                <tr key={source.id}>
                  <Td className="max-w-[260px]">
                    <a
                      href={source.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="block truncate text-ink-2 hover:text-brand-ink"
                      title={source.url}
                    >
                      {source.name}
                    </a>
                  </Td>
                  <Td>
                    <span className="font-data text-[11px] text-ink-3">
                      {source.sourceType}
                    </span>
                  </Td>
                  <Td>
                    <StatusBadge tone={statusTone(source.status)}>
                      {source.status}
                    </StatusBadge>
                  </Td>
                  <Td>
                    <span className="font-data text-[11px] tabular-nums text-ink-3">
                      {source.expiresAt ? source.expiresAt.slice(0, 10) : "长期"}
                    </span>
                  </Td>
                  <Td numeric>{source.createdAt.slice(0, 10)}</Td>
                </tr>
              ))}
            </tbody>
          </TableScroll>
        )}
      </Panel>

      {/* 保存检索 */}
      {detail.interests.length > 0 ? (
        <Panel>
          <SectionTitle
            kicker="Saved Queries"
            title="保存检索"
            aside={
              <span className="font-data text-[11px] text-ink-3">
                {detail.interests.length} 项
              </span>
            }
          />
          <ul className="mt-4 space-y-3">
            {detail.interests.map((interest) => (
              <li
                key={interest.id}
                className="rounded-lg border border-line-2/50 bg-surface-2/30 px-3 py-2.5"
              >
                <div className="flex items-start justify-between gap-3">
                  <span className="text-[12px] font-medium text-ink-2">
                    {interest.name}
                  </span>
                  <StatusBadge tone={statusTone(interest.status)}>
                    {interest.kind} · {interest.status}
                  </StatusBadge>
                </div>
                <p className="mt-1 text-[11px] leading-relaxed text-ink-3">
                  {interest.rawText}
                </p>
                {interest.topicIds.length > 0 ? (
                  <p className="mt-1 font-data text-[10px] text-ink-3">
                    {interest.topicIds
                      .map((id) => getTopicLabel(id) ?? id)
                      .join(" · ")}
                  </p>
                ) : null}
              </li>
            ))}
          </ul>
        </Panel>
      ) : null}

      {/* 源请求记录 */}
      {detail.sourceRequests.length > 0 ? (
        <Panel>
          <SectionTitle
            kicker="Source Requests"
            title="信息源请求"
            aside={
              <span className="font-data text-[11px] text-ink-3">
                {detail.sourceRequests.length} 条
              </span>
            }
          />
          <TableScroll>
            <thead>
              <tr>
                <Th>名称</Th>
                <Th>类型</Th>
                <Th>状态</Th>
                <Th>回复</Th>
                <Th numeric>提交</Th>
              </tr>
            </thead>
            <tbody>
              {detail.sourceRequests.map((requestRow) => (
                <tr key={requestRow.id}>
                  <Td className="max-w-[220px]">
                    <span className="block truncate" title={requestRow.url ?? undefined}>
                      {requestRow.name}
                    </span>
                  </Td>
                  <Td>
                    <span className="font-data text-[11px] text-ink-3">
                      {requestRow.kind} · {requestRow.duration}
                    </span>
                  </Td>
                  <Td>
                    <StatusBadge tone={statusTone(requestRow.status)}>
                      {requestRow.status}
                    </StatusBadge>
                  </Td>
                  <Td className="max-w-[280px]">
                    <span className="block truncate text-ink-3" title={requestRow.reply ?? undefined}>
                      {requestRow.reply ?? "—"}
                    </span>
                  </Td>
                  <Td numeric>{requestRow.createdAt.slice(5, 10)}</Td>
                </tr>
              ))}
            </tbody>
          </TableScroll>
        </Panel>
      ) : null}

      {/* 最近反馈 */}
      <Panel>
        <SectionTitle
          kicker="Feedback Stream"
          title="最近反馈"
          aside={
            <Legend
              entries={[
                { key: "like", label: "赞", color: "var(--success)" },
                { key: "dislike", label: "踩", color: "var(--danger)" },
                { key: "click", label: "原文去重", color: "var(--brand)" },
              ]}
            />
          }
        />
        {detail.recentFeedback.length === 0 ? (
          <Empty>还没有任何反馈。</Empty>
        ) : (
          <ul className="mt-4 space-y-2.5">
            {detail.recentFeedback.map((entry) => {
              const style = SIGNAL_STYLE[entry.signal] ?? SIGNAL_STYLE.click;
              return (
                <li
                  key={`${entry.itemId}-${entry.signal}-${entry.createdAt}`}
                  className="flex items-start gap-2.5"
                >
                  <span
                    aria-hidden="true"
                    className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${style.dot}`}
                  />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[12px] text-ink-2" title={entry.title ?? entry.itemId}>
                      {entry.title ?? entry.itemId}
                    </span>
                    <span className="font-data text-[10px] text-ink-3">
                      {style.label} · {relativeTime(entry.createdAt)}
                      {entry.topicIds.length > 0
                        ? ` · ${entry.topicIds.map((id) => getTopicLabel(id) ?? id).join("/")}`
                        : ""}
                    </span>
                  </span>
                </li>
              );
            })}
          </ul>
        )}
      </Panel>

      {/* 评论 */}
      <Panel>
        <SectionTitle
          kicker="Comments"
          title="评论"
          aside={
            <span className="font-data text-[11px] text-ink-3">
              {detail.comments.length} 条
            </span>
          }
        />
        {detail.comments.length === 0 ? (
          <Empty>没有发表过评论。</Empty>
        ) : (
          <ul className="mt-4 space-y-3">
            {detail.comments.map((comment) => (
              <li
                key={comment.id}
                className="rounded-lg border border-line-2/50 bg-surface-2/30 px-3 py-2.5"
              >
                <div className="flex items-baseline justify-between gap-3">
                  <span
                    className="min-w-0 flex-1 truncate text-[11px] text-ink-3"
                    title={comment.itemTitle ?? comment.itemId}
                  >
                    {comment.itemTitle ?? comment.itemId}
                  </span>
                  <span className="shrink-0 font-data text-[10px] text-ink-3">
                    {comment.isReply ? "回复 · " : ""}
                    {relativeTime(comment.createdAt)}
                  </span>
                </div>
                <p className="mt-1.5 text-[12px] leading-relaxed text-ink-2">
                  {comment.body}
                </p>
              </li>
            ))}
          </ul>
        )}
      </Panel>

      {/* 收藏 */}
      {detail.favorites.length > 0 ? (
        <Panel>
          <SectionTitle
            kicker="Favorites"
            title="收藏"
            aside={
              <span className="font-data text-[11px] text-ink-3">
                {detail.favorites.length} 条
              </span>
            }
          />
          <ul className="mt-4 space-y-2">
            {detail.favorites.map((favorite) => (
              <li key={favorite.id} className="flex items-baseline gap-2">
                <span aria-hidden="true" className="text-[10px] text-gold">
                  ★
                </span>
                <a
                  href={favorite.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="min-w-0 flex-1 truncate text-[12px] text-ink-2 hover:text-brand-ink"
                  title={favorite.title}
                >
                  {favorite.title}
                </a>
                <span className="shrink-0 font-data text-[10px] text-ink-3">
                  {favorite.source ?? ""}
                </span>
              </li>
            ))}
          </ul>
        </Panel>
      ) : null}
    </motion.div>
  );
}
