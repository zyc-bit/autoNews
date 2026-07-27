"use client";

import { motion } from "framer-motion";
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

function AllSignalsIcon() {
  return (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.4" aria-hidden="true" className="size-4">
      <rect x="2.5" y="2.5" width="5.5" height="5.5" rx="1.4" />
      <rect x="12" y="2.5" width="5.5" height="5.5" rx="1.4" />
      <rect x="2.5" y="12" width="5.5" height="5.5" rx="1.4" />
      <rect x="12" y="12" width="5.5" height="5.5" rx="1.4" />
    </svg>
  );
}

function StarIcon() {
  return (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" aria-hidden="true" className="size-4">
      <path d="m10 2.4 2.28 4.62 5.1.74-3.69 3.6.87 5.08L10 14.04l-4.56 2.4.87-5.08-3.69-3.6 5.1-.74L10 2.4Z" />
    </svg>
  );
}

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
  // 导航项：激活底板用 layoutId 在条目之间平滑滑动。
  const itemCls = (active: boolean) =>
    `relative flex h-10 w-full items-center gap-2.5 overflow-hidden rounded-[11px] px-3 text-left text-sm transition-colors duration-150 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand ${
      active
        ? "font-medium text-brand-ink"
        : "text-ink-2 hover:bg-surface-2/70 hover:text-ink"
    }`;

  const activePlate = (
    <motion.span
      layoutId="sidebar-active-view"
      aria-hidden="true"
      className="absolute inset-0 rounded-[11px] border border-brand/25 bg-brand-soft shadow-[inset_2px_0_0_var(--brand),0_0_22px_-12px_var(--brand)]"
      transition={{ type: "spring", stiffness: 420, damping: 38 }}
    />
  );

  return (
    <aside className="panel-glass relative z-10 hidden shrink-0 flex-col overflow-hidden rounded-[22px] shadow-pop xl:flex xl:h-full xl:w-[248px] 2xl:w-[264px]">
      <span aria-hidden="true" className="pointer-events-none absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-brand to-transparent opacity-80" />
      {/* 品牌区：渐变徽标（全屏仅有的 2 处辉光之一）+ 字标 + EN kicker + 监测状态 chip */}
      <div className="px-4 pb-4 pt-5">
        <div className="flex items-center gap-2.5">
          <span
            aria-hidden="true"
            className="relative grid size-10 shrink-0 place-items-center overflow-hidden rounded-[13px] border border-brand/45 bg-brand/10 text-brand glow-brand"
          >
            <span className="absolute size-7 rounded-full border border-current/20" />
            <span className="absolute size-4 rounded-full border border-current/35" />
            <span className="absolute left-1/2 top-1/2 h-px w-4 origin-left -rotate-[28deg] bg-current/80" />
            <span className="size-1.5 rounded-full bg-current shadow-[0_0_10px_currentColor] animate-blink" />
          </span>
          <div className="min-w-0">
            <div className="font-display text-[17px] font-semibold tracking-tight">
              <span className="text-ink">auto</span>
              <span className="text-gradient">News</span>
            </div>
            <div className="font-data text-[10px] tracking-[0.18em] text-ink-3">
              MISSION CONTROL
            </div>
          </div>
        </div>
        <div className="mt-4 rounded-[12px] border border-line/80 bg-surface-2/45 px-3 py-2">
          <div className="flex items-center gap-2">
            <span aria-hidden="true" className="size-1.5 rounded-full bg-success shadow-[0_0_8px_var(--success)] animate-blink" />
            <span className="font-data text-[9px] uppercase tracking-[0.18em] text-ink-3">Monitoring</span>
            <span className="ml-auto font-data text-[10px] text-success">{TOPICS.length} CH</span>
          </div>
          <div aria-hidden="true" className="mt-2 flex h-3 items-end gap-[3px] text-brand">
            {[4, 8, 5, 11, 7, 10, 4, 8, 6, 12, 8, 5].map((height, index) => (
              <span key={index} className="w-px rounded-full bg-current opacity-70" style={{ height }} />
            ))}
          </div>
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto pb-3">
      <div className={kickerCls}>今日信号</div>
      <nav className="mt-1.5 space-y-0.5 px-2 text-sm">
        <motion.button
          type="button"
          whileTap={{ scale: 0.98 }}
          className={itemCls(view === "all")}
          onClick={() => onViewChange("all")}
        >
          {view === "all" && activePlate}
          <span className="relative z-10"><AllSignalsIcon /></span>
          <span className="relative z-10">全部</span>
        </motion.button>
        <motion.button
          type="button"
          whileTap={{ scale: 0.98 }}
          className={itemCls(view === "starred")}
          onClick={() => onViewChange("starred")}
        >
          {view === "starred" && activePlate}
          <span className="relative z-10"><StarIcon /></span>
          <span className="relative z-10">收藏</span>
          <span
            className={`relative z-10 ml-auto rounded-chip px-1.5 py-0.5 font-data text-[11px] ${
              view === "starred" ? "bg-brand/15 text-brand-ink" : "bg-surface-2 text-ink-2"
            }`}
          >
            {starredCount}
          </span>
        </motion.button>
      </nav>

      <div className={`mt-6 ${kickerCls}`}>关注领域</div>
      <div className="mt-1.5 space-y-0.5 px-2 text-sm">
        {TOPICS.map((d, i) => (
          <motion.button
            key={d.id}
            type="button"
            whileTap={{ scale: 0.98 }}
            className={itemCls(view === "domain" && activeDomain === d.id)}
            onClick={() => onDomainSelect(d.id)}
          >
            {view === "domain" && activeDomain === d.id && activePlate}
            <span
              className={`relative z-10 size-2 shrink-0 rounded-full shadow-[0_0_7px_currentColor] ${DOMAIN_DOT[i % DOMAIN_DOT.length]}`}
              aria-hidden="true"
            />
            <span className="relative z-10 truncate">{d.label}</span>
          </motion.button>
        ))}
      </div>
      </div>

      <div className="shrink-0 border-t border-line px-4 py-4 text-xs text-ink-3">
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
          </p>
        </div>
        <p className="mt-3 leading-relaxed">登录后 👍/👎 会让推荐更懂你</p>
      </div>
    </aside>
  );
}
