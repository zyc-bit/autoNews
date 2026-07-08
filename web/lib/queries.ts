import { getSupabase } from "./supabase";
import { ITEM_SUMMARY_COLUMNS, type Item, type ItemSummary, type Run } from "./types";

/**
 * 跨天信号流：最近 days 天的条目，最新在前。
 * 只取列表所需的轻量列；正文等大字段选中时由 getSignal 按需加载。
 * limit 兜底防止数据积累后首屏无限膨胀（按排序截断，留下的是最新的）。
 */
export async function listSignals(days = 60, limit = 500): Promise<ItemSummary[]> {
  const supabase = getSupabase();
  if (!supabase) return [];
  const since = new Date(Date.now() - days * 86_400_000).toISOString().slice(0, 10);
  const { data, error } = await supabase
    .from("items")
    .select(ITEM_SUMMARY_COLUMNS.join(","))
    .gte("report_date", since)
    .order("report_date", { ascending: false })
    .order("rank", { ascending: true, nullsFirst: false })
    .order("total_score", { ascending: false })
    .limit(limit);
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
