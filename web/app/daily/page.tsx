"use client";

import { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { getRunByDate, type RunWithItems } from "@/lib/queries";
import RunView from "@/components/RunView";
import EmptyState from "@/components/EmptyState";
import Loading from "@/components/Loading";

function DailyContent() {
  const date = useSearchParams().get("date") ?? "";
  const [data, setData] = useState<RunWithItems | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!date) {
      setLoading(false);
      return;
    }
    let active = true;
    setLoading(true);
    getRunByDate(date).then((d) => {
      if (!active) return;
      setData(d);
      setLoading(false);
    });
    return () => {
      active = false;
    };
  }, [date]);

  if (!date)
    return <p className="text-sm text-slate-500">缺少 date 参数，请从“历史”页进入。</p>;
  if (loading) return <Loading />;
  if (!data) return <EmptyState />;
  return <RunView run={data.run} items={data.items} />;
}

export default function DailyPage() {
  return (
    <Suspense fallback={<Loading />}>
      <DailyContent />
    </Suspense>
  );
}
