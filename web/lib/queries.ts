import { getSupabase } from "./supabase";
import {
  ITEM_SUMMARY_COLUMNS,
  type BriefRun,
  type Item,
  type ItemSummary,
} from "./types";

export const PAGE_SIZE = 15;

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
  const fields = errorLike(error);
  const message = typeof fields.message === "string" ? fields.message : String(error);
  const code = typeof fields.code === "string" ? fields.code : undefined;
  const kind: DataQueryErrorKind = code ? "database" : "network";
  return new DataQueryError(`${operation}失败：${message}`, kind, code, { cause: error });
}

export function queryErrorMessage(error: unknown): string {
  const normalized = normalizeQueryError(error);
  if (normalized.kind === "configuration") {
    return "Supabase 尚未配置，请检查 web/.env.local 后重启服务。";
  }
  const suffix = normalized.code ? `（${normalized.code}）` : "";
  return `${normalized.message}${suffix}`;
}

function requireSupabase() {
  const supabase = getSupabase();
  if (!supabase) {
    throw new DataQueryError(
      "缺少 NEXT_PUBLIC_SUPABASE_URL 或 NEXT_PUBLIC_SUPABASE_ANON_KEY",
      "configuration",
    );
  }
  return supabase;
}

function isMissingEditionTable(error: unknown): boolean {
  const fields = errorLike(error);
  const code = typeof fields.code === "string" ? fields.code : "";
  const message = typeof fields.message === "string" ? fields.message : "";
  return (
    (code === "42P01" || code === "PGRST200" || code === "PGRST205") &&
    message.includes("edition_items")
  );
}

type EditionItemRow = {
  report_date: string;
  item: ItemSummary | ItemSummary[] | null;
};

function summariesFromEditions(data: unknown): ItemSummary[] {
  const rows = (data ?? []) as EditionItemRow[];
  const summaries: ItemSummary[] = [];
  for (const row of rows) {
    const nested = Array.isArray(row.item) ? row.item[0] : row.item;
    if (nested) summaries.push({ ...nested, report_date: row.report_date });
  }
  return summaries;
}

async function listLegacySignalsPage(page: number, topicId?: string) {
  const supabase = requireSupabase();
  const from = page * PAGE_SIZE;
  const to = from + PAGE_SIZE - 1;
  let query = supabase.from("items").select(ITEM_SUMMARY_COLUMNS.join(","));
  if (topicId) query = query.contains("topic_ids", [topicId]);
  const { data, error } = await query
    .order("report_date", { ascending: false })
    .order("published_at", { ascending: false, nullsFirst: false })
    .order("id", { ascending: false })
    .range(from, to);
  if (error) throw error;
  return (data ?? []) as unknown as ItemSummary[];
}

/**
 * 翻页拉取条目（可选按主题筛选），最新在前，不做天数/条数上限——分页本身已经限住了单次查询量。
 * page 从 0 开始；hasMore 按「本页是否取满」判断，卡在整页边界时多一次空查询，换取不用单独 count。
 */
export async function listSignalsPage(
  page: number,
  topicId?: string,
): Promise<{ items: ItemSummary[]; hasMore: boolean }> {
  try {
    const supabase = requireSupabase();
    const from = page * PAGE_SIZE;
    const to = from + PAGE_SIZE - 1;
    let query = supabase
      .from("edition_items")
      .select(`report_date,item:items!inner(${ITEM_SUMMARY_COLUMNS.join(",")})`);
    if (topicId) query = query.contains("items.topic_ids", [topicId]);
    const { data, error } = await query
      .order("report_date", { ascending: false })
      .order("rank", { ascending: true })
      .order("item_id", { ascending: true })
      .range(from, to);
    if (error && !isMissingEditionTable(error)) throw error;
    const items = error
      ? await listLegacySignalsPage(page, topicId)
      : summariesFromEditions(data);
    return { items, hasMore: items.length === PAGE_SIZE };
  } catch (error) {
    throw normalizeQueryError(error, "加载信号列表");
  }
}

/** 按 id 批量取条目（收藏用）：不受翻页窗口限制，收藏过的条目永远能找到。 */
export async function listSignalsByIds(ids: string[]): Promise<ItemSummary[]> {
  if (ids.length === 0) return [];
  try {
    const supabase = requireSupabase();
    const editions = await supabase
      .from("edition_items")
      .select(`report_date,item:items!inner(${ITEM_SUMMARY_COLUMNS.join(",")})`)
      .in("item_id", ids)
      .order("report_date", { ascending: false })
      .order("rank", { ascending: true });
    if (editions.error && !isMissingEditionTable(editions.error)) throw editions.error;
    if (editions.error) {
      const legacy = await supabase
        .from("items")
        .select(ITEM_SUMMARY_COLUMNS.join(","))
        .in("id", ids)
        .order("report_date", { ascending: false })
        .order("published_at", { ascending: false, nullsFirst: false });
      if (legacy.error) throw legacy.error;
      return (legacy.data ?? []) as unknown as ItemSummary[];
    }

    const unique = new Map<string, ItemSummary>();
    for (const item of summariesFromEditions(editions.data)) {
      if (!unique.has(item.id)) unique.set(item.id, item);
    }
    return [...unique.values()];
  } catch (error) {
    throw normalizeQueryError(error, "加载收藏");
  }
}

/** 单条信号的全部字段（含 body_zh 深度解读），选中时按需加载。 */
export async function getSignal(id: string): Promise<Item | null> {
  try {
    const supabase = requireSupabase();
    const { data, error } = await supabase
      .from("items")
      .select("*")
      .eq("id", id)
      .maybeSingle();
    if (error) throw error;
    return data ? (data as Item) : null;
  } catch (error) {
    throw normalizeQueryError(error, "加载信号详情");
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function nonEmptyString(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value : null;
}

function isMissingBriefColumn(error: unknown): boolean {
  const fields = errorLike(error);
  const message = typeof fields.message === "string" ? fields.message : "";
  return message.includes("brief_zh");
}

/**
 * 最新日报优先读取 brief_zh / metadata.brief_zh，不随首屏下载大体积导出 Markdown。
 * 旧 schema 没有 brief_zh 列时自动降级；旧记录也没有结构化导读时才按日期补取 Markdown。
 */
export async function getLatestBrief(): Promise<BriefRun | null> {
  try {
    const supabase = requireSupabase();
    let row: Record<string, unknown> | null = null;
    const latest = await supabase
      .from("runs")
      .select("report_date,run_id,generated_at,since,brief_zh,metadata")
      .order("report_date", { ascending: false })
      .limit(1)
      .maybeSingle();

    if (latest.error && !isMissingBriefColumn(latest.error)) throw latest.error;
    if (latest.error) {
      const legacy = await supabase
        .from("runs")
        .select("report_date,run_id,generated_at,since,metadata")
        .order("report_date", { ascending: false })
        .limit(1)
        .maybeSingle();
      if (legacy.error) throw legacy.error;
      row = legacy.data as Record<string, unknown> | null;
    } else {
      row = latest.data as Record<string, unknown> | null;
    }
    if (!row) return null;

    const metadata = isRecord(row.metadata) ? row.metadata : null;
    const structuredBrief = nonEmptyString(row.brief_zh) ?? nonEmptyString(metadata?.brief_zh);
    let summaryMarkdown = structuredBrief;
    if (!summaryMarkdown) {
      const legacyMarkdown = await supabase
        .from("runs")
        .select("summary_markdown")
        .eq("report_date", String(row.report_date))
        .maybeSingle();
      if (legacyMarkdown.error) throw legacyMarkdown.error;
      summaryMarkdown = nonEmptyString(legacyMarkdown.data?.summary_markdown);
    }

    return {
      report_date: String(row.report_date),
      run_id: String(row.run_id),
      generated_at: String(row.generated_at),
      since: nonEmptyString(row.since),
      brief_zh: structuredBrief,
      summary_markdown: summaryMarkdown,
      metadata,
    };
  } catch (error) {
    throw normalizeQueryError(error, "加载每日速递");
  }
}

/**
 * 某天 edition 的完整入选条目（「今日精选」全量列表，含 summary_zh 摘要）：只在速递详情页
 * 展开时按需拉取，避免速递卡片/首屏就下载全部条目。复用列表页同款轻量列
 * （ITEM_SUMMARY_COLUMNS），不含 body_zh 深度解读全文——点进具体条目后仍走 getSignal 按需加载。
 */
export async function getBriefPicks(reportDate: string): Promise<ItemSummary[]> {
  try {
    const supabase = requireSupabase();
    const { data, error } = await supabase
      .from("edition_items")
      .select(`report_date,item:items!inner(${ITEM_SUMMARY_COLUMNS.join(",")})`)
      .eq("report_date", reportDate)
      .order("rank", { ascending: true });
    if (error && !isMissingEditionTable(error)) throw error;
    if (error) {
      // 旧 schema 没有 edition_items 表：退化为按 report_date 直接查 items，按总分近似还原精选顺序。
      const legacy = await supabase
        .from("items")
        .select(ITEM_SUMMARY_COLUMNS.join(","))
        .eq("report_date", reportDate)
        .order("total_score", { ascending: false, nullsFirst: false });
      if (legacy.error) throw legacy.error;
      return (legacy.data ?? []) as unknown as ItemSummary[];
    }
    return summariesFromEditions(data);
  } catch (error) {
    throw normalizeQueryError(error, "加载今日精选");
  }
}
