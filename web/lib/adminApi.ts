// 管理员监控面板（/admin）的后端访问层。
//
// 与 lib/api.ts 分开是为了不让面板契约污染面向普通用户的主契约：面板是隐藏的
// 运维视图，字段多、嵌套深，且只有 /admin 页面消费。请求原语复用 api.ts 的
// request()，因此错误语义（ApiError、status=0 表示网络失败）与全站一致。
//
// 身份可来自管理员用户的 autonews_token，或共享口令签发的独立 HttpOnly
// cookie autonews_admin（见后端 src/autonews/admin.py）。
// 两个关键状态码约定：
//   404 = 本站未启用管理面板（.env 未配置 AUTO_NEWS_ADMIN_TOKEN）
//   401 = 已启用但未登录/会话失效
//
// 下面的 DTO 与 src/autonews/admin.py 产出的 camelCase 逐字段对齐，改动必须同步。

import { request } from "./api";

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

/** 一次 run 的落库与外部同步结果。内部标识（node/document token、Base 记录 id）
 *  刻意不下发，只保留状态、动作与可点击的 Wiki 文档链接。 */
export type AdminRunSync = {
  localdb: string | null;
  larkBase: string | null;
  larkBaseAction: string | null;
  larkWiki: string | null;
  larkWikiAction: string | null;
  larkWikiUrl: string | null;
  /** 同步状态是否来自磁盘上的日报 JSON；false 表示该日没有本地报告文件。 */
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
  /** 按 localdb / larkBase / larkWiki 归类的错误信息。 */
  errors: Record<string, string>;
  /** 管线新增但面板尚未建模的 metadata 键名。 */
  extraKeys: string[];
};

export type AdminSite = {
  serverTime: string;
  freshness: AdminFreshness;
  latestRun: AdminRun | null;
  latestRunAgeHours: number | null;
  todayHasRun: boolean;
  /** 近 14 天里没有日报的日期。 */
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
  favorites: number;
  comments: number;
  notifications: number;
  topicWeights: number;
  canonicalSources: number;
  userSourcesByStatus: Record<string, number>;
  interestsByStatus: Record<string, number>;
  sourceRequestsByStatus: Record<string, number>;
};

/** 近 14 天逐日活跃度；日期为 UTC 日历日，与日报 reportDate 同基准。 */
export type AdminActivityDay = {
  date: string;
  hasRun: boolean;
  runId: string | null;
  editionItems: number;
  feedback: number;
  activeUsers: number;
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
  favorites: number;
  comments: number;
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
  larkTimezone: string;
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
  hasProfile: boolean;
  profileUpdatedAt: string | null;
  feedbackCount: number;
  likeCount: number;
  dislikeCount: number;
  clickCount: number;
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

// ---------- 全员消息 ----------

/** 管理员群发完成后的摘要。recipientCount 是发送时实际写入的用户数。 */
export type AdminMessageBroadcastResult = {
  ok: boolean;
  broadcastId: string;
  recipientCount: number;
  createdAt: string;
};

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

/** 向当前所有用户的站内信箱投递一条管理员消息。 */
export function broadcastAdminMessage(body: {
  title: string;
  content: string;
}): Promise<AdminMessageBroadcastResult> {
  return request("POST", "/api/admin/notifications/broadcast", body);
}
