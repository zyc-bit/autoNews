// 前端视图模型：字段名保持 snake_case（组件不感知后端 camelCase 契约，
// 由 lib/queries.ts 在边界处做映射）。字段集合与后端 /api 契约对齐。

export type Score = {
  relevance?: number;
  novelty?: number;
  credibility?: number;
  impact?: number;
  total?: number;
};

export type FeedbackSignal = "like" | "dislike";

export type ItemComment = {
  id: number; // 后端自增主键
  nickname: string;
  body: string;
  created_at: string; // 精确时刻（ISO）：按北京时间显示
  // 契约始终返回（顶层评论为 null）；可选是因为组件手工构造评论对象时允许缺省
  parent_id?: number | null; // 父评论 id；顶层评论为 null
  reply_to_nickname?: string | null; // 被回复者昵称；顶层评论为 null
  user_id?: number; // 作者 id；用于拼同源头像地址
  avatar_version?: string | null; // 作者头像版本；null 表示未设置头像
};

type NotificationBase = {
  id: number;
  title: string;
  content: string;
  metadata: Record<string, unknown>;
  created_at: string; // 精确时刻（ISO）
  read_at: string | null; // 未读为 null
};

/** 回复提醒：可回到触发通知的信号条目。 */
export type CommentReplyNotification = NotificationBase & {
  type: "comment_reply";
  item_id: string;
  item_title: string | null;
  from_nickname: string; // 回复者昵称
  excerpt: string; // 回复正文摘要
  comment_id: number; // 触发通知的回复评论 id
};

/** 留言板互动提醒；post_id 为 null 表示收到无法安全定位的旧/异常元数据。 */
export type BoardReplyNotification = NotificationBase & {
  type: "board_reply";
  post_id: number | null;
  item_title: string | null;
  from_nickname: string | null;
  excerpt: string | null;
  comment_id: number | null;
};

/** 系统投递的公告或订阅状态消息。 */
export type SystemNotification = NotificationBase & {
  type: "announcement" | "source_no_update";
};

export type Notification =
  | CommentReplyNotification
  | BoardReplyNotification
  | SystemNotification;

export type Item = {
  id: string;
  report_date: string; // 纯日历日 YYYY-MM-DD：显示用 formatDate，不做时区偏移
  rank: number | null;
  title: string;
  summary: string | null; // 契约未提供英文摘要，保留字段恒为 null（中英切换按钮的兼容判断用）
  title_zh: string | null;
  summary_zh: string | null;
  category: string | null;
  body_zh: string | null;
  url: string;
  source: string | null;
  source_type: string | null;
  /** 信息源声明的远程代表图；前端仅直连无凭据的 HTTPS URL。 */
  image_url: string | null;
  /** 图片替代文本；缺失时图片按装饰图处理。 */
  image_alt: string | null;
  /** 图片提取路径（如 rss / hf_thumbnail / og / arxiv_figure），用于选择展示方式。 */
  image_source: string | null;
  published_at: string | null; // 精确时刻（带偏移）：按北京时间显示
  authors: string[] | null;
  doi: string | null;
  arxiv_id: string | null;
  topic_ids: string[] | null;
  evidence_urls: string[] | null;
  reasons: string[] | null;
  risk_flags: string[] | null;
  score: Score | null;
  total_score: number | null;
  analysis_confidence: number | null;
  key_points: string[] | null;
  /** 探索位条目（低于阈值的随机插入，防反馈收敛死），UI 显示「探索」标签。 */
  explore: boolean;
  like_count: number;
  dislike_count: number;
  favorite_count: number;
  /** 该条目的评论总数（含回复）。 */
  comment_count: number;
  /** 首页列表直接展示的最新评论预览；最多三条。 */
  comment_preview?: ItemComment[];
  my_feedback: FeedbackSignal[];
  is_favorite: boolean;
  /** 该条目来自本人亲自填写的订阅源/保存检索，UI 显示「我的订阅」/「我的检索」角标。 */
  personal: boolean;
  /** 当日个人版的入选桶，全局/历史条目可为 null；profile 桶显示「为我推荐」角标，core 无角标。 */
  personal_origin: "core" | "profile" | "source" | "interest" | "explore" | null;
  /** 明确订阅或保存检索的命中理由。 */
  personalization_reasons: string[];
  /** 仅详情接口返回；列表态为 undefined。 */
  comments?: ItemComment[];
};

/**
 * 列表/精选用的轻量字段（body_zh、reasons 等大字段选中后由 getSignal 按需取）。
 * 反馈计数与我的反馈状态也随列表下发，行内 👍/👎 按钮直接可用。
 */
export type ItemSummary = Pick<
  Item,
  | "id"
  | "report_date"
  | "rank"
  | "title"
  | "title_zh"
  | "summary_zh"
  | "category"
  | "url"
  | "source"
  | "source_type"
  | "image_url"
  | "image_alt"
  | "image_source"
  | "published_at"
  | "topic_ids"
  | "total_score"
  | "key_points"
  | "explore"
  | "like_count"
  | "dislike_count"
  | "favorite_count"
  | "comment_count"
  | "comment_preview"
  | "my_feedback"
  | "is_favorite"
  | "personal"
  | "personal_origin"
  | "personalization_reasons"
>;

/** 详情视图：列表已有的轻量字段 + 按需加载的全字段（未加载完成时缺省）。 */
export type ItemView = ItemSummary & Partial<Item>;

export type Run = {
  report_date: string; // 纯日历日 YYYY-MM-DD：显示用 formatDate，不做时区偏移
  run_id: string;
  generated_at: string; // 精确时刻
  since: string | null;
  item_limit: number | null;
  dry_run: boolean;
  topics: string[] | null;
  brief_zh: string | null;
  summary_markdown: string | null;
  metadata: Record<string, unknown> | null;
  created_at: string; // 精确时刻
};

/** 首页日报只需要的轻量字段；契约无 since 字段，由 metadata.since 尽力回填。 */
export type BriefRun = Pick<
  Run,
  "report_date" | "run_id" | "generated_at" | "since" | "brief_zh" | "summary_markdown" | "metadata"
>;
