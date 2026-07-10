// 与 supabase/schema.sql 的 runs / items 表对应的前端类型。

export type Score = {
  relevance?: number;
  novelty?: number;
  credibility?: number;
  impact?: number;
  total?: number;
};

export type Item = {
  id: string;
  report_date: string; // 纯日历日 YYYY-MM-DD（date）：显示用 formatDate，不做时区偏移
  rank: number | null;
  title: string;
  summary: string | null;
  title_zh: string | null;
  summary_zh: string | null;
  category: string | null;
  body_zh: string | null;
  url: string;
  source: string | null;
  source_type: string | null;
  published_at: string | null; // 精确时刻（timestamptz，带偏移）：按北京时间显示
  authors: string[] | null;
  doi: string | null;
  arxiv_id: string | null;
  topic_ids: string[] | null;
  evidence_urls: string[] | null;
  reasons: string[] | null;
  risk_flags: string[] | null;
  score: Score | null;
  total_score: number | null;
  created_at: string; // 精确时刻（timestamptz）
};

// 列表查询只取这些轻量列（body_zh / summary / reasons 等大字段选中后由 getSignal 按需取）。
// 数组与 ItemSummary 通过 (typeof ...)[number] 保持同步，增删列改这里即可。
export const ITEM_SUMMARY_COLUMNS = [
  "id",
  "report_date",
  "title",
  "title_zh",
  "summary_zh",
  "category",
  "url",
  "source",
  "published_at",
  "created_at",
  "total_score",
] as const;

export type ItemSummary = Pick<Item, (typeof ITEM_SUMMARY_COLUMNS)[number]>;

/** 详情视图：列表已有的轻量字段 + 按需加载的全字段（未加载完成时缺省）。 */
export type ItemView = ItemSummary & Partial<Item>;

export type Run = {
  report_date: string; // 纯日历日 YYYY-MM-DD（date）：显示用 formatDate，不做时区偏移
  run_id: string;
  generated_at: string; // 精确时刻（timestamptz）
  since: string | null;
  item_limit: number | null;
  dry_run: boolean;
  topics: string[] | null;
  brief_zh: string | null;
  summary_markdown: string | null;
  metadata: Record<string, unknown> | null;
  created_at: string; // 精确时刻（timestamptz）
};

/** 首页日报只需要的轻量字段；summary_markdown 仅为旧数据兼容时按需回填。 */
export type BriefRun = Pick<
  Run,
  "report_date" | "run_id" | "generated_at" | "since" | "brief_zh" | "summary_markdown" | "metadata"
>;
