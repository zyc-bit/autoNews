"use client";

// 「长河」：单栏时间流。按「今天 / 昨天 / 本周 / 更早」顺流而下，
// 每条原地展开，底部只有「加载更多」——没有翻页，滚动不被打断。

import { useEffect, useMemo } from "react";
import type { ItemSummary } from "@/lib/brief/types";
import type { SignalDetails } from "@/lib/brief/useSignalDetails";
import { BUCKETS, recencyBucket, type Bucket } from "@/lib/shared/format";
import { safeHttpUrl } from "@/lib/shared/url";
import DataError from "../ui/DataError";
import RiverItem from "./RiverItem";

function GroupHead({ label, count }: { label: string; count: number }) {
  return (
    <div className="mb-1 mt-8 flex items-center gap-3.5 first:mt-2">
      <span aria-hidden="true" className="h-px flex-1 bg-line" />
      <h2 className="text-[11px] font-bold tracking-[0.22em] text-ink-3">
        {label}
        <span className="ml-2 font-data font-medium text-ink-3/70">{count}</span>
      </h2>
      <span aria-hidden="true" className="h-px flex-1 bg-line" />
    </div>
  );
}

function Skeletons() {
  return (
    <div aria-hidden="true" className="space-y-6 py-4">
      {[0, 1, 2].map((i) => (
        <div key={i} className="animate-shimmer border-b border-line pb-6" style={{ animationDelay: `${i * 120}ms` }}>
          <div className="h-3 w-1/4 rounded bg-surface-2" />
          <div className="mt-3 h-4 w-5/6 rounded bg-surface-2" />
          <div className="mt-2.5 h-3 w-full rounded bg-surface-2" />
          <div className="mt-2 h-3 w-2/3 rounded bg-surface-2" />
        </div>
      ))}
    </div>
  );
}

export default function River({
  items,
  expandedIds,
  readIds,
  details,
  onToggle,
  loading,
  loadingMore,
  hasMore,
  onLoadMore,
  error,
  onRetry,
  emptyHint,
  onTrackClick,
}: {
  items: ItemSummary[];
  expandedIds: Set<string>;
  readIds: Set<string>;
  details: SignalDetails;
  onToggle: (id: string) => void;
  loading: boolean;
  loadingMore: boolean;
  hasMore: boolean;
  onLoadMore: () => void;
  error: string | null;
  onRetry: () => void;
  emptyHint?: string;
  onTrackClick?: (id: string) => void;
}) {
  const groups = useMemo(() => {
    const map = new Map<Bucket, ItemSummary[]>();
    for (const item of items) {
      const bucket = recencyBucket(item.report_date);
      const list = map.get(bucket);
      if (list) list.push(item);
      else map.set(bucket, [item]);
    }
    return BUCKETS.map((bucket) => ({ bucket, list: map.get(bucket) ?? [] })).filter(
      (group) => group.list.length > 0,
    );
  }, [items]);

  // 键盘：j/k（或 ↓/↑ 配合 Alt）在条目间移动焦点，o 打开当前条目原文。
  // 输入框/文本域内不拦截，免得写评论时被抢键。
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      const target = event.target as HTMLElement | null;
      if (target?.closest("input, textarea, select, [contenteditable='true']")) return;
      const key = event.key.toLowerCase();
      if (key !== "j" && key !== "k" && key !== "o") return;

      const triggers = Array.from(
        document.querySelectorAll<HTMLButtonElement>("[data-river-trigger]"),
      );
      if (triggers.length === 0) return;
      const activeIndex = triggers.findIndex((node) => node === document.activeElement);

      if (key === "o") {
        const id = triggers[activeIndex]?.dataset.riverTrigger;
        const item = items.find((candidate) => candidate.id === id);
        const url = item ? safeHttpUrl(item.url) : null;
        if (!url) return;
        event.preventDefault();
        onTrackClick?.(item!.id);
        window.open(url, "_blank", "noreferrer");
        return;
      }

      event.preventDefault();
      const next =
        key === "j"
          ? Math.min(triggers.length - 1, activeIndex + 1)
          : Math.max(0, activeIndex <= 0 ? 0 : activeIndex - 1);
      triggers[next]?.focus();
      triggers[next]?.scrollIntoView({ block: "center" });
    };
    document.addEventListener("keydown", handler);
    return () => document.removeEventListener("keydown", handler);
  }, [items, onTrackClick]);

  if (loading && items.length === 0) return <Skeletons />;

  if (error && items.length === 0) {
    return (
      <div className="py-10">
        <DataError message={error} onRetry={onRetry} />
      </div>
    );
  }

  if (items.length === 0) {
    return (
      <p className="py-14 text-center text-sm text-ink-3">{emptyHint ?? "这里还没有条目。"}</p>
    );
  }

  return (
    <div>
      {groups.map((group) => (
        <section key={group.bucket}>
          <GroupHead label={group.bucket} count={group.list.length} />
          {group.list.map((item) => (
            <RiverItem
              key={item.id}
              item={item}
              detail={details.get(item.id)}
              detailLoading={details.isLoading(item.id)}
              detailError={details.errorOf(item.id)}
              expanded={expandedIds.has(item.id)}
              read={readIds.has(item.id)}
              onToggle={onToggle}
              onRetryDetail={details.retry}
            />
          ))}
        </section>
      ))}

      {error && (
        <div className="pt-6">
          <DataError message={error} onRetry={onRetry} compact />
        </div>
      )}

      <div className="flex justify-center py-8">
        {hasMore ? (
          <button
            type="button"
            onClick={onLoadMore}
            disabled={loadingMore}
            className="inline-flex h-10 items-center rounded-lg border border-line px-5 text-sm text-ink-2 transition-colors duration-150 hover:border-brand/50 hover:text-brand-ink disabled:opacity-60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
          >
            {loadingMore ? "加载中…" : "加载更早的信号 ↓"}
          </button>
        ) : (
          <p className="font-data text-[11px] uppercase tracking-[0.22em] text-ink-3">
            End of River
          </p>
        )}
      </div>
    </div>
  );
}
