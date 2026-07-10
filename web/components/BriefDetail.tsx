import type { BriefRun } from "@/lib/types";
import { formatDate, formatDateTime } from "@/lib/format";
import { cleanBriefMarkdown } from "@/lib/brief";
import Markdown from "./Markdown";

/** 每日速递阅读区；新数据展示结构化导读，旧数据仍会清洗 Markdown 导出内容。 */
export default function BriefDetail({ run }: { run: BriefRun }) {
  const md = cleanBriefMarkdown(run.summary_markdown ?? "");
  return (
    <article className="w-full overflow-y-auto p-6 md:h-full md:flex-[2] md:p-10">
      <div className="mx-auto max-w-3xl">
        <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
          <span className="rounded bg-slate-100 px-2 py-0.5 dark:bg-slate-800">速递</span>
          {run.since && <span>窗口 近 {run.since}</span>}
          {run.generated_at && <span>· 生成于 {formatDateTime(run.generated_at)}</span>}
        </div>
        <h1 className="mt-3 text-2xl font-bold leading-tight text-slate-900 dark:text-slate-50">
          每日前沿速递 · {formatDate(run.report_date)}
        </h1>
        <hr className="my-5 border-slate-100 dark:border-slate-800" />
        {md ? <Markdown>{md}</Markdown> : <p className="text-sm text-slate-400">暂无内容。</p>}
      </div>
    </article>
  );
}
