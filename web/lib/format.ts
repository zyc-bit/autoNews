export function formatDate(value: string | null): string {
  if (!value) return "";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleDateString("zh-CN", {
    year: "numeric",
    month: "long",
    day: "numeric",
  });
}

export function relativeTime(value: string | null): string {
  if (!value) return "";
  const t = new Date(value).getTime();
  if (Number.isNaN(t)) return "";
  const diffH = Math.floor((Date.now() - t) / 3_600_000);
  if (diffH < 1) return "刚刚";
  if (diffH < 24) return `${diffH} 小时前`;
  return `${Math.floor(diffH / 24)} 天前`;
}

export type Bucket = "今天" | "昨天" | "本周" | "更早";
export const BUCKETS: Bucket[] = ["今天", "昨天", "本周", "更早"];

/** 按 report_date(YYYY-MM-DD)归入「今天/昨天/本周/更早」。 */
export function recencyBucket(reportDate: string): Bucket {
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const d = new Date(reportDate + "T00:00:00");
  const diffDays = Math.round((today.getTime() - d.getTime()) / 86_400_000);
  if (diffDays <= 0) return "今天";
  if (diffDays === 1) return "昨天";
  if (diffDays <= 7) return "本周";
  return "更早";
}
