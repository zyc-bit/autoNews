"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import type { Item, ItemSummary, Run } from "@/lib/types";
import { listSignals, getSignal, getLatestBrief } from "@/lib/queries";
import { BRIEF_ID } from "@/lib/brief";
import SignalList from "@/components/SignalList";
import SignalDetail from "@/components/SignalDetail";
import BriefDetail from "@/components/BriefDetail";
import Loading from "@/components/Loading";
import EmptyState from "@/components/EmptyState";

export default function Home() {
  const [signals, setSignals] = useState<ItemSummary[] | null>(null);
  const [brief, setBrief] = useState<Run | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<Item | null>(null);
  // 已加载过的详情按 id 缓存，切回不重复请求。
  const detailCache = useRef(new Map<string, Item>());

  useEffect(() => {
    let active = true;
    Promise.all([listSignals(), getLatestBrief()]).then(([s, b]) => {
      if (!active) return;
      setSignals(s);
      setBrief(b);
      // 落地视图：优先今日速递，其次第一条信号。
      if (b?.summary_markdown) setSelectedId(BRIEF_ID);
      else if (s.length > 0) setSelectedId(s[0].id);
    });
    return () => {
      active = false;
    };
  }, []);

  // 选中后按需拉全字段（body_zh 等）；active 防止过期响应覆盖新选择。
  useEffect(() => {
    if (!selectedId || selectedId === BRIEF_ID || detailCache.current.has(selectedId)) return;
    let active = true;
    getSignal(selectedId).then((d) => {
      if (!active || !d) return;
      detailCache.current.set(d.id, d);
      setDetail(d);
    });
    return () => {
      active = false;
    };
  }, [selectedId]);

  // 轻量字段先显示（标题/来源/评分秒开），全字段到位后合并进来。
  const selected = useMemo(() => {
    const summary = signals?.find((s) => s.id === selectedId) ?? null;
    if (!summary) return null;
    const full = detail?.id === summary.id ? detail : detailCache.current.get(summary.id);
    return full ? { ...summary, ...full } : summary;
  }, [signals, selectedId, detail]);

  if (signals === null) return <Loading />;
  if (signals.length === 0) return <EmptyState />;

  return (
    <div className="md:flex md:h-full">
      <SignalList signals={signals} brief={brief} selectedId={selectedId} onSelect={setSelectedId} />
      {selectedId === BRIEF_ID && brief ? (
        <BriefDetail run={brief} />
      ) : (
        <SignalDetail item={selected} bodyLoading={selected != null && !("body_zh" in selected)} />
      )}
    </div>
  );
}
