import type { Item } from "@/lib/types";
import { formatDate } from "@/lib/format";

export default function ItemCard({ item }: { item: Item }) {
  const score = item.total_score ?? item.score?.total ?? null;
  const topics = item.topic_ids ?? [];
  const evidence = item.evidence_urls ?? [];
  const risks = item.risk_flags ?? [];

  return (
    <article className="rounded-xl border border-slate-200 bg-white p-5 transition-colors hover:border-slate-300 dark:border-slate-800 dark:bg-slate-900 dark:hover:border-slate-700">
      <div className="flex items-start justify-between gap-4">
        <h3 className="text-base font-semibold leading-snug">
          <a href={item.url} target="_blank" rel="noreferrer" className="hover:text-blue-600 hover:underline">
            {item.title}
          </a>
        </h3>
        {score != null && (
          <span className="shrink-0 rounded-full bg-emerald-50 px-2 py-0.5 text-sm font-medium text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300">
            {score.toFixed(1)}
          </span>
        )}
      </div>

      <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-slate-500">
        {item.source && <span>{item.source}</span>}
        {item.source_type && (
          <span className="rounded bg-slate-100 px-1.5 py-0.5 dark:bg-slate-800">{item.source_type}</span>
        )}
        {item.published_at && <span>· {formatDate(item.published_at)}</span>}
      </div>

      {item.summary && (
        <p className="mt-3 text-sm leading-relaxed text-slate-600 dark:text-slate-300">{item.summary}</p>
      )}

      {topics.length > 0 && (
        <div className="mt-3 flex flex-wrap gap-1.5">
          {topics.map((t) => (
            <span key={t} className="rounded-full bg-blue-50 px-2 py-0.5 text-xs text-blue-700 dark:bg-blue-950 dark:text-blue-300">
              #{t}
            </span>
          ))}
        </div>
      )}

      {risks.length > 0 && (
        <div className="mt-2 text-xs text-amber-600 dark:text-amber-400">⚠ {risks.join("、")}</div>
      )}

      {evidence.length > 0 && (
        <div className="mt-3 text-xs text-slate-500">
          <span>溯源：</span>
          {evidence.map((u, i) => (
            <a key={u} href={u} target="_blank" rel="noreferrer" className="mr-1.5 text-blue-600 hover:underline">
              [{i + 1}]
            </a>
          ))}
        </div>
      )}
    </article>
  );
}
