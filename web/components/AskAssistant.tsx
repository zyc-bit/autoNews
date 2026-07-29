"use client";

// 右下角的「概念助手」入口。当前是占位版：面板能开能关、样子完整，
// 但输入被禁用，明确告诉用户功能还在开发中——背后的模型调用尚未接入。
//
// 层级刻意压在 z-40：登录框、订阅源弹窗、⌘K 命令面板都是 z-50，
// 它们打开时应该盖住这个浮标，而不是被它挡住。
//
// 它挂在根 layout 上，所以「哪些路由不要它」得由自己判断（见 HIDDEN_PREFIXES）。

import { useEffect, useRef, useState } from "react";
import { usePathname } from "next/navigation";
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";

const HINT = "看文章时有不会的概念问问我，但太难的别问，我有幻觉";
/** 气泡关过一次就不再自动弹，免得每次进站都被同一句话打断。 */
const HINT_DISMISSED_KEY = "autonews.assistant.hint.v1";

/**
 * 不出现浮标的路由前缀。
 *
 * /admin 是管理与运维面板：那里没有「文章」，「问概念」这个入口在语义上不成立，
 * 而且 74px 的浮标加提示气泡会压住仪表盘右下角的实时流。
 */
const HIDDEN_PREFIXES = ["/admin"];

/** 静态导出开了 trailingSlash，所以 /admin 与 /admin/ 两种形态都要认。 */
function isHiddenRoute(pathname: string | null): boolean {
  if (!pathname) return false;
  return HIDDEN_PREFIXES.some(
    (prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`),
  );
}

function WhaleIcon({ className }: { className: string }) {
  // 静态导出下不用 next/image：public 里的文件同源直出，省一层运行时。
  return <img src="/deepseek-official-icon.png" alt="" aria-hidden="true" className={className} />;
}

/**
 * 路由判定单独一层，AssistantDock 的 hook 在被隐藏的路由上就完全不挂载
 * （否则提示气泡的定时器还是会照常跑一遍）。
 */
export default function AskAssistant() {
  const pathname = usePathname();
  if (isHiddenRoute(pathname)) return null;
  return <AssistantDock />;
}

function AssistantDock() {
  const [open, setOpen] = useState(false);
  const [hintOpen, setHintOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const reduceMotion = useReducedMotion();

  // 首屏先让页面本身说话，1.2s 后再飘出提示。
  useEffect(() => {
    let dismissed = false;
    try {
      dismissed = window.localStorage.getItem(HINT_DISMISSED_KEY) === "1";
    } catch {
      // 隐私模式读取失败：当作没关过，照常提示
    }
    if (dismissed) return;
    const timer = window.setTimeout(() => setHintOpen(true), 1200);
    return () => window.clearTimeout(timer);
  }, []);

  const dismissHint = () => {
    setHintOpen(false);
    try {
      window.localStorage.setItem(HINT_DISMISSED_KEY, "1");
    } catch {
      // 写入失败可忽略，下次仍会提示
    }
  };

  // Esc 关闭 + 点击面板外关闭。
  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    const onPointerDown = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("pointerdown", onPointerDown);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("pointerdown", onPointerDown);
    };
  }, [open]);

  return (
    <div
      ref={rootRef}
      className="fixed right-4 z-40 flex flex-col items-end gap-2.5 sm:right-6"
      style={{ bottom: "max(1rem, env(safe-area-inset-bottom))" }}
    >
      <AnimatePresence>
        {open && (
          <motion.div
            key="panel"
            role="dialog"
            aria-label="概念助手"
            initial={reduceMotion ? false : { opacity: 0, y: 12, scale: 0.96 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={reduceMotion ? undefined : { opacity: 0, y: 8, scale: 0.97 }}
            transition={{ duration: 0.24, ease: [0.16, 1, 0.3, 1] }}
            style={{ transformOrigin: "bottom right" }}
            className={
              // 对话框可读性优先：用不透明的 surface 底，不走半透明玻璃
              "w-[min(88vw,340px)] overflow-hidden rounded-pop border border-line-2 bg-surface shadow-pop sm:w-[390px]"
            }
          >
            <header className="flex items-center gap-2.5 border-b border-line px-3.5 py-2.5">
              <span className="grid size-7 shrink-0 place-items-center rounded-lg border border-line bg-surface-2/70">
                <WhaleIcon className="size-4.5" />
              </span>
              <div className="min-w-0">
                <p className="text-[13px] font-semibold text-ink">概念助手</p>
                <p className="font-data text-[9px] uppercase tracking-[0.18em] text-ink-3">
                  Powered by DeepSeek
                </p>
              </div>
              <span className="ml-auto shrink-0 rounded-chip border border-gold/35 bg-gold/10 px-2 py-0.5 text-[10px] font-medium text-gold">
                开发中
              </span>
              <button
                type="button"
                onClick={() => setOpen(false)}
                aria-label="关闭助手"
                className="-mr-1 inline-flex size-7 shrink-0 items-center justify-center rounded-md text-ink-3 transition-colors duration-150 hover:bg-surface-2 hover:text-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
              >
                ✕
              </button>
            </header>

            <div className="space-y-3 px-3.5 py-3.5">
              {/* 助手的开场白：就是浮标旁边那句提示，进了面板仍然成立 */}
              <div className="flex items-start gap-2">
                <span className="grid size-6 shrink-0 place-items-center rounded-full border border-line bg-surface-2/70">
                  <WhaleIcon className="size-4" />
                </span>
                <p className="rounded-[12px] rounded-tl-sm border border-line bg-surface/70 px-3 py-2 text-[13px] leading-[1.7] text-ink-2">
                  {HINT}
                </p>
              </div>

              <div className="rounded-[12px] border border-dashed border-line-2 bg-surface-2/30 px-3 py-4 text-center">
                <p className="text-[13px] font-medium text-ink">此功能正在开发中，敬请期待</p>
                <p className="mt-1 text-[11.5px] text-ink-3">接入后可以就当前文章里的概念随时提问</p>
              </div>
            </div>

            {/* 输入区保留但整体禁用：让人看得出这是个对话框，同时明确现在还不能用 */}
            <div className="flex items-center gap-2 border-t border-line px-3.5 py-2.5">
              <input
                disabled
                aria-disabled="true"
                placeholder="暂不可输入"
                className="h-9 min-w-0 flex-1 cursor-not-allowed rounded-lg border border-line bg-surface-2/40 px-3 text-[13px] text-ink-3 placeholder:text-ink-3/70"
              />
              <button
                type="button"
                disabled
                aria-disabled="true"
                className="inline-flex h-9 shrink-0 cursor-not-allowed items-center rounded-lg border border-line bg-surface-2/40 px-3 text-[12.5px] text-ink-3"
              >
                发送
              </button>
            </div>
          </motion.div>
        )}
      </AnimatePresence>

      <div className="flex items-center gap-2">
        {/* 提示气泡：窄屏藏起来（那点宽度留给正文），点 × 之后不再自动弹 */}
        <AnimatePresence>
          {hintOpen && !open && (
            <motion.div
              key="hint"
              initial={reduceMotion ? false : { opacity: 0, x: 10 }}
              animate={{ opacity: 1, x: 0 }}
              exit={reduceMotion ? undefined : { opacity: 0, x: 8 }}
              transition={{ duration: 0.28, ease: [0.16, 1, 0.3, 1] }}
              className="hidden max-w-[300px] items-start gap-2 rounded-[16px] rounded-br-sm border border-brand/25 bg-surface px-3.5 py-2.5 shadow-pop sm:flex"
            >
              <button
                type="button"
                onClick={() => setOpen(true)}
                className="text-left text-[13.5px] leading-[1.65] text-ink-2 transition-colors duration-150 hover:text-brand-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
              >
                {HINT}
              </button>
              <button
                type="button"
                onClick={dismissHint}
                aria-label="不再提示"
                className="-mr-1 -mt-0.5 shrink-0 rounded p-1 text-[11px] text-ink-3 transition-colors duration-150 hover:text-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
              >
                ✕
              </button>
            </motion.div>
          )}
        </AnimatePresence>

        <button
          type="button"
          onClick={() => {
            setOpen((value) => !value);
            setHintOpen(false);
          }}
          aria-expanded={open}
          aria-label={open ? "收起概念助手" : `打开概念助手：${HINT}`}
          title={HINT}
          className={
            // 桌面端刻意做大做亮：它是全站唯一的「问一句」入口，藏起来就没人用了。
            // 常驻一层弱品牌辉光（不只 hover），在深空底上一眼能找到。
            "relative grid size-14 shrink-0 place-items-center rounded-full border border-brand/35 bg-surface shadow-[0_10px_30px_-12px_rgb(0_0_0/0.7),0_0_26px_-8px_color-mix(in_srgb,var(--brand)_55%,transparent)] transition-all duration-200 hover:border-brand/70 hover:glow-brand focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand sm:size-[74px]"
          }
        >
          <img
            src="/deepseek-whale-carrying-lobster-v2.png"
            alt=""
            aria-hidden="true"
            className="size-12 object-contain sm:size-[66px]"
          />
          {!open && (
            <span
              aria-hidden="true"
              className="absolute right-1 top-1 size-2 rounded-full bg-brand shadow-[0_0_8px_var(--brand)] sm:right-1.5 sm:top-1.5 sm:size-2.5"
            />
          )}
        </button>
      </div>
    </div>
  );
}
