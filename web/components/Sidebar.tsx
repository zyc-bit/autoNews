// 左侧固定导航栏。本阶段为只读展示，收藏/登录/关注领域订阅在 B 阶段接入。
export default function Sidebar() {
  return (
    <aside className="hidden w-52 shrink-0 flex-col border-r border-slate-200 md:flex md:h-full dark:border-slate-800">
      <div className="px-4 py-4">
        <div className="font-semibold">autoNews</div>
        <div className="text-xs text-slate-400">前沿动态 · 可追溯</div>
      </div>

      <nav className="space-y-0.5 px-2 text-sm">
        <span className="flex items-center rounded-md bg-slate-100 px-3 py-2 font-medium dark:bg-slate-800">
          今日信号
        </span>
        <span className="flex items-center justify-between rounded-md px-3 py-2 text-slate-400">
          收藏 <span className="text-[10px]">待登录</span>
        </span>
      </nav>

      <div className="mt-6 px-4 text-xs font-medium uppercase tracking-wide text-slate-400">
        关注领域
      </div>
      <div className="mt-2 space-y-0.5 px-2 text-sm text-slate-500">
        <span className="block rounded-md px-3 py-1.5">AI for Science</span>
        <span className="block rounded-md px-3 py-1.5">AGI</span>
      </div>

      <div className="mt-auto border-t border-slate-200 px-4 py-3 text-xs text-slate-400 dark:border-slate-800">
        登录 / 评论 / 收藏即将上线
      </div>
    </aside>
  );
}
