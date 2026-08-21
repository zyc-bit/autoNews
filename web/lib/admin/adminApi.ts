// 管理员监控面板（/admin）的后端访问层。
//
// 与 lib/api.ts 分开是为了不让面板契约污染面向普通用户的主契约：面板是隐藏的
// 运维视图，字段多、嵌套深，且只有 /admin 页面消费。请求原语复用 api.ts 的
// request()，因此错误语义（ApiError、status=0 表示网络失败）与全站一致。
//
// 身份可来自管理员用户的 autonews_token，或共享口令签发的独立 HttpOnly
// cookie autonews_admin（见后端 src/autonews/web/admin.py）。
// 两个关键状态码约定：
//   404 = 本站未启用管理面板（.env 未配置 AUTO_NEWS_ADMIN_TOKEN）
//   401 = 已启用但未登录/会话失效
//
// 下面的 DTO 与 src/autonews/web/admin.py 产出的 camelCase 逐字段对齐，改动必须同步。

import { request, type ApiSiteNotice } from "../api";

// ---------- 站点状态 ----------

/** 单个文件的存在性与体积，用于展示 SQLite 库与前端静态产物的状态。 */
export type AdminFileState = {
  path: string;
  present: boolean;
  sizeBytes: number | null;
  modifiedAt: string | null;
};

/** 日报新鲜度：fresh ≤26h、stale ≤50h、missing 更久、none 表示库里没有任何 run。 */
export type AdminFreshness = "fresh" | "stale" | "missing" | "none";

/** 一次 run 的本地业务库落库结果。 */
export type AdminRunSync = {
  localdb: string | null;
  /** 落库状态是否来自磁盘上的日报 JSON；false 表示该日没有本地报告文件。 */
  fromReportJson: boolean;
};

export type AdminRun = {
  reportDate: string;
  runId: string;
  generatedAt: string | null;
  editionItems: number;
  markdownLength: number;
  briefLength: number;
  itemsSelected: number | null;
  recordsCollected: number | null;
  exploreItems: number | null;
  arxivRatio: number | null;
  maxArxivRatioTarget: number | null;
  sourcesTotal: number | null;
  sourcesOk: number | null;
  sourcesEmpty: number | null;
  /** 当次抓取失败的信源名单（运维最需要的一项）。 */
  sourcesFailed: string[];
  recordsByType: Record<string, number>;
  themes: string[];
  riskFlagCount: number;
  seenKeysLoaded: number | null;
  /** 管线各阶段计数（triage_scored / analyzed / deep_dives / reviews_* 等）。 */
  stageStats: Record<string, number>;
  sync: AdminRunSync;
  /** 按处理环节归类的错误信息，目前包含 localdb 落库错误。 */
  errors: Record<string, string>;
  /** 管线新增但面板尚未建模的 metadata 键名。 */
  extraKeys: string[];
};

export type AdminSite = {
  serverTime: string;
  /** 访问统计的 IANA 站点时区，用于 activity 自然日分桶。 */
  analyticsTimezone: string;
  freshness: AdminFreshness;
  latestRun: AdminRun | null;
  latestRunAgeHours: number | null;
  todayHasRun: boolean;
  /** activity 窗口里没有日报的日期。 */
  missingDates: string[];
  database: AdminFileState;
  databaseWal: AdminFileState;
  staticBuild: AdminFileState;
};

// ---------- 汇总与趋势 ----------

export type AdminTotals = {
  users: number;
  /** 已设置头像的用户数。 */
  avatars: number;
  /** 头像占用的总字节数（每人至多一张，上限 = 用户数 × 256 KB）。 */
  avatarBytes: number;
  items: number;
  runs: number;
  editionItems: number;
  userEditions: number;
  feedback: number;
  feedbackBySignal: Record<string, number>;
  /** 最近 30 天 append-only 阅读行为事件总数。 */
  interactionEvents30d: number;
  /** 最近 30 天阅读行为按 original_open / expand 分组。 */
  interactionEventsByType30d: Record<string, number>;
  /** 最近 30 个站点日的页面访问 PV。 */
  pageViews30d: number;
  /** 最近 30 个站点日的去重访客（注册用户或匿名访客）。 */
  uniqueVisitors30d: number;
  /** 最近 30 个站点日的会话数。 */
  sessions30d: number;
  registeredVisitors30d: number;
  anonymousVisitors30d: number;
  favorites: number;
  comments: number;
  notifications: number;
  topicWeights: number;
  canonicalSources: number;
  userSourcesByStatus: Record<string, number>;
  interestsByStatus: Record<string, number>;
  sourceRequestsByStatus: Record<string, number>;
};

/** 近 30 个站点日逐日访问与互动；日期按后端配置的站点时区聚合。 */
export type AdminActivityDay = {
  date: string;
  hasRun: boolean;
  runId: string | null;
  editionItems: number;
  feedback: number;
  /** 当日产生内容互动的注册用户，不是站点访客 UV。 */
  activeUsers: number;
  pageViews: number;
  uniqueVisitors: number;
  sessions: number;
  registeredVisitors: number;
  anonymousVisitors: number;
  originalOpens: number;
  expands: number;
  comments: number;
  personalEditions: number;
  completePersonalEditions: number;
};

export type AdminSourceHealth = {
  source: string;
  likes: number;
  dislikes: number;
  users: number;
  /** 好评率的 Wilson 下界，越低越可疑。 */
  wilsonLower: number;
  hint: string | null;
};

export type AdminTopItem = {
  id: string;
  title: string;
  url: string;
  source: string | null;
  reportDate: string | null;
  totalScore: number | null;
  likes: number;
  dislikes: number;
  clicks: number;
  originalOpens30d: number;
  expands30d: number;
  favorites: number;
  comments: number;
};

export type AdminTopPage = {
  path: string;
  pageViews: number;
  uniqueVisitors: number;
  sessions: number;
};

export type AdminComment = {
  id: number;
  userId: number;
  nickname: string | null;
  itemId: string;
  itemTitle: string | null;
  body: string;
  isReply: boolean;
  createdAt: string;
};

export type AdminPendingRequest = {
  id: number;
  userId: number;
  nickname: string | null;
  kind: string;
  name: string;
  url: string | null;
  note: string | null;
  duration: string;
  createdAt: string;
};

/** 配置快照：密钥类只暴露「是否已配置」的布尔值，绝不含任何 key/token 值。 */
export type AdminConfig = {
  openaiModel: string;
  agentReasoningEffort: string | null;
  agentConcurrency: number;
  agentMaxTokens: number;
  triageCap: number;
  maxArxivRatio: number;
  webExploreSlots: number;
  generalSearchProvider: string;
  envPermissionPolicy: string;
  personal: Record<string, number>;
  configured: Record<string, boolean>;
};

export type AdminOverview = {
  site: AdminSite;
  totals: AdminTotals;
  activity: AdminActivityDay[];
  runs: AdminRun[];
  sourceHealth: AdminSourceHealth[];
  topItems: AdminTopItem[];
  /** 近 30 个站点日按 PV 降序的页面。 */
  topPages30d: AdminTopPage[];
  recentComments: AdminComment[];
  pendingSourceRequests: AdminPendingRequest[];
  config: AdminConfig;
};

// ---------- 用户 ----------

export type AdminUserSummary = {
  id: number;
  nickname: string;
  isAdmin: boolean;
  /** 头像内容版本；null 表示未设置头像。 */
  avatarVersion: string | null;
  createdAt: string;
  lastActiveAt: string | null;
  lastActiveAgeHours: number | null;
  /** 站点访问与内容互动分开计算。下列字段均为近 30 个站点日。 */
  pageViewCount30d: number;
  sessionCount30d: number;
  visitActiveDays30d: number;
  lastVisitedAt: string | null;
  lastVisitAgeHours: number | null;
  topPaths30d: { path: string; pageViews: number }[];
  hasProfile: boolean;
  profileUpdatedAt: string | null;
  feedbackCount: number;
  likeCount: number;
  dislikeCount: number;
  /** 去重后的原文点击画像信号。 */
  clickCount: number;
  /** 最近 30 天原文打开事件总数。 */
  originalOpenCount30d: number;
  /** 最近 30 天条目展开事件总数。 */
  expandCount30d: number;
  favoriteCount: number;
  commentCount: number;
  sourceCount: number;
  interestCount: number;
  sourceRequestCount: number;
  pendingSourceRequestCount: number;
  topicWeightCount: number;
  latestEdition: {
    reportDate: string | null;
    itemCount: number | null;
    isComplete: boolean | null;
  } | null;
};

/** 名单外姓名的注册申请。列表端点默认只返回 pending 队列。 */
export type AdminRegistrationRequest = {
  id: number;
  nickname: string;
  ipAddress: string;
  status: "pending" | "approved" | "rejected";
  /** 该来源 IP 此前累计被拒绝的次数（达到 3 次后不再接收新申请）。 */
  rejectionCount: number;
  createdAt: string;
  resolvedAt: string | null;
};

/** 个人版的入选桶计数，键顺序与面板堆叠顺序一致。 */
export type AdminEditionOrigins = {
  core: number;
  profile: number;
  source: number;
  interest: number;
  explore: number;
};

export type AdminUserDetail = {
  user: AdminUserSummary | null;
  /** 该用户近 30 个站点日的访问日明细，无访问的日期不返回。 */
  visitHistory: {
    date: string;
    pageViews: number;
    sessions: number;
  }[];
  firstVisitedAt: string | null;
  lastVisitedAt: string | null;
  topPath: { path: string; pageViews: number } | null;
  /** 每次成功注册/登录各留一条，按时间倒序。 */
  loginHistory: {
    id: number;
    ipAddress: string;
    loggedInAt: string;
  }[];
  profileText: string | null;
  profileFeedbackCursor: number;
  topicWeights: { topicId: string; weight: number; n: number; updatedAt: string | null }[];
  recentFeedback: {
    itemId: string;
    title: string | null;
    signal: string;
    topicIds: string[];
    createdAt: string;
  }[];
  sources: {
    id: number;
    name: string;
    url: string;
    sourceType: string;
    language: string;
    status: string;
    expiresAt: string | null;
    createdAt: string;
  }[];
  interests: {
    id: number;
    kind: string;
    name: string;
    rawText: string;
    status: string;
    topicIds: string[];
    expiresAt: string | null;
    createdAt: string;
    updatedAt: string;
  }[];
  sourceRequests: {
    id: number;
    kind: string;
    name: string;
    url: string | null;
    note: string | null;
    duration: string;
    status: string;
    reply: string | null;
    createdAt: string;
    resolvedAt: string | null;
  }[];
  comments: {
    id: number;
    itemId: string;
    itemTitle: string | null;
    body: string;
    isReply: boolean;
    createdAt: string;
  }[];
  favorites: { id: string; title: string; url: string; source: string | null }[];
  editionHistory: {
    reportDate: string;
    isComplete: boolean;
    itemCount: number;
    generatedAt: string | null;
    baseRunId: string | null;
    origins: AdminEditionOrigins;
  }[];
};

// ---------- 社区帖子 ----------

export type AdminBoardSort = "latest" | "popular";

/** 管理列表里的作者快照；昵称与头像版本随帖子一起返回，避免额外查询用户列表。 */
export type AdminBoardAuthor = {
  id: number | null;
  nickname: string | null;
  avatarVersion: string | null;
};

/**
 * 社区帖子管理列表项。管理员列表刻意不携带回复正文，删除确认只需要回复总数；
 * 完整讨论仍从公开的帖子详情页查看。
 */
export type AdminBoardPost = {
  id: number;
  title: string | null;
  body: string;
  userId: number;
  nickname: string;
  avatarVersion: string | null;
  createdAt: string;
  updatedAt: string;
  replyCount: number;
  author: AdminBoardAuthor;
  replies: [];
};

export type AdminBoardPostPage = {
  posts: AdminBoardPost[];
  total: number;
  nextCursor: string | null;
};

// ---------- 全员消息 ----------

/** 管理员群发完成后的摘要。recipientCount 是发送时实际写入的用户数。 */
export type AdminMessageBroadcastResult = {
  ok: boolean;
  broadcastId: string;
  recipientCount: number;
  createdAt: string;
};

/** 管理员更新后的站点浮窗通知；与公开读取接口共用同一份 DTO。 */
export type AdminSiteNotice = ApiSiteNotice;

// ---------- 请求函数 ----------

export function adminLogin(token: string): Promise<{ ok: boolean; expiresIn: number }> {
  return request("POST", "/api/admin/session", { token });
}

export function adminLogout(): Promise<{ ok: boolean }> {
  return request("DELETE", "/api/admin/session");
}

export function getAdminOverview(): Promise<AdminOverview> {
  return request("GET", "/api/admin/overview");
}

export function listAdminUsers(): Promise<{ users: AdminUserSummary[] }> {
  return request("GET", "/api/admin/users");
}

export function getAdminUser(userId: number): Promise<AdminUserDetail> {
  return request("GET", `/api/admin/users/${userId}`);
}

export function deleteAdminUser(userId: number): Promise<{ ok: boolean }> {
  return request("DELETE", `/api/admin/users/${userId}`);
}

/** 审核动作：清除某用户的头像，账号与其余数据不受影响。幂等。 */
export function clearAdminUserAvatar(userId: number): Promise<{ ok: boolean }> {
  return request("DELETE", `/api/admin/users/${userId}/avatar`);
}

export function listAdminRegistrationRequests(): Promise<{
  requests: AdminRegistrationRequest[];
}> {
  return request("GET", "/api/admin/registration-requests");
}

export function approveAdminRegistrationRequest(
  requestId: number,
): Promise<{ ok: boolean; registrationRequest: AdminRegistrationRequest }> {
  return request("POST", `/api/admin/registration-requests/${requestId}/approve`);
}

export function rejectAdminRegistrationRequest(
  requestId: number,
): Promise<{ ok: boolean; registrationRequest: AdminRegistrationRequest }> {
  return request("POST", `/api/admin/registration-requests/${requestId}/reject`);
}

/** 管理员社区帖子列表；cursor 是后端签发的不透明游标，前端只负责原样回传。 */
export function listAdminBoardPosts(options?: {
  sort?: AdminBoardSort;
  cursor?: string | null;
  limit?: number;
  signal?: AbortSignal;
}): Promise<AdminBoardPostPage> {
  const params = new URLSearchParams();
  params.set("sort", options?.sort ?? "latest");
  params.set("limit", String(options?.limit ?? 20));
  if (options?.cursor) params.set("cursor", options.cursor);
  return request("GET", `/api/admin/board/posts?${params.toString()}`, undefined, {
    signal: options?.signal,
  });
}

/** 管理员可删除任意成员的主题；服务端会同时清理该主题下的全部回复。 */
export function deleteAdminBoardPost(postId: number): Promise<{ ok: boolean }> {
  return request("DELETE", `/api/admin/board/posts/${encodeURIComponent(String(postId))}`);
}

/** 向当前所有用户的站内信箱投递一条管理员消息。 */
export function broadcastAdminMessage(body: {
  title: string;
  content: string;
}): Promise<AdminMessageBroadcastResult> {
  return request("POST", "/api/admin/notifications/broadcast", body);
}

/** 保存站点浮窗通知；内容实际变化时服务端生成一个需要重新确认的新版本。 */
export function updateAdminSiteNotice(
  content: string,
  expectedRevision: number,
): Promise<AdminSiteNotice> {
  return request("PUT", "/api/admin/site-notice", { content, expectedRevision });
}
