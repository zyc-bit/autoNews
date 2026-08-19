import type { Metadata } from "next";
import AmbientBackground from "@/components/ui/AmbientBackground";
import MessageBoard from "@/components/board/MessageBoard";
import NotificationCenter from "@/components/auth/NotificationCenter";
import ThemeToggle from "@/components/ui/ThemeToggle";
import UserMenu from "@/components/auth/UserMenu";

export const metadata: Metadata = {
  title: "我要发帖 · autoNews",
  description: "写一篇帖子，分享发现，并参与回复。",
};

const FOCUS_RING =
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand";

export default function BoardPage() {
  return (
    <div className="app-shell relative isolate min-h-screen bg-canvas text-ink">
      <AmbientBackground />

      <header className="panel-glass sticky top-0 z-40 border-x-0 border-t-0">
        <div className="mx-auto flex h-[58px] max-w-6xl items-center gap-3 px-4 sm:px-6">
          <a
            href="/"
            aria-label="返回 autoNews 首页"
            className={`shrink-0 rounded-md font-serif text-[20px] font-bold tracking-[0.01em] ${FOCUS_RING}`}
          >
            <span className="text-ink">auto</span>
            <span className="text-gradient">News</span>
          </a>

          <nav aria-label="主导航" className="ml-2 hidden items-center gap-1 sm:flex">
            <a
              href="/"
              className={`rounded-chip px-3 py-1.5 text-xs text-ink-3 transition-colors duration-[180ms] hover:bg-surface-2 hover:text-ink ${FOCUS_RING}`}
            >
              信号长河
            </a>
            {/* 当前态用 accent 紫，和报头里那个紫色发帖入口对上——
                点过来之后颜色不变，动线才是连着的。 */}
            <a
              href="/board/"
              aria-current="page"
              className={`rounded-chip border border-accent/45 bg-accent/10 px-3 py-1.5 text-xs font-semibold text-accent ${FOCUS_RING}`}
            >
              我要发帖
            </a>
          </nav>

          <span className="ml-auto hidden font-data text-[10px] uppercase tracking-[0.22em] text-ink-3 md:block">
            Open discussion channel
          </span>
          <div className="ml-auto flex shrink-0 items-center gap-2 md:ml-0">
            <NotificationCenter />
            <ThemeToggle compact />
            <UserMenu compact />
          </div>
        </div>
        <div aria-hidden="true" className="h-[3px] border-t border-line-2 bg-gradient-brand opacity-80" />
      </header>

      <main className="relative z-10 px-4 pb-20 pt-5 sm:px-6 sm:pt-8">
        <MessageBoard />
      </main>

      <footer className="relative z-10 mx-auto max-w-6xl px-4 pb-10 text-center text-[11px] text-ink-3">
        <span className="font-data uppercase tracking-[0.18em]">
          Posting channel · Friendly, focused, verifiable
        </span>
      </footer>
    </div>
  );
}
