import { getSupabase } from "./supabase";
import { ITEM_SUMMARY_COLUMNS, type Item, type ItemSummary, type Run } from "./types";

export const PAGE_SIZE = 15;

/**
 * 翻页拉取条目（可选按主题筛选），最新在前，不做天数/条数上限——分页本身已经限住了单次查询量。
 * page 从 0 开始；hasMore 按「本页是否取满」判断，卡在整页边界时多一次空查询，换取不用单独 count。
 */
export async function listSignalsPage(
  page: number,
  topicId?: string,
): Promise<{ items: ItemSummary[]; hasMore: boolean }> {
  const supabase = getSupabase();
  if (!supabase) return { items: [], hasMore: false };
  const from = page * PAGE_SIZE;
  const to = from + PAGE_SIZE - 1;
  let query = supabase.from("items").select(ITEM_SUMMARY_COLUMNS.join(","));
  if (topicId) query = query.contains("topic_ids", [topicId]);
  const { data, error } = await query
    .order("report_date", { ascending: false })
    .order("published_at", { ascending: false, nullsFirst: false })
    .order("id", { ascending: false })
    .range(from, to);
  if (error || !data) return { items: [], hasMore: false };
  const items = data as unknown as ItemSummary[];
  return { items, hasMore: items.length === PAGE_SIZE };
}

/** 按 id 批量取条目（收藏用）：不受翻页窗口限制，收藏过的条目永远能找到。 */
export async function listSignalsByIds(ids: string[]): Promise<ItemSummary[]> {
  const supabase = getSupabase();
  if (!supabase || ids.length === 0) return [];
  const { data, error } = await supabase
    .from("items")
    .select(ITEM_SUMMARY_COLUMNS.join(","))
    .in("id", ids)
    .order("report_date", { ascending: false })
    .order("published_at", { ascending: false, nullsFirst: false });
  if (error || !data) return [];
  return data as unknown as ItemSummary[];
}

/** 单条信号的全部字段（含 body_zh 深度解读），选中时按需加载。 */
export async function getSignal(id: string): Promise<Item | null> {
  const supabase = getSupabase();
  if (!supabase) return null;
  const { data, error } = await supabase
    .from("items")
    .select("*")
    .eq("id", id)
    .maybeSingle();
  if (error || !data) return null;
  return data as Item;
}

/** 最新一天的速递（顶部摘要卡用）。 */
export async function getLatestBrief(): Promise<Run | null> {
  const supabase = getSupabase();
  if (!supabase) return null;
  const { data, error } = await supabase
    .from("runs")
    .select("*")
    .order("report_date", { ascending: false })
    .limit(1)
    .maybeSingle();
  if (error || !data) return null;
  return data as Run;
}
