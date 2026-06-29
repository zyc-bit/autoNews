"use client";

import { useEffect, useMemo, useState } from "react";
import type { Item, Run } from "@/lib/types";
import { listSignals, getLatestBrief } from "@/lib/queries";
import SignalList from "@/components/SignalList";
import SignalDetail from "@/components/SignalDetail";
import Loading from "@/components/Loading";
import EmptyState from "@/components/EmptyState";

export default function Home() {
  const [signals, setSignals] = useState<Item[] | null>(null);
  const [brief, setBrief] = useState<Run | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    Promise.all([listSignals(), getLatestBrief()]).then(([s, b]) => {
      if (!active) return;
      setSignals(s);
      setBrief(b);
      if (s.length > 0) setSelectedId(s[0].id);
    });
    return () => {
      active = false;
    };
  }, []);

  const selected = useMemo(
    () => signals?.find((s) => s.id === selectedId) ?? null,
    [signals, selectedId],
  );

  if (signals === null) return <Loading />;
  if (signals.length === 0) return <EmptyState />;

  return (
    <div className="md:flex md:h-full">
      <SignalList signals={signals} brief={brief} selectedId={selectedId} onSelect={setSelectedId} />
      <SignalDetail item={selected} />
    </div>
  );
}
