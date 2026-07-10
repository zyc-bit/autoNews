import type { BriefRun } from "@/lib/types";
import { formatDate, formatDateTime } from "@/lib/format";
import { cleanBriefMarkdown } from "@/lib/brief";
import Markdown from "./Markdown";

/** 每日速递阅读区；新数据展示结构化导读，旧数据仍会清洗 Markdown 导出内容。 */
export default function BriefDetail({ run }: { run: BriefRun }) {
  const md = cleanBriefMarkdown(run.summary_markdown ?? "");
  return (
    <article className="w-full overflow-y-auto p-6 md:h-full md:flex-[2] md:p-10">
      <div className="mx-auto max-w-[46rem]">
        {/* meta 头部：与信号详情一致的排版语言——徽章 + 窗口/生成时间一行 */}
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2 text-xs text-ink-2">
          <span className="rounded-md bg-brand-soft px-2 py-0.5 text-xs font-medium text-brand-ink">
            速递
          </span>
          {run.since && <span className="text-ink-2">窗口 近 {run.since}</span>}
          {run.generated_at && (
            <span className="text-ink-3">· 生成于 {formatDateTime(run.generated_at)}</span>
          )}
        </div>
        <h1 className="mt-4 text-2xl font-semibold leading-tight tracking-tight text-ink md:text-3xl">
          每日前沿速递 · {formatDate(run.report_date)}
        </h1>
        <hr className="my-5 border-line" />
        {md ? <Markdown>{md}</Markdown> : <p className="text-sm text-ink-3">暂无内容。</p>}
      </div>
    </article>
  );
}
