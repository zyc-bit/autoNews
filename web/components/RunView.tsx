import type { Item, Run } from "@/lib/types";
import { formatDate } from "@/lib/format";
import Markdown from "./Markdown";
import ItemCard from "./ItemCard";

export default function RunView({ run, items }: { run: Run; items: Item[] }) {
  return (
    <div className="space-y-8">
      <header className="space-y-1">
        <h1 className="text-2xl font-bold tracking-tight">{formatDate(run.report_date)}</h1>
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-slate-500">
          {run.since && <span>近 {run.since}</span>}
          <span>· {items.length} 条</span>
          {run.used_claude && (
            <span className="rounded-full bg-violet-100 px-2 py-0.5 text-xs text-violet-700 dark:bg-violet-950 dark:text-violet-300">
              Claude 综合
            </span>
          )}
        </div>
      </header>

      {run.summary_markdown && (
        <section className="rounded-2xl border border-slate-200 bg-white p-6 dark:border-slate-800 dark:bg-slate-900">
          <Markdown>{run.summary_markdown}</Markdown>
        </section>
      )}

      <section className="space-y-4">
        <h2 className="text-xs font-medium uppercase tracking-wide text-slate-400">条目</h2>
        {items.length > 0 ? (
          <div className="grid gap-4">
            {items.map((it) => (
              <ItemCard key={it.id} item={it} />
            ))}
          </div>
        ) : (
          <p className="text-sm text-slate-500">当天没有入选条目。</p>
        )}
      </section>
    </div>
  );
}
