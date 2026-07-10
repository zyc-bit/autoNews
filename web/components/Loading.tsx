/**
 * 首屏骨架：左列表右阅读区的占位轮廓，用 `animate-pulse` 的灰条模拟真实版式，
 * 替代一行「加载中…」。列表栏骨架逐行还原「标题条 + 短副题条 + 元信息条
 * （分类点 + 来源 + 分数）」的三段式结构；阅读区骨架还原「meta 一行 + 标题块 +
 * 段落条组」的文章版式。
 */
export default function Loading() {
  return (
    <div className="animate-pulse md:flex md:h-full" aria-label="加载中" role="status">
      {/* 列表栏骨架 */}
      <div className="w-full space-y-3 p-4 md:h-full md:flex-1 md:overflow-hidden md:border-r md:border-line">
        {/* 「每日速递」卡片 */}
        <div className="h-14 rounded-xl bg-surface-2" />
        {/* 搜索框 */}
        <div className="h-9 rounded-lg bg-surface-2" />
        {/* 分类筛选 chips */}
        <div className="flex gap-1.5">
          {[48, 56, 56, 56].map((w, i) => (
            <div key={i} style={{ width: w }} className="h-6 rounded-full bg-surface-2" />
          ))}
        </div>
        {/* 分组条（如「今天 · 15」） */}
        <div className="h-3 w-14 rounded bg-surface-2" />
        {/* 列表行：标题条 + 短副题条 + 元信息条 */}
        <div className="space-y-4 pt-1">
          {Array.from({ length: 8 }).map((_, i) => (
            <div key={i} className="space-y-1.5">
              <div
                className={`h-4 rounded bg-surface-2 ${
                  i % 3 === 0 ? "w-11/12" : i % 3 === 1 ? "w-4/5" : "w-full"
                }`}
              />
              <div className="h-3 w-1/2 rounded bg-surface-2" />
              <div className="flex items-center gap-1.5 pt-0.5">
                <div className="size-1.5 shrink-0 rounded-full bg-surface-2" />
                <div className="h-2.5 w-16 rounded bg-surface-2" />
                <div className="ml-auto h-2.5 w-8 rounded bg-surface-2" />
              </div>
            </div>
          ))}
        </div>
      </div>
      {/* 阅读区骨架：文章版式 */}
      <div className="hidden p-10 md:block md:flex-[2]">
        <div className="mx-auto max-w-3xl space-y-6">
          {/* meta：分类徽章 + 来源 + 日期 + 置信度迷你条 */}
          <div className="flex items-center gap-2">
            <div className="h-5 w-12 rounded bg-surface-2" />
            <div className="h-3 w-16 rounded bg-surface-2" />
            <div className="h-3 w-20 rounded bg-surface-2" />
            <div className="h-1.5 w-12 rounded-full bg-surface-2" />
          </div>
          {/* 标题块 */}
          <div className="space-y-3">
            <div className="h-8 w-5/6 rounded bg-surface-2" />
            <div className="h-8 w-2/3 rounded bg-surface-2" />
          </div>
          {/* 正文段落条 */}
          <div className="space-y-2.5 pt-2">
            {Array.from({ length: 6 }).map((_, i) => (
              <div key={i} className={`h-4 rounded bg-surface-2 ${i === 5 ? "w-2/3" : "w-full"}`} />
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
