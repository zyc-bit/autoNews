"use client";

import { useEffect, useState } from "react";
import { getLatestRun, type RunWithItems } from "@/lib/queries";
import RunView from "@/components/RunView";
import EmptyState from "@/components/EmptyState";
import Loading from "@/components/Loading";

export default function Home() {
  const [data, setData] = useState<RunWithItems | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let active = true;
    getLatestRun().then((d) => {
      if (!active) return;
      setData(d);
      setLoading(false);
    });
    return () => {
      active = false;
    };
  }, []);

  if (loading) return <Loading />;
  if (!data) return <EmptyState />;
  return <RunView run={data.run} items={data.items} />;
}
