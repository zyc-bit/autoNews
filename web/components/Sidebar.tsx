export type SidebarView = "all" | "starred";

/** 左侧固定导航栏。收藏为 localStorage 本地方案；登录/评论/领域订阅在 B 阶段接入。 */
export default function Sidebar({
  view,
  onViewChange,
  starredCount,
}: {
  view: SidebarView;
  onViewChange: (view: SidebarView) => void;
  starredCount: number;
}) {
  const itemCls = (active: boolean) =>
    `flex w-full items-center justify-between rounded-md px-3 py-2 text-left transition-colors ${
      active
        ? "bg-indigo-50 font-medium text-indigo-700 dark:bg-indigo-950/40 dark:text-indigo-300"
        : "text-slate-500 hover:bg-slate-100/70 dark:text-slate-400 dark:hover:bg-slate-800/50"
    }`;
  return (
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
      <div className="mt-2 space-y-0.5 px-2 text-sm text-slate-500">
        <span className="block rounded-md px-3 py-1.5">AI for Science</span>
        <span className="block rounded-md px-3 py-1.5">AGI</span>
      </div>

      <div className="mt-auto space-y-1 border-t border-slate-200 px-4 py-3 text-xs text-slate-400 dark:border-slate-800">
        <div>↑↓ 或 j/k 切换 · o 打开原文 · / 搜索</div>
        <div>登录 / 评论即将上线</div>
      </div>
    </aside>
  );
}
