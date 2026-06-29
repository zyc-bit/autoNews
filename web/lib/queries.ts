import { getSupabase } from "./supabase";
import type { Item, Run } from "./types";

export type RunWithItems = { run: Run; items: Item[] };

/** 最新一天的报告及其条目。 */
export async function getLatestRun(): Promise<RunWithItems | null> {
  const supabase = getSupabase();
  if (!supabase) return null;
  const { data: run, error } = await supabase
    .from("runs")
    .select("*")
    .order("report_date", { ascending: false })
    .limit(1)
    .maybeSingle();
  if (error || !run) return null;
  const items = await getItemsForDate(run.report_date as string);
  return { run: run as Run, items };
}

/** 指定日期（YYYY-MM-DD）的报告及其条目。 */
export async function getRunByDate(date: string): Promise<RunWithItems | null> {
  const supabase = getSupabase();
  if (!supabase) return null;
  const { data: run, error } = await supabase
    .from("runs")
    .select("*")
    .eq("report_date", date)
    .maybeSingle();
  if (error || !run) return null;
  const items = await getItemsForDate(date);
  return { run: run as Run, items };
}

async function getItemsForDate(date: string): Promise<Item[]> {
  const supabase = getSupabase();
  if (!supabase) return [];
  const { data, error } = await supabase
    .from("items")
    .select("*")
    .eq("report_date", date)
    .order("rank", { ascending: true, nullsFirst: false })
    .order("total_score", { ascending: false });
  if (error || !data) return [];
  return data as Item[];
}

/** 所有有报告的日期，最新在前。 */
export async function listRunDates(limit = 90): Promise<string[]> {
  const supabase = getSupabase();
  if (!supabase) return [];
  const { data, error } = await supabase
    .from("runs")
    .select("report_date")
    .order("report_date", { ascending: false })
    .limit(limit);
  if (error || !data) return [];
  return data.map((r) => r.report_date as string);
}
