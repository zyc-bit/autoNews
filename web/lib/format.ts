// 统一的日期/时间显示口径：固定北京时间 UTC+8。
// 这样所有访客（无论浏览器本地时区）看到的日期一致，且符合中文读者直觉。
//
// 后端两类字段语义不同，必须区分处理：
//   * report_date：纯日历日（Postgres date，形如 "2026-07-08"），是「这份日报是哪天的」，
//     不带时间/时区，绝不能做时区偏移——否则负时区访客会「差一天」。
//   * published_at / created_at / generated_at：精确时刻（Postgres timestamptz，带偏移），
//     需按固定的展示时区（北京）格式化。

const DISPLAY_TZ = "Asia/Shanghai";
const TZ_OFFSET_MS = 8 * 3_600_000; // UTC+8

/** 纯日历日字符串 YYYY-MM-DD（无时间部分）。 */
const DATE_ONLY = /^\d{4}-\d{2}-\d{2}$/;

/**
 * 显示为「YYYY年M月D日」。
 * - 传入纯日历日（report_date）：直接按字面日历日显示，不做任何时区换算。
 * - 传入完整时间戳（published_at 等）：按固定北京时间换算后显示。
 */
export function formatDate(value: string | null): string {
  if (!value) return "";
  const m = DATE_ONLY.exec(value);
  if (m) {
    const [y, mo, d] = value.split("-").map(Number);
    return `${y}年${mo}月${d}日`;
  }
  const dt = new Date(value);
  if (Number.isNaN(dt.getTime())) return value;
  return dt.toLocaleDateString("zh-CN", {
    timeZone: DISPLAY_TZ,
    year: "numeric",
    month: "long",
    day: "numeric",
  });
}

/** 「M月D日 HH:mm」（北京时间），用于精确时刻的紧凑展示。 */
export function formatDateTime(value: string | null): string {
  if (!value) return "";
  const dt = new Date(value);
  if (Number.isNaN(dt.getTime())) return "";
  return dt.toLocaleString("zh-CN", {
    timeZone: DISPLAY_TZ,
    month: "numeric",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/**
 * 相对时间（基于绝对时间差，与时区无关）。
 * 对「未来」时间戳（时区/数据只精确到天导致）钳为「刚刚」，避免误报。
 */
export function relativeTime(value: string | null): string {
  if (!value) return "";
  const t = new Date(value).getTime();
  if (Number.isNaN(t)) return "";
  const diffMs = Date.now() - t;
  if (diffMs < 3_600_000) return "刚刚"; // 含未来时间（diffMs < 0）
  const diffH = Math.floor(diffMs / 3_600_000);
  if (diffH < 24) return `${diffH} 小时前`;
  return `${Math.floor(diffH / 24)} 天前`;
}

/** 「星期X」（北京时区）。纯日历日按字面解析，避免负时区访客差一天。 */
export function formatWeekday(value: string | null): string {
  if (!value) return "";
  const iso = DATE_ONLY.test(value) ? `${value}T00:00:00+08:00` : value;
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return "";
  return dt.toLocaleDateString("zh-CN", { timeZone: DISPLAY_TZ, weekday: "long" });
}

export type Bucket = "今天" | "昨天" | "本周" | "更早";
export const BUCKETS: Bucket[] = ["今天", "昨天", "本周", "更早"];

/** 当前时刻对应的北京日历日 YYYY-MM-DD。 */
function beijingToday(): string {
  return new Date(Date.now() + TZ_OFFSET_MS).toISOString().slice(0, 10);
}

/** 两个 YYYY-MM-DD 之间的整天数差（a - b），按 UTC 解析避免本地时区干扰。 */
function calendarDayDiff(a: string, b: string): number {
  const ta = Date.parse(`${a}T00:00:00Z`);
  const tb = Date.parse(`${b}T00:00:00Z`);
  return Math.round((ta - tb) / 86_400_000);
}

/**
 * 按 report_date(YYYY-MM-DD) 归入「今天/昨天/本周/更早」。
 * 「今天」以北京日历日为准，与 report_date 同为纯日历日比较，口径统一。
 */
export function recencyBucket(reportDate: string): Bucket {
  const diffDays = calendarDayDiff(beijingToday(), reportDate);
  if (diffDays <= 0) return "今天";
  if (diffDays === 1) return "昨天";
  if (diffDays <= 7) return "本周";
  return "更早";
}
