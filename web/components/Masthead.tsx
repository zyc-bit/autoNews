"use client";

// 报头：刊头（字标 + 出版日期 + 控制台入口）+ 栏目导航（领域）。
// 报纸的刊头下面就是栏目条，领域放在这里既符合这套排版语言，也让「换个方向看」
// 从命令面板里的隐藏动作变成一眼可见、一次点击的常驻入口。
// 底部一条进度线告诉读者这条长河还剩多少——展开几条之后页面会很长。

import { motion, useReducedMotion, useScroll, useSpring } from "framer-motion";
import { formatDate, formatWeekday } from "@/lib/format";
import { TOPICS } from "@/lib/topics";
import NotificationCenter from "./NotificationCenter";
import ThemeToggle from "./ThemeToggle";
import UserMenu from "./UserMenu";

export default function Masthead({
  reportDate,
  topicId,
  onTopicChange,
  starredActive,
  onOpenPalette,
  onOpenSignal,
}: {
  reportDate: string | null;
  topicId: string | null;
  /** null = 全部信号。 */
  onTopicChange: (topicId: string | null) => void;
  starredActive: boolean;
  onOpenPalette: () => void;
  onOpenSignal: (id: string) => void;
}) {
  const reduceMotion = useReducedMotion();
  const { scrollYProgress } = useScroll();
  const progress = useSpring(scrollYProgress, { stiffness: 180, damping: 32, restDelta: 0.001 });

  const navItemClass = (active: boolean) =>
    `relative shrink-0 whitespace-nowrap px-4 py-2.5 text-[17px] transition-colors duration-150 focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-brand ${
      active ? "font-semibold text-brand-ink" : "text-ink-2 hover:text-ink"
    }`;

  const underline = (
    <motion.span
      layoutId="topic-underline"
      aria-hidden="true"
      className="absolute inset-x-2 bottom-0 h-[2px] rounded-full bg-gradient-brand"
      transition={{ type: "spring", stiffness: 420, damping: 38 }}
    />
  );

  return (
    <header className="panel-glass sticky top-0 z-40 border-x-0 border-t-0">
      <div className="mx-auto flex h-[54px] max-w-[1440px] items-center gap-3 px-4 sm:px-7 xl:px-10">
        <a
          href="#top"
          className="shrink-0 font-serif text-[20px] font-bold tracking-[0.01em] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
        >
          <span className="text-ink">auto</span>
          <span className="text-gradient">News</span>
        </a>

        <div className="hidden flex-1 items-center justify-center gap-2 text-[13px] md:flex">
          {reportDate && (
            <>
              <span className="font-medium text-ink-2">{formatDate(reportDate)}</span>
              <span className="text-ink-3">{formatWeekday(reportDate)}</span>
            </>
          )}
        </div>

        <div className="ml-auto flex shrink-0 items-center gap-2 md:ml-0">
          <button
            type="button"
            onClick={onOpenPalette}
            aria-label="打开命令面板"
            className="inline-flex h-8 items-center gap-2 rounded-chip border border-line px-3 text-[12px] text-ink-3 transition-colors duration-150 hover:border-brand/50 hover:text-brand-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
          >
            <span>搜索</span>
            <kbd className="rounded border border-line bg-surface-2 px-1 font-data text-[10px]">⌘K</kbd>
          </button>
          <NotificationCenter onOpenItem={onOpenSignal} />
          <ThemeToggle compact />
          <UserMenu compact />
        </div>
      </div>

      {/* 栏目导航：窄屏可横向滑动，滚动条隐藏（左右两端有渐隐遮罩提示还有内容） */}
      <nav aria-label="领域导航" className="relative border-t border-line/70">
        <div className="mx-auto max-w-[1440px] px-2 sm:px-5 xl:px-8">
          <div className="flex items-stretch overflow-x-auto [-ms-overflow-style:none] [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
            <button
              type="button"
              onClick={() => onTopicChange(null)}
              className={navItemClass(topicId === null && !starredActive)}
            >
              全部
              {topicId === null && !starredActive && underline}
            </button>
            {TOPICS.map((topic) => (
              <button
                key={topic.id}
                type="button"
                onClick={() => onTopicChange(topicId === topic.id ? null : topic.id)}
                aria-pressed={topicId === topic.id}
                className={navItemClass(topicId === topic.id)}
              >
                {topic.label}
                {topicId === topic.id && underline}
              </button>
            ))}
          </div>
        </div>
      </nav>

      {/* 刊头下的细线 + 阅读进度 */}
      <div aria-hidden="true" className="relative h-[3px] border-t border-line-2">
        <motion.div
          className="absolute inset-y-0 left-0 w-full origin-left bg-gradient-brand"
          style={{ scaleX: reduceMotion ? scrollYProgress : progress }}
        />
      </div>
    </header>
  );
}
