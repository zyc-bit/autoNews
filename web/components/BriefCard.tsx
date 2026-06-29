import type { Run } from "@/lib/types";
import { formatDate } from "@/lib/format";
import Markdown from "./Markdown";

/** 顶部「每日速递」摘要卡。 */
export default function BriefCard({ run }: { run: Run | null }) {
  if (!run || !run.summary_markdown) return null;
  return (
    <section className="rounded-2xl border border-slate-200 bg-white p-4 dark:border-slate-800 dark:bg-slate-900">
      <div className="mb-2 flex items-center gap-2 text-sm">
        <span className="font-semibold">每日速递</span>
        <span className="text-slate-400">{formatDate(run.report_date)}</span>
      </div>
      <details>
        <summary className="cursor-pointer select-none text-xs text-blue-600">
          展开 / 收起
        </summary>
        <div className="mt-3 text-sm">
          <Markdown>{run.summary_markdown}</Markdown>
        </div>
      </details>
    </section>
  );
}
