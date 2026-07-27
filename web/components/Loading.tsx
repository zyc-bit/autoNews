/**
 * 首屏骨架屏：mission-control 风格。左列表右阅读区的占位轮廓，用 `animate-shimmer`
 * 的 surface-2 脉动模拟真实版式，替代一行「加载中…」。头版骨架用 card-holo 渐变描边
 * + scan-beam 扫描光束，营造「数据接入中」的氛围；列表行骨架带递增 animation-delay，
 * 形成自上而下的波浪脉动。纯 CSS 动画（保持 Server Component）；prefers-reduced-motion
 * 下动画由全局规则禁用，骨架静止。
 */
export default function Loading() {
  return (
    <div className="md:flex md:h-full md:gap-3" aria-label="加载中" role="status">
      {/* 列表栏骨架 */}
      <div className="workspace-panel w-full space-y-3 p-4 md:h-full md:w-[min(43vw,390px)] md:shrink-0 md:overflow-hidden md:rounded-[22px] lg:w-[min(38vw,500px)] xl:w-[min(36vw,590px)]">
        {/* 「每日速递」头版卡片：渐变描边 + 扫描光束 + 内容条 */}
        <div className="card-holo relative overflow-hidden rounded-card">
          <div className="scan-beam pointer-events-none absolute inset-0" aria-hidden="true" />
          <div className="h-[3px] bg-gradient-brand opacity-70" />
          <div className="animate-shimmer space-y-2 p-3">
            <div className="h-3 w-24 rounded bg-surface-2" />
            <div className="h-4 w-4/5 rounded bg-surface-2" />
          </div>
        </div>
        {/* 排序切换 + 搜索框 */}
        <div className="animate-shimmer flex gap-2" style={{ animationDelay: "120ms" }}>
          <div className="h-9 flex-1 rounded-full bg-surface-2" />
        </div>
        <div className="animate-shimmer h-9 rounded-[10px] bg-surface-2" style={{ animationDelay: "200ms" }} />
        {/* 分组条（如「今天 · 15」） */}
        <div className="animate-shimmer h-3 w-14 rounded bg-surface-2" style={{ animationDelay: "260ms" }} />
        {/* 列表行卡片：标题条 + 短副题条 + 元信息条，波浪式延迟 */}
        <div className="space-y-2.5 pt-1">
          {Array.from({ length: 6 }).map((_, i) => (
            <div key={i} className="rounded-card border border-line bg-surface/70 p-3">
              <div className="animate-shimmer space-y-2" style={{ animationDelay: `${320 + i * 120}ms` }}>
                <div
                  className={`h-4 rounded bg-surface-2 ${
                    i % 3 === 0 ? "w-11/12" : i % 3 === 1 ? "w-4/5" : "w-full"
                  }`}
                />
                <div className="h-3 w-1/2 rounded bg-surface-2" />
                <div className="flex items-center gap-1.5 pt-0.5">
                  <div className="h-4 w-12 shrink-0 rounded-full bg-surface-2" />
                  <div className="h-2.5 w-16 rounded bg-surface-2" />
                  <div className="ml-auto h-2.5 w-8 rounded bg-surface-2" />
                </div>
              </div>
            </div>
          ))}
        </div>
      </div>
      {/* 阅读区骨架：文章版式 */}
      <div className="workspace-panel detail-grid reading-cone hidden p-7 md:block md:min-w-0 md:flex-1 md:rounded-[22px] xl:p-9">
        <div className="animate-shimmer mx-auto max-w-3xl space-y-6" style={{ animationDelay: "300ms" }}>
          {/* meta：分类徽章 + 来源 + 日期 + 分数迷你条 */}
          <div className="flex items-center gap-2">
            <div className="h-5 w-12 rounded-full bg-surface-2" />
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
