/** 首屏骨架：左列表右阅读区的占位轮廓，替代一行「加载中…」。 */
export default function Loading() {
  return (
    <div className="animate-pulse md:flex md:h-full" aria-label="加载中" role="status">
      <div className="w-full space-y-3 p-4 md:h-full md:flex-1 md:overflow-hidden md:border-r md:border-slate-200 dark:md:border-slate-800">
        <div className="h-14 rounded-xl bg-slate-200/70 dark:bg-slate-800/60" />
        <div className="h-9 rounded-lg bg-slate-200/70 dark:bg-slate-800/60" />
        <div className="flex gap-1.5">
          {[48, 56, 56, 56].map((w, i) => (
            <div key={i} style={{ width: w }} className="h-6 rounded-full bg-slate-200/70 dark:bg-slate-800/60" />
          ))}
        </div>
        <div className="space-y-5 pt-3">
          {Array.from({ length: 9 }).map((_, i) => (
            <div key={i} className="space-y-2">
              <div className={`h-4 rounded bg-slate-200/70 dark:bg-slate-800/60 ${i % 3 === 0 ? "w-11/12" : i % 3 === 1 ? "w-4/5" : "w-full"}`} />
              <div className="h-3 w-1/2 rounded bg-slate-200/70 dark:bg-slate-800/60" />
            </div>
          ))}
        </div>
      </div>
      <div className="hidden p-10 md:block md:flex-[2]">
        <div className="mx-auto max-w-3xl space-y-4">
          <div className="h-4 w-1/3 rounded bg-slate-200/70 dark:bg-slate-800/60" />
          <div className="h-8 w-5/6 rounded bg-slate-200/70 dark:bg-slate-800/60" />
          <div className="space-y-2.5 pt-6">
            {Array.from({ length: 6 }).map((_, i) => (
              <div key={i} className={`h-4 rounded bg-slate-200/70 dark:bg-slate-800/60 ${i === 5 ? "w-2/3" : "w-full"}`} />
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
