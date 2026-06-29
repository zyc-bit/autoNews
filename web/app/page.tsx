import { getLatestRun } from "@/lib/queries";
import RunView from "@/components/RunView";
import EmptyState from "@/components/EmptyState";

// 内容一天一更，用 ISR：每 10 分钟最多再生成一次。
export const revalidate = 600;

export default async function Home() {
  const data = await getLatestRun();
  if (!data) return <EmptyState />;
  return <RunView run={data.run} items={data.items} />;
}
