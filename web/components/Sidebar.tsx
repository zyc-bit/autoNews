import ThemeToggle from "./ThemeToggle";

export type SidebarView = "all" | "starred" | "domain";

// id 对齐 config/topics.yaml 的主题 id（量子计算 / AI推理系统暂无对应后端主题，待补充）。
const DOMAINS: { id: string; label: string }[] = [
  { id: "ai4s", label: "AI for Science" },
  { id: "agi", label: "AGI" },
  { id: "superintelligent_compute", label: "超智融合计算" },
  { id: "quantum_computing", label: "量子计算" },
  { id: "ai_inference_systems", label: "AI推理系统" },
];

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
      <div className="mt-2 space-y-0.5 px-2 text-sm">
        {DOMAINS.map((d) => (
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
  );
}
