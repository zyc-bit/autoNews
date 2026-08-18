"use client";

// 报头：刊头（字标 + 出版日期 + 控制台入口）+ 栏目导航（领域）。
// 报纸的刊头下面就是栏目条，领域放在这里既符合这套排版语言，也让「换个方向看」
// 从命令面板里的隐藏动作变成一眼可见、一次点击的常驻入口。
// 底部一条进度线告诉读者这条长河还剩多少——展开几条之后页面会很长。

import { motion, useReducedMotion, useScroll, useSpring } from "framer-motion";
import { formatDate, formatWeekday } from "@/lib/shared/format";
import { TOPICS } from "@/lib/brief/topics";
import NotificationCenter from "../auth/NotificationCenter";
import ThemeToggle from "../ui/ThemeToggle";
import UserMenu from "../auth/UserMenu";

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

      {/* 栏目导航：窄屏可横向滑动，滚动条隐藏（左右两端有渐隐遮罩提示还有内容）。
          发帖入口不是一个「领域」，所以它固定在滚动区之外的右侧——栏目再多也挤不掉它，
          辉光也不会被滚动容器的裁剪吃掉。 */}
      <nav aria-label="领域与社区导航" className="relative border-t border-line/70">
        <div className="mx-auto flex max-w-[1440px] items-stretch gap-1 px-2 sm:px-5 xl:px-8">
          <div className="flex min-w-0 flex-1 items-stretch overflow-x-auto [-ms-overflow-style:none] [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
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

          <span aria-hidden="true" className="my-2 w-px shrink-0 bg-line-2/80" />

          {/* 社区入口：用 accent 紫和长河里那个青色主动作分家，两个 CTA 才不会抢同一种色。
              末尾的呼吸圆点是「里面正有人在聊」的暗示，比多加一行说明省地方。 */}
          <a
            href="/board/#compose"
            className="cta-pulse-accent group relative my-1.5 inline-flex shrink-0 items-center gap-1.5 self-center whitespace-nowrap rounded-chip border border-accent/45 bg-accent/10 px-3.5 py-1.5 text-[15px] font-semibold text-accent transition-colors duration-150 hover:border-accent hover:bg-accent/15 hover:glow-accent focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
          >
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth={1.7}
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
              className="size-4"
            >
              <path d="M21 11.5a8.38 8.38 0 0 1-9 8.5 9.6 9.6 0 0 1-4.1-.9L3 21l1.9-4.1A8.2 8.2 0 0 1 3 11.5 8.38 8.38 0 0 1 12 3a8.38 8.38 0 0 1 9 8.5Z" />
            </svg>
            我要发帖
            <span
              aria-hidden="true"
              className="ml-0.5 size-1.5 shrink-0 animate-blink rounded-full bg-accent"
            />
          </a>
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
