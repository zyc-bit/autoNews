"use client";

// 昵称登录弹窗：无密码（内网信任环境），同昵称幂等登录，回车即提交。
// 由 UserProvider 统一渲染；任何「需要登录」的操作都能通过 requestLogin() 唤起。
// 视觉：全息描边卡片 + 极光底层 + 辉光主按钮；AnimatePresence 处理进出动画。

import { useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { isApiError } from "@/lib/api";
import type { ApiLoginResponse } from "@/lib/api";

const MAX_NICKNAME_LEN = 32;

export default function LoginDialog({
  open,
  onClose,
  onLogin,
}: {
  open: boolean;
  onClose: () => void;
  onLogin: (nickname: string) => Promise<ApiLoginResponse>;
}) {
  const [nickname, setNickname] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [submittedName, setSubmittedName] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  // 每次打开重置表单并聚焦输入框（等入场动画起手后再聚焦）。
  useEffect(() => {
    if (!open) return;
    setNickname("");
    setError(null);
    setSubmitting(false);
    setSubmittedName(null);
    const t = window.setTimeout(() => inputRef.current?.focus(), 60);
    return () => window.clearTimeout(t);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  const submit = async () => {
    const name = nickname.trim();
    if (name.length < 1 || name.length > MAX_NICKNAME_LEN) {
      setError(`姓名需要 1–${MAX_NICKNAME_LEN} 个字符`);
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const result = await onLogin(name);
      if ("registrationRequest" in result) {
        setSubmittedName(result.registrationRequest.nickname);
        return;
      }
      onClose();
    } catch (cause) {
      setError(
        isApiError(cause)
          ? cause.status === 0
            ? "无法连接后端服务，请稍后重试"
            : cause.message
          : "登录失败，请稍后重试",
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          key="overlay"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.2 }}
          className="fixed inset-0 z-50 flex items-center justify-center bg-canvas/70 p-4 backdrop-blur-md"
          onClick={onClose}
          role="presentation"
        >
          <motion.div
            role="dialog"
            aria-modal="true"
            aria-label="姓名登录"
            initial={{ opacity: 0, scale: 0.94, y: 16 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            exit={{ opacity: 0, scale: 0.96, y: 10 }}
            transition={{ duration: 0.35, ease: [0.16, 1, 0.3, 1] }}
            className="card-holo relative w-full max-w-sm overflow-hidden rounded-pop p-6 shadow-pop"
            onClick={(e) => e.stopPropagation()}
          >
            {/* 极光辉光底层（纯装饰） */}
            <div aria-hidden="true" className="bg-aurora pointer-events-none absolute inset-0" />
            <div className="relative">
              <p className="font-data text-[11px] uppercase tracking-[0.3em] text-brand/80">
                Access · Identity
              </p>
              {submittedName ? (
                <div role="status" className="mt-4">
                  <h2 className="font-display text-lg font-semibold text-success">
                    申请已提交，请等待管理员审核
                  </h2>
                  <p className="mt-2 text-xs leading-relaxed text-ink-2">
                    “{submittedName}”已进入待审核队列。审核通过后，请再次使用该姓名登录；
                    如当前已有登录身份，该身份不会改变。
                  </p>
                  <div className="mt-5 flex justify-end">
                    <button
                      type="button"
                      onClick={onClose}
                      autoFocus
                      className="rounded-lg bg-brand px-4 py-1.5 text-sm font-medium text-canvas transition-all duration-[180ms] hover:bg-brand-ink hover:glow-brand focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
                    >
                      知道了
                    </button>
                  </div>
                </div>
              ) : (
                <>
                  <h2 className="mt-2 font-display text-lg font-semibold text-ink">姓名登录</h2>
                  <p className="mt-1.5 text-xs leading-relaxed text-ink-3">
                    已登记的姓名可直接登录；未登记的姓名会自动提交管理员审核。
                    同一姓名会找回你的收藏、反馈与个性化画像。
                  </p>
                  <form
                    className="mt-5"
                    onSubmit={(e) => {
                      e.preventDefault();
                      void submit();
                    }}
                  >
                    <input
                      ref={inputRef}
                      value={nickname}
                      onChange={(e) => setNickname(e.target.value)}
                      maxLength={MAX_NICKNAME_LEN}
                      placeholder="输入姓名"
                      aria-label="姓名"
                      className="w-full rounded-card border border-line bg-surface/80 px-3 py-2 text-sm text-ink outline-none transition-colors duration-[180ms] placeholder:text-ink-3 focus:border-brand/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60"
                    />
                    {error && (
                      <p role="alert" className="mt-2 text-xs text-danger">
                        {error}
                      </p>
                    )}
                    <div className="mt-5 flex justify-end gap-2">
                      <button
                        type="button"
                        onClick={onClose}
                        className="rounded-lg bg-surface-2 px-3.5 py-1.5 text-sm text-ink-2 transition-colors duration-[180ms] hover:bg-line hover:text-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
                      >
                        取消
                      </button>
                      <button
                        type="submit"
                        disabled={submitting}
                        className="rounded-lg bg-brand px-4 py-1.5 text-sm font-medium text-canvas transition-all duration-[180ms] hover:bg-brand-ink hover:glow-brand disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
                      >
                        {submitting ? "处理中…" : "登录 / 提交申请"}
                      </button>
                    </div>
                  </form>
                </>
              )}
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
