import { notFound } from "next/navigation";
import type { Metadata } from "next";
import { getRunByDate } from "@/lib/queries";
import RunView from "@/components/RunView";

export const revalidate = 600;

// Next.js 15：params 是 Promise，需要 await。
export async function generateMetadata({
  params,
}: {
  params: Promise<{ date: string }>;
}): Promise<Metadata> {
  const { date } = await params;
  return { title: `autoNews · ${date}` };
}

export default async function DailyPage({
  params,
}: {
  params: Promise<{ date: string }>;
}) {
  const { date } = await params;
  const data = await getRunByDate(date);
  if (!data) notFound();
  return <RunView run={data.run} items={data.items} />;
}
