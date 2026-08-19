"use client";

// 全站强制通知门控：普通页面在确认当前公告版本前始终不可交互。
// 管理后台必须保持可进入，否则管理员无法在公告接口异常时修正内容。

import {
  useEffect,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from "react";
import { usePathname } from "next/navigation";
import { getSiteNotice, type ApiSiteNotice } from "@/lib/api";

const READ_REVISION_KEY = "autonews.site-notice.read.v1";
const HIDDEN_PREFIXES = ["/admin"];
const LOAD_TIMEOUT_MS = 10_000;

type GateState =
  | { status: "loading" }
  | { status: "ready"; notice: ApiSiteNotice }
  | { status: "error" }
  | { status: "dismissed"; pathname: string | null };

function isHiddenRoute(pathname: string | null): boolean {
  if (!pathname) return false;
  return HIDDEN_PREFIXES.some(
    (prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`),
  );
}

function isValidNotice(notice: ApiSiteNotice): boolean {
  return (
    typeof notice.content === "string" &&
    notice.content.trim().length > 0 &&
    Number.isSafeInteger(notice.revision) &&
    notice.revision > 0
  );
}

function hasReadRevision(revision: number): boolean {
  try {
    return window.localStorage.getItem(READ_REVISION_KEY) === String(revision);
  } catch {
    // 隐私模式或禁用存储时宁可再次提示，也不能绕过通知。
    return false;
  }
}

function getSiteNoticeWithTimeout(): Promise<ApiSiteNotice> {
  return new Promise((resolve, reject) => {
    const timeout = window.setTimeout(
      () => reject(new Error("site notice request timed out")),
      LOAD_TIMEOUT_MS,
    );
    getSiteNotice().then(
      (notice) => {
        window.clearTimeout(timeout);
        resolve(notice);
      },
      (cause) => {
        window.clearTimeout(timeout);
        reject(cause);
      },
    );
  });
}

export default function SiteNoticeGate({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const hiddenRoute = isHiddenRoute(pathname);
  const [state, setState] = useState<GateState>({ status: "loading" });
  const [retryKey, setRetryKey] = useState(0);
  const dialogRef = useRef<HTMLElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const actionRef = useRef<HTMLButtonElement>(null);

  // 普通页面首屏即从 loading 阻塞态开始。回到 /admin 时重置状态，保证之后再
  // 进入普通页面会重新核对服务端 revision，而不是沿用进入后台前的内存快照。
  useEffect(() => {
    if (hiddenRoute) {
      setState({ status: "loading" });
      return;
    }

    let active = true;
    setState({ status: "loading" });
    getSiteNoticeWithTimeout()
      .then((notice) => {
        if (!active) return;
        if (!isValidNotice(notice)) {
          setState({ status: "error" });
          return;
        }
        setState(
          hasReadRevision(notice.revision)
            ? { status: "dismissed", pathname }
            : { status: "ready", notice },
        );
      })
      .catch(() => {
        if (active) setState({ status: "error" });
      });

    return () => {
      active = false;
    };
  }, [hiddenRoute, pathname, retryKey]);

  // 静态 layout 在普通路由之间不会重新挂载；从 bfcache 恢复或重新切回标签页
  // 时也重新核对 revision，让管理员刚发布的版本在下一次进入站点时生效。
  useEffect(() => {
    const recheck = () => {
      setState({ status: "loading" });
      setRetryKey((value) => value + 1);
    };
    const onPageShow = (event: PageTransitionEvent) => {
      if (event.persisted) recheck();
    };
    const onVisibilityChange = () => {
      if (document.visibilityState === "visible") recheck();
    };
    window.addEventListener("pageshow", onPageShow);
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => {
      window.removeEventListener("pageshow", onPageShow);
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, []);

  const blocked =
    !hiddenRoute &&
    !(state.status === "dismissed" && state.pathname === pathname);

  // 通知存在期间禁止页面滚动，并在解除门控后恢复进入前的滚动策略与焦点。
  useEffect(() => {
    if (!blocked) return;
    const previousOverflow = document.body.style.overflow;
    const previousFocus =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
    document.body.style.overflow = "hidden";

    return () => {
      document.body.style.overflow = previousOverflow;
      if (previousFocus?.isConnected) previousFocus.focus({ preventScroll: true });
    };
  }, [blocked]);

  // 正常焦点位于 dialog 内时由 onKeyDown 阻断底层快捷键；若浏览器或辅助
  // 技术把焦点移到 body，则在捕获阶段兜底拦截并送回通知内部。
  useEffect(() => {
    if (!blocked) return;
    const keepKeyboardInsideDialog = (event: KeyboardEvent) => {
      const target = event.target;
      if (target instanceof Node && dialogRef.current?.contains(target)) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      const focusTarget =
        state.status === "ready"
          ? contentRef.current
          : actionRef.current ?? dialogRef.current;
      focusTarget?.focus({ preventScroll: true });
    };
    document.addEventListener("keydown", keepKeyboardInsideDialog, true);
    return () => document.removeEventListener("keydown", keepKeyboardInsideDialog, true);
  }, [blocked, state.status]);

  // 正文载入后先聚焦可滚动内容，确保读屏播报且纯键盘也能读完长通知；
  // loading 聚焦对话框本身，error 则聚焦“重新加载”。
  useEffect(() => {
    if (!blocked) return;
    const frame = window.requestAnimationFrame(() => {
      const target =
        state.status === "ready"
          ? contentRef.current
          : state.status === "error"
            ? actionRef.current
            : dialogRef.current;
      target?.focus({ preventScroll: true });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [blocked, state.status]);

  const handleDialogKeyDown = (event: ReactKeyboardEvent<HTMLElement>) => {
    // 底层页面有 /、J/K/O、Cmd/Ctrl+K 等全局快捷键。所有按键都截在门控层；
    // Tab 始终留在正文与唯一动作之间，Enter/Space 的按钮默认行为仍然保留。
    event.stopPropagation();
    // Next/React 可能把合成事件委托在 document；同一节点上由业务代码注册的
    // 原生监听器不会被 stopPropagation 截住，需要一并阻止其继续执行。
    event.nativeEvent.stopImmediatePropagation();
    if (event.key === "Escape") {
      event.preventDefault();
      return;
    }
    if (
      state.status === "ready" &&
      document.activeElement === contentRef.current &&
      contentRef.current
    ) {
      const content = contentRef.current;
      const page = Math.max(80, content.clientHeight * 0.8);
      const scrollBy = (top: number) => {
        event.preventDefault();
        content.scrollBy({ top, behavior: "auto" });
      };
      if (event.key === "ArrowDown") return scrollBy(40);
      if (event.key === "ArrowUp") return scrollBy(-40);
      if (event.key === "PageDown") return scrollBy(page);
      if (event.key === "PageUp") return scrollBy(-page);
      if (event.key === " " || event.key === "Spacebar") {
        return scrollBy(event.shiftKey ? -page : page);
      }
      if (event.key === "Home" || event.key === "End") {
        event.preventDefault();
        content.scrollTo({
          top: event.key === "Home" ? 0 : content.scrollHeight,
          behavior: "auto",
        });
        return;
      }
    }
    if (event.key === "Tab") {
      event.preventDefault();
      if (state.status === "ready" && contentRef.current && actionRef.current) {
        const target = event.shiftKey
          ? document.activeElement === contentRef.current
            ? actionRef.current
            : contentRef.current
          : document.activeElement === actionRef.current
            ? contentRef.current
            : actionRef.current;
        target.focus({ preventScroll: true });
      } else {
        (actionRef.current ?? dialogRef.current)?.focus({ preventScroll: true });
      }
    }
  };

  const acknowledge = () => {
    if (state.status !== "ready") return;
    try {
      window.localStorage.setItem(READ_REVISION_KEY, String(state.notice.revision));
    } catch {
      // 存储失败不妨碍本次阅读；下次进入时会再次展示同一版本。
    }
    setState({ status: "dismissed", pathname });
  };

  const retry = () => {
    setState({ status: "loading" });
    setRetryKey((value) => value + 1);
  };

  if (hiddenRoute) return <>{children}</>;

  return (
    <>
      {blocked ? (
        <div
          className="fixed inset-0 z-[100] flex items-center justify-center bg-canvas/80 p-4 backdrop-blur-xl"
          role="presentation"
          onPointerDown={(event) => {
            if (event.target !== event.currentTarget) return;
            event.preventDefault();
            const focusTarget =
              state.status === "ready"
                ? contentRef.current
                : actionRef.current ?? dialogRef.current;
            focusTarget?.focus({ preventScroll: true });
          }}
        >
          <section
            ref={dialogRef}
            role="dialog"
            aria-modal="true"
            aria-labelledby="site-notice-title"
            aria-describedby="site-notice-content"
            aria-busy={state.status === "loading"}
            tabIndex={-1}
            onKeyDown={handleDialogKeyDown}
            className="card-holo relative flex max-h-[85vh] w-full max-w-lg flex-col overflow-hidden rounded-pop shadow-pop outline-none"
          >
            <span
              aria-hidden="true"
              className="absolute inset-x-0 top-0 h-[2px] bg-gradient-brand"
            />

            <header className="shrink-0 border-b border-line/70 px-6 pb-4 pt-6 sm:px-7">
              <p className="font-data text-[10px] uppercase tracking-[0.28em] text-brand/80">
                Site Notice
              </p>
              <h1 id="site-notice-title" className="mt-2 font-display text-xl font-semibold text-ink">
                网站通知
              </h1>
            </header>

            <div
              ref={contentRef}
              id="site-notice-content"
              aria-live="polite"
              aria-atomic="true"
              tabIndex={state.status === "ready" ? 0 : -1}
              className="min-h-0 flex-1 overflow-y-auto px-6 py-6 outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-brand/50 sm:px-7"
            >
              {state.status === "loading" ? (
                <div role="status" className="flex items-center gap-3 py-6 text-sm text-ink-3">
                  <span aria-hidden="true" className="size-2 animate-blink rounded-full bg-brand" />
                  正在载入通知…
                </div>
              ) : state.status === "error" ? (
                <div role="alert" className="py-4">
                  <p className="text-sm font-medium text-danger">通知加载失败</p>
                  <p className="mt-2 text-[13px] leading-relaxed text-ink-3">
                    请检查网络连接并重新加载。通知成功载入并确认前，网站内容暂不可访问。
                  </p>
                </div>
              ) : state.status === "ready" ? (
                <p className="whitespace-pre-wrap break-words text-[15px] leading-8 text-ink-2">
                  {state.notice.content}
                </p>
              ) : null}
            </div>

            <footer className="flex min-h-16 shrink-0 items-center justify-end border-t border-line/70 bg-surface/70 px-6 py-3.5 sm:px-7">
              {state.status === "ready" ? (
                <button
                  ref={actionRef}
                  type="button"
                  onClick={acknowledge}
                  aria-describedby="site-notice-content"
                  className="rounded-chip bg-brand px-6 py-2 text-sm font-semibold text-canvas transition-all duration-150 hover:glow-brand focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
                >
                  已读
                </button>
              ) : state.status === "error" ? (
                <button
                  ref={actionRef}
                  type="button"
                  onClick={retry}
                  className="rounded-chip bg-brand px-6 py-2 text-sm font-semibold text-canvas transition-all duration-150 hover:glow-brand focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
                >
                  重新加载
                </button>
              ) : (
                <span className="font-data text-[10px] uppercase tracking-[0.18em] text-ink-3">
                  Loading
                </span>
              )}
            </footer>
          </section>
        </div>
      ) : null}

      <div
        inert={blocked ? true : undefined}
        aria-hidden={blocked ? true : undefined}
        className={blocked ? "pointer-events-none select-none blur-xl" : undefined}
      >
        {children}
      </div>
    </>
  );
}
