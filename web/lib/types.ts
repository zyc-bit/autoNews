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

export type Run = {
  report_date: string; // 纯日历日 YYYY-MM-DD（date）：显示用 formatDate，不做时区偏移
  run_id: string;
  generated_at: string; // 精确时刻（timestamptz）
  since: string | null;
  item_limit: number | null;
  dry_run: boolean;
  topics: string[] | null;
  summary_markdown: string | null;
  metadata: Record<string, unknown> | null;
  created_at: string; // 精确时刻（timestamptz）
};
