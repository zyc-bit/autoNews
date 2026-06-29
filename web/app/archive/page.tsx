"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { listRunDates } from "@/lib/queries";
import { formatDate } from "@/lib/format";
import EmptyState from "@/components/EmptyState";
import Loading from "@/components/Loading";

export default function ArchivePage() {
  const [dates, setDates] = useState<string[] | null>(null);

  useEffect(() => {
    listRunDates().then(setDates);
  }, []);

  if (dates === null) return <Loading />;
  if (dates.length === 0) return <EmptyState />;

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold tracking-tight">历史</h1>
      <ul className="divide-y divide-slate-200 dark:divide-slate-800">
        {dates.map((d) => (
          <li key={d}>
            <Link
              href={`/daily?date=${d}`}
              className="flex items-center justify-between py-3 text-sm hover:text-blue-600"
            >
              <span>{formatDate(d)}</span>
              <span className="text-slate-400">{d}</span>
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
}
