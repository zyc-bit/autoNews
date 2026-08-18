"use client";

import { motion, useReducedMotion, type Variants } from "framer-motion";

/** 入场编排：整体交错淡入上移，缓动与设计令牌 --ease-emphasized 一致。 */
const container: Variants = {
  hidden: {},
  show: { transition: { staggerChildren: 0.12, delayChildren: 0.05 } },
};
const item: Variants = {
  hidden: { opacity: 0, y: 14 },
  show: { opacity: 1, y: 0, transition: { duration: 0.55, ease: [0.16, 1, 0.3, 1] } },
};

function Kbd({ children }: { children: string }) {
  return (
    <kbd className="rounded border border-line-2/60 bg-surface/70 px-1.5 py-px font-data text-[10px] font-medium text-ink-2">
      {children}
    </kbd>
  );
}

/** 空数据态：待机雷达 + 交错入场 + 标题/次文案/快捷键提示行，整体偏上 1/3 摆放。 */
export default function EmptyState() {
  const reduce = useReducedMotion();

  return (
    <motion.div
      variants={container}
      initial="hidden"
      animate="show"
      className="flex min-h-[70vh] flex-col items-center px-6 pt-[16vh] text-center"
    >
      {/* 待机雷达：同心环 + 旋转扫描扇区 + 中心天线（prefers-reduced-motion 下停转） */}
      <motion.div variants={item} className="relative flex size-32 items-center justify-center" aria-hidden="true">
        <span className="absolute inset-0 rounded-full border border-brand/20" />
        <span className="absolute inset-4 overflow-hidden rounded-full border border-brand/25">
          <motion.span
            className="absolute inset-0 rounded-full"
            style={{
              background:
                "conic-gradient(from 0deg, color-mix(in srgb, var(--brand) 45%, transparent), transparent 28%)",
            }}
            animate={reduce ? undefined : { rotate: 360 }}
            transition={{ duration: 3.2, repeat: Infinity, ease: "linear" }}
          />
        </span>
        <span className="panel-glass relative flex size-14 items-center justify-center rounded-full glow-brand">
          <svg
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth={1.5}
            strokeLinecap="round"
            className="size-6 text-brand"
          >
            <circle cx="12" cy="12" r="9" opacity={0.35} />
            <circle cx="12" cy="12" r="4.5" opacity={0.55} />
            <line x1="12" y1="12" x2="19" y2="8" />
            <circle cx="15.6" cy="14.8" r="1.1" fill="currentColor" stroke="none" />
          </svg>
        </span>
      </motion.div>

      <motion.p variants={item} className="mt-7 font-data text-[11px] uppercase tracking-[0.35em] text-brand/80">
        Standby · No Signal
      </motion.p>
      <motion.p variants={item} className="mt-3 text-[15px] font-semibold text-ink">
        还没有数据
      </motion.p>
      <motion.p variants={item} className="mt-2 max-w-sm text-[13px] leading-relaxed text-ink-3">
        请确认内网后端服务已启动，且今日流水线（
        <code className="rounded bg-surface-2 px-1 font-data text-ink-2">autonews run</code>
        ）已成功运行。
      </motion.p>
      <motion.p
        variants={item}
        className="mt-7 flex flex-wrap items-center justify-center gap-x-1.5 gap-y-1 text-xs text-ink-3"
      >
        <Kbd>J</Kbd>
        <span>/</span>
        <Kbd>K</Kbd>
        <span className="mr-2">切换</span>
        <Kbd>O</Kbd>
        <span className="mr-2">打开原文</span>
        <Kbd>/</Kbd>
        <span>搜索</span>
      </motion.p>
    </motion.div>
  );
}
