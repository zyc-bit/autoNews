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
    `flex w-full items-center justify-between rounded-md px-3 py-2 text-left transition-colors ${
      active
        ? "bg-indigo-50 font-medium text-indigo-700 dark:bg-indigo-950/40 dark:text-indigo-300"
        : "text-slate-500 hover:bg-slate-100/70 dark:text-slate-400 dark:hover:bg-slate-800/50"
    }`;
  const mobileTabCls = (active: boolean) =>
    `min-h-10 rounded-md px-3 py-2 text-sm font-medium transition-colors ${
      active
        ? "bg-indigo-50 text-indigo-700 dark:bg-indigo-950/50 dark:text-indigo-300"
        : "text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800"
    }`;

  return (
    <>
      <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 px-3 py-2 backdrop-blur md:hidden dark:border-slate-800 dark:bg-slate-950/95">
        <div className="flex min-w-0 items-center justify-between gap-2">
          <div className="shrink-0 font-semibold">
            auto<span className="text-indigo-600 dark:text-indigo-400">News</span>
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
              className={`h-10 w-full min-w-0 rounded-md border-0 px-2 text-sm font-medium outline-none ring-0 ${
                view === "domain"
                  ? "bg-indigo-50 text-indigo-700 dark:bg-indigo-950/50 dark:text-indigo-300"
                  : "bg-transparent text-slate-600 dark:text-slate-300"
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

      <aside className="hidden w-52 shrink-0 flex-col border-r border-slate-200 md:flex md:h-full dark:border-slate-800">
        <div className="px-4 py-4">
          <div className="font-semibold">
            auto<span className="text-indigo-600 dark:text-indigo-400">News</span>
          </div>
          <div className="text-xs text-slate-400">前沿动态 · 可追溯</div>
        </div>

        <nav className="space-y-0.5 px-2 text-sm">
          <button className={itemCls(view === "all")} onClick={() => onViewChange("all")}>
            今日信号
          </button>
          <button className={itemCls(view === "starred")} onClick={() => onViewChange("starred")}>
            收藏
            <span className="text-xs tabular-nums text-slate-400">{starredCount}</span>
          </button>
        </nav>

        <div className="mt-6 px-4 text-xs font-medium uppercase tracking-wide text-slate-400">
          关注领域
        </div>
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

        <div className="mt-auto space-y-2 border-t border-slate-200 px-4 py-3 text-xs text-slate-400 dark:border-slate-800">
          <div className="flex items-center justify-between">
            <span>主题</span>
            <ThemeToggle />
          </div>
          <div>↑↓ 或 j/k 切换 · o 打开原文 · / 搜索</div>
          <div>登录 / 评论即将上线</div>
        </div>
      </aside>
    </>
  );
}
