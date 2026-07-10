import ThemeToggle from "./ThemeToggle";
import { TOPICS } from "@/lib/topics";

export type SidebarView = "all" | "starred" | "domain";

/** 左侧固定导航栏。收藏为 localStorage 本地方案；登录/评论/领域订阅在 B 阶段接入。 */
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
  const itemCls = (active: boolean) =>
    `flex h-9 w-full items-center justify-between gap-2 rounded-md px-3 text-left transition-colors duration-150 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand ${
      active ? "bg-brand-soft font-medium text-brand-ink" : "text-ink-2 hover:bg-surface-2"
    }`;
  const mobileTabCls = (active: boolean) =>
    `min-h-10 rounded-md px-3 py-2 text-sm font-medium transition-colors duration-150 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand ${
      active ? "bg-brand-soft text-brand-ink" : "text-ink-2 hover:bg-surface-2"
    }`;

  return (
    <>
      <header className="sticky top-0 z-30 border-b border-line bg-surface/95 px-3 py-2 backdrop-blur md:hidden">
        <div className="flex min-w-0 items-center justify-between gap-2">
          <div className="shrink-0 text-base font-semibold tracking-tight">
            <span className="text-ink">auto</span>
            <span className="bg-gradient-to-r from-[#6366f1] to-[#8b5cf6] bg-clip-text text-transparent">
              News
            </span>
          </div>
          <ThemeToggle />
        </div>
        <nav
          className="mt-2 grid grid-cols-[minmax(0,0.8fr)_minmax(0,1fr)_minmax(0,1.5fr)] gap-1"
          aria-label="主导航"
        >
          <button
            type="button"
            className={mobileTabCls(view === "all")}
            onClick={() => onViewChange("all")}
          >
            全部
          </button>
          <button
            type="button"
            className={mobileTabCls(view === "starred")}
            onClick={() => onViewChange("starred")}
          >
            收藏 {starredCount > 0 ? starredCount : ""}
          </button>
          <label className="min-w-0">
            <span className="sr-only">选择领域</span>
            <select
              aria-label="选择领域"
              value={view === "domain" ? (activeDomain ?? "") : ""}
              onChange={(event) => {
                if (event.target.value) onDomainSelect(event.target.value);
              }}
              className={`h-10 w-full min-w-0 rounded-md border-0 px-2 text-sm font-medium outline-none ring-0 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand ${
                view === "domain" ? "bg-brand-soft text-brand-ink" : "bg-transparent text-ink-2"
              }`}
            >
              <option value="">领域</option>
              {TOPICS.map((topic) => (
                <option key={topic.id} value={topic.id}>
                  {topic.label}
                </option>
              ))}
            </select>
          </label>
        </nav>
      </header>

      <aside className="hidden shrink-0 flex-col border-r border-line bg-surface md:flex md:h-full md:w-56 xl:w-60">
        <div className="px-4 py-4">
          <div className="text-base font-semibold tracking-tight">
            <span className="text-ink">auto</span>
            <span className="bg-gradient-to-r from-[#6366f1] to-[#8b5cf6] bg-clip-text text-transparent">
              News
            </span>
          </div>
          <div className="mt-0.5 text-xs text-ink-3">前沿动态 · 可追溯</div>
        </div>

        <nav className="space-y-0.5 px-2 text-sm">
          <button className={itemCls(view === "all")} onClick={() => onViewChange("all")}>
            今日信号
          </button>
          <button className={itemCls(view === "starred")} onClick={() => onViewChange("starred")}>
            收藏
            <span className="rounded-full bg-surface-2 px-1.5 py-0.5 text-xs tabular-nums text-ink-2">
              {starredCount}
            </span>
          </button>
        </nav>

        <div className="mt-6 px-4 text-xs tracking-wide text-ink-3">关注领域</div>
        <div className="mt-2 space-y-0.5 px-2 text-sm">
          {TOPICS.map((d) => (
            <button
              key={d.id}
              className={itemCls(view === "domain" && activeDomain === d.id)}
              onClick={() => onDomainSelect(d.id)}
            >
              {d.label}
            </button>
          ))}
        </div>

        <div className="mt-auto border-t border-line px-4 py-4 text-xs text-ink-3">
          <div className="flex items-center justify-between">
            <span className="text-ink-2">主题</span>
            <ThemeToggle />
          </div>
          <div className="mt-3 space-y-1.5 leading-relaxed">
            <p>↑↓ 或 j/k 切换 · o 打开原文 · / 搜索</p>
            <p>登录 / 评论即将上线</p>
          </div>
        </div>
      </aside>
    </>
  );
}
