// 数据查询层：对外函数签名稳定，组件无需关心数据来源；
// 内部全部走内网后端 /api（lib/api.ts），并在边界处把契约的 camelCase
// 字段映射回前端视图模型（snake_case，见 lib/types.ts）。

import {
  ApiError,
  boardNotificationPostId,
  getLatestBrief as apiGetLatestBrief,
  getSignal as apiGetSignal,
  listFavorites as apiListFavorites,
  listNotifications as apiListNotifications,
  listSignals as apiListSignals,
  markNotificationsRead as apiMarkNotificationsRead,
  type ApiComment,
  type ApiNotification,
  type ApiSignalDetail,
  type ApiSignalSummary,
} from "../api";
import type {
  BriefRun,
  FeedbackSignal,
  Item,
  ItemComment,
  ItemSummary,
  Notification,
} from "./types";

export const PAGE_SIZE = 15;

/** 信号列表排序：global = 全体热度；personal = 按个人画像重排（需登录）。 */
export type SignalSort = "global" | "personal";

export type DataQueryErrorKind = "configuration" | "database" | "network";

/** 查询失败不会再被伪装为空数据；调用方可按 kind/code 展示可操作的错误态。 */
export class DataQueryError extends Error {
  readonly kind: DataQueryErrorKind;
  readonly code?: string;

  constructor(message: string, kind: DataQueryErrorKind, code?: string, options?: ErrorOptions) {
    super(message, options);
    this.name = "DataQueryError";
    this.kind = kind;
    this.code = code;
  }
}

type ErrorLike = { message?: unknown; code?: unknown };

function errorLike(value: unknown): ErrorLike {
  return typeof value === "object" && value !== null ? (value as ErrorLike) : {};
}

export function normalizeQueryError(error: unknown, operation = "读取数据"): DataQueryError {
  if (error instanceof DataQueryError) return error;
  if (error instanceof ApiError) {
    const kind: DataQueryErrorKind = error.status === 0 ? "network" : "database";
    const code = error.status > 0 ? String(error.status) : undefined;
    return new DataQueryError(`${operation}失败：${error.message}`, kind, code, { cause: error });
  }
  const fields = errorLike(error);
  const message = typeof fields.message === "string" ? fields.message : String(error);
  const code = typeof fields.code === "string" ? fields.code : undefined;
  const kind: DataQueryErrorKind = code ? "database" : "network";
  return new DataQueryError(`${operation}失败：${message}`, kind, code, { cause: error });
}

export function queryErrorMessage(error: unknown): string {
  const normalized = normalizeQueryError(error);
  if (normalized.kind === "configuration") {
    return "后端接口地址未配置，请检查 NEXT_PUBLIC_API_BASE 设置。";
  }
  const suffix = normalized.code ? `（${normalized.code}）` : "";
  return `${normalized.message}${suffix}`;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function nonEmptyString(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value : null;
}

function isFeedbackSignal(value: unknown): value is FeedbackSignal {
  return value === "like" || value === "dislike";
}

// ---------- 契约 DTO → 前端视图模型 ----------

function mapSummary(d: ApiSignalSummary): ItemSummary {
  return {
    id: d.id,
    report_date: d.reportDate,
    rank: d.rank ?? null,
    title: d.title,
    title_zh: d.titleZh ?? null,
    summary_zh: d.summaryZh ?? null,
    category: d.category ?? null,
    url: d.url,
    source: d.source ?? null,
    source_type: d.sourceType ?? null,
    image_url: d.imageUrl ?? null,
    image_alt: d.imageAlt ?? null,
    image_source: d.imageSource ?? null,
    published_at: d.publishedAt ?? null,
    topic_ids: d.topicIds ?? null,
    total_score: d.totalScore ?? null,
    key_points: d.keyPoints ?? null,
    explore: Boolean(d.explore),
    like_count: d.likeCount ?? 0,
    dislike_count: d.dislikeCount ?? 0,
    favorite_count: d.favoriteCount ?? 0,
    comment_count: d.commentCount ?? 0,
    comment_preview: (d.commentPreview ?? []).map(mapComment),
    my_feedback: (d.myFeedback ?? []).filter(isFeedbackSignal),
    is_favorite: Boolean(d.isFavorite),
    personal: Boolean(d.personal),
    personal_origin: d.personalOrigin ?? null,
    personalization_reasons: d.personalizationReasons ?? [],
  };
}

function mapComment(d: ApiComment): ItemComment {
  return {
    id: d.id,
    nickname: d.nickname,
    body: d.body,
    created_at: d.createdAt,
    parent_id: d.parentId ?? null,
    reply_to_nickname: d.replyToNickname ?? null,
    user_id: d.userId,
    avatar_version: d.avatarVersion ?? null,
  };
}

function mapNotification(d: ApiNotification): Notification {
  const common = {
    id: d.id,
    title: d.title,
    content: d.content,
    metadata: d.metadata,
    created_at: d.createdAt,
    read_at: d.readAt ?? null,
  };
  switch (d.type) {
    case "comment_reply":
      return {
        ...common,
        type: d.type,
        item_id: d.itemId,
        item_title: d.itemTitle ?? null,
        from_nickname: d.fromNickname,
        excerpt: d.excerpt,
        comment_id: d.commentId,
      };
    case "board_reply":
      return {
        ...common,
        type: d.type,
        post_id: boardNotificationPostId(d),
        item_title: d.itemTitle ?? null,
        from_nickname: d.fromNickname,
        excerpt: d.excerpt,
        comment_id: d.commentId,
      };
    case "announcement":
    case "source_no_update":
      return { ...common, type: d.type };
    default: {
      const unsupported: never = d;
      return unsupported;
    }
  }
}

function mapDetail(d: ApiSignalDetail): Item {
  return {
    ...mapSummary(d),
    summary: null, // 契约不提供英文摘要
    body_zh: d.bodyZh ?? null,
    authors: d.authors ?? null,
    doi: d.doi ?? null,
    arxiv_id: d.arxivId ?? null,
    evidence_urls: d.evidenceUrls ?? null,
    reasons: d.reasons ?? null,
    risk_flags: d.riskFlags ?? null,
    score: d.score ?? null,
    analysis_confidence: d.analysisConfidence ?? null,
    comments: (d.comments ?? []).map(mapComment),
  };
}

// ---------- 查询函数 ----------

/**
 * 按游标翻页拉取条目（最新在前）。cursor 为 null 表示第一页；
 * hasMore 由 nextCursor 是否为空直接得出，替代旧版「本页取满」的近似判断。
 */
export async function listSignalsPage(
  cursor: string | null,
  opts?: { sort?: SignalSort },
): Promise<{ items: ItemSummary[]; nextCursor: string | null; hasMore: boolean }> {
  try {
    const params = new URLSearchParams({ sort: opts?.sort ?? "global", limit: String(PAGE_SIZE) });
    if (cursor) params.set("cursor", cursor);
    const data = await apiListSignals(params);
    const items = data.items.map(mapSummary);
    return { items, nextCursor: data.nextCursor ?? null, hasMore: data.nextCursor != null };
  } catch (error) {
    throw normalizeQueryError(error, "加载信号列表");
  }
}

/** 我的收藏条目（登录态下由后端给出完整列表，不再受翻页窗口限制）。 */
export async function listFavoriteSignals(): Promise<ItemSummary[]> {
  try {
    const data = await apiListFavorites();
    return data.items.map(mapSummary);
  } catch (error) {
    throw normalizeQueryError(error, "加载收藏");
  }
}

/** 我的站内信（最新在前）与未读数，cursor 为后续页的不透明游标。 */
export async function listNotifications(options?: {
  cursor?: string | null;
  limit?: number;
}): Promise<{
  notifications: Notification[];
  unreadCount: number;
  nextCursor: string | null;
}> {
  try {
    const data = await apiListNotifications(options);
    return {
      notifications: data.notifications.map(mapNotification),
      unreadCount: data.unreadCount,
      nextCursor: data.nextCursor ?? null,
    };
  } catch (error) {
    throw normalizeQueryError(error, "加载通知");
  }
}

/** 通知标已读；不传 ids 表示全部标已读。 */
export async function markNotificationsRead(ids?: number[]): Promise<void> {
  try {
    await apiMarkNotificationsRead(ids);
  } catch (error) {
    throw normalizeQueryError(error, "标记通知已读");
  }
}

/** 单条信号的全部字段（含 body_zh 深度解读与评论），选中时按需加载。 */
export async function getSignal(id: string): Promise<Item | null> {
  try {
    return mapDetail(await apiGetSignal(id));
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return null;
    throw normalizeQueryError(error, "加载信号详情");
  }
}

/** 最新日报；后端 404 表示还没有任何一次成功运行。 */
export async function getLatestBrief(): Promise<BriefRun | null> {
  try {
    const row = await apiGetLatestBrief();
    const metadata = isRecord(row.metadata) ? row.metadata : null;
    const briefZh = nonEmptyString(row.briefZh);
    return {
      report_date: String(row.reportDate),
      run_id: String(row.runId),
      generated_at: String(row.generatedAt),
      // 契约没有独立 since 字段，旧数据里它在 metadata 里，尽力回填。
      since: nonEmptyString(metadata?.since),
      brief_zh: briefZh,
      summary_markdown: nonEmptyString(row.summaryMarkdown),
      metadata,
    };
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return null;
    throw normalizeQueryError(error, "加载每日速递");
  }
}

/**
 * 某天 edition 的完整入选条目（「今日精选」全量列表）：契约没有按日期取条目的专用
 * 端点，这里沿信号列表向下翻页，收集目标日期的条目；登录态可请求 personal，
 * 直接保留后端画像排序与个人订阅合并后的顺序，游客则使用全局 rank 顺序。
 * 遇到更早日期即停。只有最新一天的速递会走到这里，通常一两个翻页就收齐；
 * 页数上限兜底防止异常游标导致死循环。
 */
export async function getBriefPicks(
  reportDate: string,
  sort: SignalSort = "global",
): Promise<ItemSummary[]> {
  try {
    const picks: ItemSummary[] = [];
    let cursor: string | null = null;
    for (let page = 0; page < 10; page += 1) {
      const params = new URLSearchParams({ sort, limit: String(PAGE_SIZE) });
      if (cursor) params.set("cursor", cursor);
      const data = await apiListSignals(params);
      let reachedOlder = false;
      for (const item of data.items.map(mapSummary)) {
        if (item.report_date === reportDate) {
          picks.push(item);
        } else if (item.report_date < reportDate) {
          reachedOlder = true;
          break;
        }
      }
      if (reachedOlder || data.nextCursor == null) break;
      cursor = data.nextCursor;
    }
    // personal 的返回顺序已经由后端画像权重 + 冷启动收缩计算完成，不能再用全局 rank 覆盖。
    if (sort === "global") {
      picks.sort((a, b) => (a.rank ?? Number.MAX_SAFE_INTEGER) - (b.rank ?? Number.MAX_SAFE_INTEGER));
    }
    return picks;
  } catch (error) {
    throw normalizeQueryError(error, "加载今日精选");
  }
}
