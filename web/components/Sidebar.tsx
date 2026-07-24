import { TOPICS } from "@/lib/topics";

export type SidebarView = "all" | "starred" | "domain";

/** 领域列表圆点：按序循环 6 个分类色（设计规范 §3.4），仅作视觉区分。 */
const DOMAIN_DOT = [
  "bg-cat-research",
  "bg-cat-product",
  "bg-cat-opinion",
  "bg-cat-policy",
  "bg-cat-industry",
  "bg-cat-neutral",
] as const;

/** 快捷键 kbd 小胶囊：描边 + surface-2 底 + font-data，贴合「控制台」质感。 */
const kbdCls =
  "inline-flex min-w-5 items-center justify-center rounded border border-line bg-surface-2 px-1 py-px font-data text-[10px] text-ink-2";

/**
 * 左侧固定导航轨（仅桌面端；移动端导航在 page.tsx 顶栏）。
 * 使命控制台式：品牌徽标 + 监测状态 chip + 视图导航 + 领域清单，底部为快捷键提示。
 * 账号/主题/通知入口统一收进顶栏（page.tsx），此处不再重复。
 */
export default function Sidebar({
  view,
  onViewChange,
  starredCount,
  activeDomain,
  onDomainSelect,
}: {
  view: SidebarView;
  onViewChange: (view: SidebarView) => void;
  starredCount: number;
  activeDomain: string | null;
  onDomainSelect: (id: string) => void;
}) {
  // 区块标题 kicker（设计规范 §2.3：11px / 500 / tracking .08em / ink-3）
  const kickerCls = "px-3 text-[11px] font-medium tracking-[0.08em] text-ink-3";
  // 导航项：radius-10px；激活项 brand-soft 底 + brand-ink 字 + 左侧 2px brand 条；hover surface-2
  const itemCls = (active: boolean) =>
    `flex h-9 w-full items-center gap-2.5 rounded-[10px] px-3 text-left text-sm transition-colors duration-150 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand ${
      active
        ? "bg-brand-soft font-medium text-brand-ink shadow-[inset_2px_0_0_0_var(--brand)]"
        : "text-ink-2 hover:bg-surface-2 hover:text-ink"
    }`;

  return (
    <aside className="hidden shrink-0 flex-col border-r border-line bg-surface/80 backdrop-blur md:flex md:h-full md:w-56 xl:w-60">
      {/* 品牌区：渐变徽标（全屏仅有的 2 处辉光之一）+ 字标 + EN kicker + 监测状态 chip */}
      <div className="px-4 pt-5 pb-4">
        <div className="flex items-center gap-2.5">
          <span
            aria-hidden="true"
            className="grid size-8 shrink-0 place-items-center rounded-[10px] bg-gradient-brand text-sm glow-brand"
          >
            📡
          </span>
          <div className="min-w-0">
            <div className="font-display text-base font-semibold tracking-tight">
              <span className="text-ink">auto</span>
              <span className="text-gradient">News</span>
            </div>
            <div className="font-data text-[10px] tracking-[0.18em] text-ink-3">
              MISSION CONTROL
            </div>
          </div>
        </div>
        <div className="mt-3 inline-flex items-center gap-1.5 rounded-chip border border-line bg-surface-2/60 px-2.5 py-1">
          <span aria-hidden="true" className="size-1.5 rounded-full bg-success animate-blink" />
          <span className="text-[11px] text-ink-2">
            监测中 · <span className="font-data">{TOPICS.length}</span> 个领域
          </span>
        </div>
      </div>

      <div className={kickerCls}>今日信号</div>
      <nav className="mt-1.5 space-y-0.5 px-2 text-sm">
        <button type="button" className={itemCls(view === "all")} onClick={() => onViewChange("all")}>
          全部
        </button>
        <button
          type="button"
          className={itemCls(view === "starred")}
          onClick={() => onViewChange("starred")}
        >
          收藏
          <span
            className={`ml-auto rounded-chip px-1.5 py-0.5 font-data text-[11px] ${
              view === "starred" ? "bg-brand/15 text-brand-ink" : "bg-surface-2 text-ink-2"
            }`}
          >
            {starredCount}
          </span>
        </button>
      </nav>

      <div className={`mt-6 ${kickerCls}`}>关注领域</div>
      <div className="mt-1.5 space-y-0.5 px-2 text-sm">
        {TOPICS.map((d, i) => (
          <button
            key={d.id}
            type="button"
            className={itemCls(view === "domain" && activeDomain === d.id)}
            onClick={() => onDomainSelect(d.id)}
          >
            <span
              className={`size-2 shrink-0 rounded-full ${DOMAIN_DOT[i % DOMAIN_DOT.length]}`}
              aria-hidden="true"
            />
            <span className="truncate">{d.label}</span>
          </button>
        ))}
      </div>

      <div className="mt-auto border-t border-line px-4 py-4 text-xs text-ink-3">
        <div className="text-[11px] font-medium tracking-[0.08em]">快捷键</div>
        <div className="mt-2 space-y-1.5">
          <p className="flex items-center gap-1">
            <kbd className={kbdCls}>↑↓</kbd>
            <span>/</span>
            <kbd className={kbdCls}>J</kbd>
            <kbd className={kbdCls}>K</kbd>
            <span className="ml-0.5">切换</span>
          </p>
          <p className="flex items-center gap-1">
            <kbd className={kbdCls}>O</kbd>
            <span className="ml-0.5">打开原文</span>
            <kbd className={kbdCls}>/</kbd>
            <span className="ml-0.5">搜索</span>
          </p>
        </div>
        <p className="mt-3 leading-relaxed">登录后 👍/👎 会让推荐更懂你</p>
      </div>
    </aside>
  );
}
