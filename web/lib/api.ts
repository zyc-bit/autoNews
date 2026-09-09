// 内网后端 /api 的统一访问层。
// - 默认同源（空前缀）：浏览器请求同源 /api/*，由后端 FastAPI 托管静态产物并提供接口。
// - NEXT_PUBLIC_API_BASE 仅在前后端分离时（如本地 next dev 连远端后端）覆盖前缀，
//   是构建期内联的环境变量，内网部署留空即可。
// - 全部请求带 credentials: "same-origin"，身份靠 HttpOnly cookie（autonews_token）。
//
// 本文件的 DTO 类型与后端 API 契约逐字段对齐（camelCase），字段名改动必须与后端同步。

const API_BASE = (process.env.NEXT_PUBLIC_API_BASE ?? "").replace(/\/+$/, "");

/** Browser event emitted when an ordinary user-authenticated request returns
 * 401. The auth provider listens and replaces the page with its mandatory
 * login gate; admin/session probes and the initial /api/me check are excluded
 * because they have independent/expected authentication semantics. */
export const USER_AUTH_REQUIRED_EVENT = "autonews:user-auth-required";

function requestPath(path: string): string {
  try {
    return new URL(path, "http://autonews.invalid").pathname;
  } catch {
    return path.split(/[?#]/, 1)[0];
  }
}

function notifyUserAuthRequired(path: string): void {
  if (typeof window === "undefined") return;
  const pathname = requestPath(path);
  if (
    pathname === "/api/me" ||
    pathname === "/api/users" ||
    pathname === "/api/analytics/page-view" ||
    pathname === "/api/admin/session" ||
    pathname.startsWith("/api/admin/")
  ) {
    return;
  }
  window.dispatchEvent(new Event(USER_AUTH_REQUIRED_EVENT));
}

/** HTTP 层错误：status=0 表示网络层失败（请求根本没发出去/无响应）。 */
export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string, options?: ErrorOptions) {
    super(message, options);
    this.name = "ApiError";
    this.status = status;
  }
}

export function isApiError(error: unknown, status?: number): error is ApiError {
  return error instanceof ApiError && (status === undefined || error.status === status);
}

/** 内部请求原语。导出仅供 admin/adminApi.ts 复用（共享 ApiError 与同源凭据语义）。 */
export async function request<T>(
  method: string,
  path: string,
  body?: unknown,
  options?: { signal?: AbortSignal },
): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, {
      method,
      credentials: "same-origin",
      // API responses are live SQLite views; manual admin refresh and profile
      // reloads must never be satisfied from a browser/proxy HTTP cache.
      cache: method === "GET" ? "no-store" : undefined,
      headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: options?.signal,
    });
  } catch (cause) {
    throw new ApiError(0, "无法连接后端服务", { cause });
  }
  if (!res.ok) {
    if (res.status === 401) notifyUserAuthRequired(path);
    // FastAPI 的错误体一般是 {detail: string}；取不到就用状态码兜底。
    let detail = "";
    try {
      const data: unknown = await res.json();
      if (typeof data === "object" && data !== null) {
        const d = (data as Record<string, unknown>).detail;
        if (typeof d === "string") detail = d;
      }
    } catch {
      // 非 JSON 错误体，忽略
    }
    throw new ApiError(res.status, detail || `HTTP ${res.status}`);
  }
  return (await res.json()) as T;
}

// ---------- 契约 DTO（与后端字段名完全一致） ----------

/** 当前全站强制通知；revision 在管理员修改正文后单调递增。 */
export type ApiSiteNotice = {
  content: string;
  revision: number;
  updatedAt: string;
};

export type ApiUser = {
  id: number;
  nickname: string;
  isAdmin: boolean;
  /** 头像内容版本（sha256 前缀）；null 表示未设置头像。配合 avatarUrl() 使用。 */
  avatarVersion: string | null;
  createdAt: string;
};
export type ApiUserStats = { feedbackCount: number; favoriteCount: number };
export type ApiMeResponse = { user: ApiUser; stats: ApiUserStats };

/** 名单外姓名提交后返回的待审核申请；此时不会创建登录会话。 */
export type ApiRegistrationRequest = {
  id: number;
  nickname: string;
  status: "pending";
  createdAt: string;
};

/** 旧账号或刚创建的白名单账号需要再次确认密码后才能取得会话。 */
export type ApiPasswordSetupRequired = {
  passwordSetupRequired: {
    nickname: string;
  };
};

export type ApiLoginResponse =
  | ApiMeResponse
  | { registrationRequest: ApiRegistrationRequest }
  | ApiPasswordSetupRequired;

export type ApiBriefLatest = {
  reportDate: string | null;
  runId: string;
  generatedAt: string;
  briefZh: string | null;
  summaryMarkdown: string | null;
  metadata: Record<string, unknown> | null;
};

export type ApiSignalSummary = {
  id: string;
  title: string;
  titleZh: string | null;
  summaryZh: string | null;
  url: string;
  source: string | null;
  sourceType: string | null;
  imageUrl: string | null;
  imageAlt: string | null;
  imageSource: string | null;
  publishedAt: string | null;
  category: string | null;
  topicIds: string[] | null;
  totalScore: number | null;
  rank: number | null;
  reportDate: string;
  keyPoints: string[] | null;
  explore: boolean;
  likeCount: number;
  dislikeCount: number;
  favoriteCount: number;
  /** 该条目的评论总数（含回复）。 */
  commentCount: number;
  /** 首页直接展示的最新评论预览；服务端保证最多三条。 */
  commentPreview?: ApiComment[];
  myFeedback: string[];
  isFavorite: boolean;
  /** 该条目来自本人具体源或保存检索。 */
  personal: boolean;
  /** 完整个人日报中的入选桶。 */
  personalOrigin?: "core" | "profile" | "source" | "interest" | "explore" | null;
  /** 可解释的订阅/检索命中原因。 */
  personalizationReasons?: string[];
};

export type ApiComment = {
  /** 评论 id（后端 SQLite 自增主键，JSON number）。 */
  id: number;
  /** 作者 id；前端用它拼同源头像地址。 */
  userId: number;
  nickname: string;
  /** 作者头像版本；null 表示未设置头像。 */
  avatarVersion: string | null;
  body: string;
  createdAt: string;
  /** 父评论 id（与 id 同型）；顶层评论为 null。 */
  parentId: number | null;
  /** 被回复者昵称；顶层评论为 null。 */
  replyToNickname: string | null;
};

type ApiNotificationBase = {
  id: number;
  title: string;
  content: string;
  metadata: Record<string, unknown>;
  createdAt: string;
  /** 未读为 null；已读为读取时刻。 */
  readAt: string | null;
};

/** 评论回复通知：保留条目和评论定位字段，点击后可回到原信号。 */
export type ApiCommentReplyNotification = ApiNotificationBase & {
  type: "comment_reply";
  itemId: string;
  itemTitle: string | null;
  /** 触发通知的人（回复者）昵称。 */
  fromNickname: string;
  /** 回复正文摘要（截取开头）。 */
  excerpt: string;
  /** 触发通知的那条回复评论 id。 */
  commentId: number;
};

/** 留言板回复通知；主题定位只信任 metadata.postId 的运行时校验结果。 */
export type ApiBoardReplyNotification = ApiNotificationBase & {
  type: "board_reply";
  itemId: null;
  itemTitle: string | null;
  /** 触发通知的人（回复者）昵称；旧数据异常时可能缺失。 */
  fromNickname: string | null;
  excerpt: string | null;
  /** 触发通知的留言板回复 id；缺失时仍可定位到主题。 */
  commentId: number | null;
  metadata: Record<string, unknown> & {
    postId: unknown;
    parentId?: unknown;
    parentReplyId?: unknown;
    targetType?: unknown;
  };
};

/** 系统投递的信箱消息：管理员公告或订阅源无更新提醒。 */
export type ApiSystemNotification = ApiNotificationBase & {
  type: "announcement" | "source_no_update";
  itemId: null;
  itemTitle: null;
  fromNickname: null;
  excerpt: null;
  commentId: null;
};

/** 站内信箱的可辨识联合，type 决定可用的定位字段。 */
export type ApiNotification =
  | ApiCommentReplyNotification
  | ApiBoardReplyNotification
  | ApiSystemNotification;

/**
 * 从不受信任的通知 metadata 中解析留言板主题 id。
 * JSON number 与仅含十进制数字的字符串都兼容，其余值一律拒绝。
 */
export function boardNotificationPostId(
  notification: ApiBoardReplyNotification,
): number | null {
  const metadata: unknown = notification.metadata;
  if (typeof metadata !== "object" || metadata === null) return null;
  const raw = (metadata as Record<string, unknown>).postId;
  const value =
    typeof raw === "number"
      ? raw
      : typeof raw === "string" && /^[1-9]\d*$/.test(raw)
        ? Number(raw)
        : Number.NaN;
  return Number.isSafeInteger(value) && value > 0 ? value : null;
}

export type ApiSignalDetail = ApiSignalSummary & {
  bodyZh: string | null;
  authors: string[] | null;
  doi: string | null;
  arxivId: string | null;
  evidenceUrls: string[] | null;
  reasons: string[] | null;
  riskFlags: string[] | null;
  analysisConfidence: number | null;
  score: Record<string, number> | null;
  comments: ApiComment[];
};

/** 留言板回复。与条目评论分开建模，避免把留言板的数字 id 当成信号 id。 */
export type ApiBoardReply = {
  id: number;
  postId: number;
  userId: number;
  nickname: string;
  avatarVersion: string | null;
  body: string;
  createdAt: string;
  parentId: number | null;
  replyToNickname: string | null;
  /** Optional nested author object retained by the board API for shared clients. */
  author?: { id: number | null; nickname: string | null; avatarVersion: string | null };
};

/** 留言板主题；列表接口可按需带 replies，详情展开时无需再次猜测字段。 */
export type ApiBoardPost = {
  id: number;
  title: string | null;
  body: string;
  userId: number;
  nickname: string;
  avatarVersion: string | null;
  createdAt: string;
  /** 最近一次主题或回复活动时间。 */
  updatedAt: string;
  replyCount: number;
  replies?: ApiBoardReply[];
  /** Optional nested author object retained by the board API for shared clients. */
  author?: { id: number | null; nickname: string | null; avatarVersion: string | null };
};

export type ApiProfile = {
  nickname: string;
  profileText: string | null;
  topicWeights: { topicId: string; weight: number; n: number }[];
  stats: {
    feedbackCount: number;
    likeCount: number;
    dislikeCount: number;
    /** 去重后的原文点击画像信号（同一用户、同一条目只计一次）。 */
    clickCount: number;
    /** 最近 30 天原文打开事件总数（不去重）。 */
    originalOpenCount30d: number;
    /** 最近 30 天条目展开事件总数（不去重）。 */
    expandCount30d: number;
    favoriteCount: number;
  };
  recentFeedback: { itemId: string; title: string; signal: string; createdAt: string }[];
};

/** 用户提交的信息源订阅请求（kind 与后端枚举一致）。 */
export type ApiSourceRequest = {
  id: number;
  kind: "wechat" | "site" | "conference" | "topic" | "other";
  name: string;
  url: string | null;
  note: string | null;
  duration: "long" | "temp";
  status: "pending" | "resolved" | "rejected";
  reply: string | null;
  createdAt: string;
  resolvedAt: string | null;
};

/** 已入本人信息源的订阅条目（只影响本人的「我的专属内容」）。 */
export type ApiUserSource = {
  id: number;
  name: string;
  url: string;
  sourceType: string;
  language: string;
  status: "active" | "failed" | "expired" | "removed";
  expiresAt: string | null;
  createdAt: string;
};

/** 用户用自然语言建立的持续检索订阅。 */
export type ApiInterestSubscription = {
  id: number;
  kind: "conference" | "topic" | "other";
  name: string;
  rawText: string;
  query: {
    query?: string;
    include_terms?: string[];
    exclude_terms?: string[];
    entities?: string[];
    venue?: string[];
    [key: string]: unknown;
  };
  topicIds: string[];
  status: "active" | "failed" | "expired" | "removed";
  weight: number | null;
  expiresAt: string | null;
  createdAt: string;
  updatedAt: string;
};

// ---------- 端点 ----------

/** 当前全站强制通知；公开读取，客户端据 revision 判断本机是否已读。 */
export function getSiteNotice(): Promise<ApiSiteNotice> {
  return request("GET", "/api/site-notice");
}

/**
 * 密码登录：已有用户校验密码；尚未设密的旧用户/白名单新用户先返回确认步骤；
 * 名单外姓名返回待审核申请且不会保存密码或创建登录会话。
 */
export function login(
  nickname: string,
  password: string,
  passwordConfirmation?: string,
): Promise<ApiLoginResponse> {
  return request("POST", "/api/users", {
    nickname,
    password,
    ...(passwordConfirmation === undefined ? {} : { passwordConfirmation }),
  });
}

/** 当前身份；未登录抛 ApiError(401)。 */
export function getMe(): Promise<ApiMeResponse> {
  return request("GET", "/api/me");
}

/** 最新日报；无数据抛 ApiError(404)。 */
export function getLatestBrief(): Promise<ApiBriefLatest> {
  return request("GET", "/api/brief/latest");
}

export function listSignals(params: URLSearchParams): Promise<{ items: ApiSignalSummary[]; nextCursor: string | null }> {
  return request("GET", `/api/signals?${params.toString()}`);
}

/** 条目详情（含正文与评论）；不存在抛 ApiError(404)。 */
export function getSignal(id: string): Promise<ApiSignalDetail> {
  return request("GET", `/api/signals/${encodeURIComponent(id)}`);
}

/** 👍/👎 反馈；like/dislike 互斥由服务端处理。需登录。 */
export function postFeedback(
  itemId: string,
  signal: "like" | "dislike",
  on: boolean,
): Promise<{ ok: boolean; myFeedback: string[] }> {
  return request("POST", "/api/feedback", { itemId, signal, on });
}

/**
 * 访问/阅读事件上报使用 keepalive，确保路由切换、打开新页面或离开
 * 当前页时请求仍有机会完成。与普通 request() 一样，网络错误和
 * non-2xx 都抛 ApiError，调用方可选择记录或忽略。
 */
async function trackEvent(
  path: "/api/click" | "/api/expand" | "/api/analytics/page-view",
  body: Record<string, string>,
): Promise<void> {
  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, {
      method: "POST",
      credentials: "same-origin",
      keepalive: true,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  } catch (cause) {
    throw new ApiError(0, "无法连接后端服务", { cause });
  }

  if (!res.ok) {
    if (res.status === 401) notifyUserAuthRequired(path);
    let detail = "";
    try {
      const data: unknown = await res.json();
      if (typeof data === "object" && data !== null) {
        const value = (data as Record<string, unknown>).detail;
        if (typeof value === "string") detail = value;
      }
    } catch {
      // 非 JSON 错误体，使用状态码兜底。
    }
    throw new ApiError(res.status, detail || `HTTP ${res.status}`);
  }
}

/** 记录原文打开；服务端同时维护去重画像信号与原始事件计数。 */
export function trackClick(itemId: string): Promise<void> {
  return trackEvent("/api/click", { itemId });
}

/** 记录条目从折叠态变为展开态。 */
export function trackExpand(itemId: string): Promise<void> {
  return trackEvent("/api/expand", { itemId });
}

/**
 * 记录一次页面访问。eventId 由浏览器每次生成，供服务端幂等去重；
 * path 只含路由 pathname，不上报查询串或页面内容。
 */
export function trackPageView(eventId: string, path: string): Promise<void> {
  return trackEvent("/api/analytics/page-view", { eventId, path });
}

/** 我的收藏列表。需登录。 */
export function listFavorites(): Promise<{ items: ApiSignalSummary[] }> {
  return request("GET", "/api/favorites");
}

/** 收藏/取消收藏。需登录。 */
export function setFavorite(itemId: string, on: boolean): Promise<{ ok: boolean; isFavorite: boolean }> {
  return request("POST", "/api/favorites", { itemId, on });
}

export function listComments(itemId: string): Promise<{ comments: ApiComment[] }> {
  return request("GET", `/api/comments?itemId=${encodeURIComponent(itemId)}`);
}

/** 发表评论；parentId 传入时回复同条目下的指定评论（评论 id 为 number）。需登录。 */
export function postComment(
  itemId: string,
  body: string,
  parentId?: number | null,
): Promise<{ comment: ApiComment }> {
  return request("POST", "/api/comments", { itemId, body, parentId: parentId ?? null });
}

/**
 * 留言板主题列表。游客可以阅读；sort=popular 按互动热度排序，latest 为最新优先。
 * 游标保持不透明，前端只负责原样回传。
 */
export function listBoardPosts(options?: {
  sort?: "latest" | "popular";
  cursor?: string | null;
  limit?: number;
  /** 首页摘要无需下载每个主题的完整回复正文。默认 true，保留留言板行为。 */
  includeReplies?: boolean;
  /** 允许低频轮询在组件卸载或超时时取消请求。 */
  signal?: AbortSignal;
}): Promise<{
  posts: ApiBoardPost[];
  total: number;
  nextCursor: string | null;
}> {
  const params = new URLSearchParams();
  if (options?.sort) params.set("sort", options.sort);
  if (options?.cursor) params.set("cursor", options.cursor);
  if (options?.limit !== undefined) params.set("limit", String(options.limit));
  if (options?.includeReplies !== undefined) {
    params.set("includeReplies", String(options.includeReplies));
  }
  const query = params.toString();
  return request(
    "GET",
    `/api/board${query ? `?${query}` : ""}`,
    undefined,
    { signal: options?.signal },
  );
}

/** 发布留言板主题。需登录。title 可留空，正文由服务端做长度/安全校验。 */
export function createBoardPost(title: string | null, body: string): Promise<{ post: ApiBoardPost }> {
  return request("POST", "/api/board/posts", { title: title?.trim() || null, body });
}

/** 回复留言板主题。需登录。 */
export function createBoardReply(
  postId: number,
  body: string,
  parentId?: number | null,
): Promise<{ reply: ApiBoardReply }> {
  return request("POST", `/api/board/posts/${encodeURIComponent(postId)}/replies`, {
    body,
    parentId: parentId ?? null,
  });
}

/** 拉取单个主题（含完整回复），供深链接/增量展开的客户端使用。 */
export function getBoardPost(postId: number): Promise<{ post: ApiBoardPost }> {
  return request("GET", `/api/board/posts/${encodeURIComponent(postId)}`);
}

/** 仅拉取单个主题的回复列表；留言板列表通常已经携带 replies。 */
export function listBoardReplies(postId: number): Promise<{ replies: ApiBoardReply[] }> {
  return request("GET", `/api/board/posts/${encodeURIComponent(postId)}/replies`);
}

/** 删除本人发布的主题（服务端同时删除该主题下的回复）。需登录。 */
export function deleteBoardPost(postId: number): Promise<{ ok: boolean }> {
  return request("DELETE", `/api/board/posts/${encodeURIComponent(postId)}`);
}

/** 删除本人发布的一条回复。需登录。 */
export function deleteBoardReply(replyId: number): Promise<{ ok: boolean }> {
  return request("DELETE", `/api/board/replies/${encodeURIComponent(replyId)}`);
}

/** 我的站内信（最新在前）与未读数，使用不透明游标翻页。需登录。 */
export function listNotifications(options?: {
  cursor?: string | null;
  limit?: number;
}): Promise<{
  notifications: ApiNotification[];
  unreadCount: number;
  /** 兼容旧空信箱响应：首页为空时服务端可省略该键。 */
  nextCursor?: string | null;
}> {
  const params = new URLSearchParams();
  if (options?.cursor) params.set("cursor", options.cursor);
  if (options?.limit !== undefined) params.set("limit", String(options.limit));
  const query = params.toString();
  return request("GET", `/api/notifications${query ? `?${query}` : ""}`);
}

/** 只拉取未读数，供顶栏角标低成本轮询。需登录。 */
export function getNotificationsUnreadCount(): Promise<{ unreadCount: number }> {
  return request("GET", "/api/notifications/unread-count");
}

/** 通知标已读；不传 ids 表示全部标已读。需登录。 */
export function markNotificationsRead(ids?: number[]): Promise<{ ok: boolean }> {
  return request("POST", "/api/notifications/read", { ids: ids ?? null });
}

/** 个人画像；未登录抛 ApiError(401)。 */
export function getMyProfile(): Promise<ApiProfile> {
  return request("GET", "/api/profile/me");
}

/**
 * 头像地址：同源 `/api/users/{id}/avatar`，`?v` 是内容版本。
 * 版本命中时服务端下发一年 immutable 缓存，因此换图后 URL 必然变化。
 * 这里而不是后端拼 URL：API_BASE 是构建期内联的前缀，后端并不知道它存在。
 */
export function avatarUrl(userId: number | string, version: string): string {
  const id = encodeURIComponent(String(userId));
  return `${API_BASE}/api/users/${id}/avatar?v=${encodeURIComponent(version)}`;
}

/**
 * 上传头像。dataBase64 是客户端已归一化（居中裁方 + 256×256 + WebP/JPEG）
 * 的标准 base64，不带 data URL 前缀；服务端按字节嗅探类型，不信客户端声明。
 * 每人只保留一张，上传即覆盖旧图。需登录。
 */
export function uploadMyAvatar(
  dataBase64: string,
): Promise<{ ok: boolean; avatarVersion: string }> {
  return request("POST", "/api/profile/avatar", { dataBase64 });
}

/** 删除头像，回退到昵称首字徽章；幂等。需登录。 */
export function deleteMyAvatar(): Promise<{ ok: boolean; avatarVersion: null }> {
  return request("DELETE", "/api/profile/avatar");
}

/** 提交信息源订阅请求；未登录抛 ApiError(401)。 */
export function postSourceRequest(body: {
  kind: ApiSourceRequest["kind"];
  name: string;
  url?: string;
  note?: string;
  duration: ApiSourceRequest["duration"];
}): Promise<{ request: ApiSourceRequest }> {
  return request("POST", "/api/source-requests", body);
}

/** 我的订阅请求记录（最新在前）。需登录。 */
export function listMySourceRequests(): Promise<{ requests: ApiSourceRequest[] }> {
  return request("GET", "/api/source-requests/mine");
}

/** 我的个人订阅源列表。需登录。 */
export function listMySources(): Promise<{ sources: ApiUserSource[] }> {
  return request("GET", "/api/sources/mine");
}

/** 移除我的某个订阅源；不存在抛 ApiError(404)。需登录。 */
export function deleteMySource(id: number): Promise<{ ok: boolean }> {
  return request("DELETE", `/api/sources/mine/${id}`);
}

/** 我的自然语言持续检索。需登录。 */
export function listMyInterests(): Promise<{ interests: ApiInterestSubscription[] }> {
  return request("GET", "/api/interests/mine");
}

/** 移除一个持续检索。需登录。 */
export function deleteMyInterest(id: number): Promise<{ ok: boolean }> {
  return request("DELETE", `/api/interests/mine/${id}`);
}
