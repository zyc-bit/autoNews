import { getSupabase } from "./supabase";
import type { Item, Run } from "./types";

/** 跨天信号流：最近 days 天的所有条目，最新在前。 */
export async function listSignals(days = 60): Promise<Item[]> {
  const supabase = getSupabase();
  if (!supabase) return [];
  const since = new Date(Date.now() - days * 86_400_000).toISOString().slice(0, 10);
  const { data, error } = await supabase
    .from("items")
    .select("*")
    .gte("report_date", since)
    .order("report_date", { ascending: false })
    .order("rank", { ascending: true, nullsFirst: false })
    .order("total_score", { ascending: false });
  if (error || !data) return [];
  return data as Item[];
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
