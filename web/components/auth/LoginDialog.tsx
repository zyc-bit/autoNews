"use client";

// 用户登录弹窗：已有账号校验密码；历史免密账号和刚创建的白名单账号会进入
// 二次确认步骤，由本人确认后原子设密并取得新会话。名单外姓名仍进入审核队列。

import { useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { isApiError } from "@/lib/api";
import type { ApiLoginResponse } from "@/lib/api";

const MAX_NICKNAME_LEN = 32;
const MIN_PASSWORD_LEN = 8;
const MAX_PASSWORD_LEN = 128;

export default function LoginDialog({
  open,
  onClose,
  onLogin,
  mandatory = false,
}: {
  open: boolean;
  onClose: () => void;
  onLogin: (
    nickname: string,
    password: string,
    passwordConfirmation?: string,
  ) => Promise<ApiLoginResponse>;
  /** When true, the dialog cannot be dismissed until authentication succeeds. */
  mandatory?: boolean;
}) {
  const [nickname, setNickname] = useState("");
  const [password, setPassword] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [setupName, setSetupName] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [submittedName, setSubmittedName] = useState<string | null>(null);
  const nicknameRef = useRef<HTMLInputElement>(null);
  const confirmationRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!open) return;
    setNickname("");
    setPassword("");
    setConfirmation("");
    setSetupName(null);
    setError(null);
    setSubmitting(false);
    setSubmittedName(null);
    const timer = window.setTimeout(() => nicknameRef.current?.focus(), 60);
    return () => window.clearTimeout(timer);
  }, [open]);

  useEffect(() => {
    if (!open || setupName === null) return;
    const timer = window.setTimeout(() => confirmationRef.current?.focus(), 60);
    return () => window.clearTimeout(timer);
  }, [open, setupName]);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !mandatory) onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [mandatory, open, onClose]);

  const passwordLengthError = (value: string): string | null => {
    if (value.length < MIN_PASSWORD_LEN || value.length > MAX_PASSWORD_LEN) {
      return `密码需要 ${MIN_PASSWORD_LEN}–${MAX_PASSWORD_LEN} 个字符`;
    }
    return null;
  };

  const submit = async () => {
    const name = nickname.trim();
    if (name.length < 1 || name.length > MAX_NICKNAME_LEN) {
      setError(`姓名需要 1–${MAX_NICKNAME_LEN} 个字符`);
      return;
    }
    const lengthError = passwordLengthError(password);
    if (lengthError) {
      setError(lengthError);
      return;
    }
    if (setupName !== null) {
      if (confirmation !== password) {
        setError("两次输入的密码不一致");
        return;
      }
    }

    setSubmitting(true);
    setError(null);
    try {
      const result = await onLogin(
        name,
        password,
        setupName === null ? undefined : confirmation,
      );
      if ("registrationRequest" in result) {
        setSubmittedName(result.registrationRequest.nickname);
        setPassword("");
        setConfirmation("");
        setSetupName(null);
        return;
      }
      if ("passwordSetupRequired" in result) {
        setNickname(result.passwordSetupRequired.nickname);
        setSetupName(result.passwordSetupRequired.nickname);
        setConfirmation("");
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

  const restart = () => {
    setSetupName(null);
    setNickname("");
    setPassword("");
    setConfirmation("");
    setError(null);
    window.setTimeout(() => nicknameRef.current?.focus(), 0);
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
          onClick={() => {
            if (!mandatory) onClose();
          }}
          role="presentation"
        >
          <motion.div
            role="dialog"
            aria-modal="true"
            aria-label={setupName === null ? "账号登录" : "设置登录密码"}
            initial={{ opacity: 0, scale: 0.94, y: 16 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            exit={{ opacity: 0, scale: 0.96, y: 10 }}
            transition={{ duration: 0.35, ease: [0.16, 1, 0.3, 1] }}
            className="card-holo relative w-full max-w-sm overflow-hidden rounded-pop p-6 shadow-pop"
            onClick={(event) => event.stopPropagation()}
          >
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
                    “{submittedName}”已进入待审核队列。出于安全考虑，本次输入的密码没有保存；
                    审核通过后，请再次使用该姓名登录并设置密码。
                  </p>
                  <div className="mt-5 flex justify-end">
                    <button
                      type="button"
                      onClick={mandatory ? restart : onClose}
                      autoFocus
                      className="rounded-lg bg-brand px-4 py-1.5 text-sm font-medium text-canvas transition-all duration-[180ms] hover:bg-brand-ink hover:glow-brand focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
                    >
                      {mandatory ? "返回登录" : "知道了"}
                    </button>
                  </div>
                </div>
              ) : (
                <>
                  <h2 className="mt-2 font-display text-lg font-semibold text-ink">
                    {setupName === null ? "账号登录" : "首次登录 · 设置密码"}
                  </h2>
                  <p className="mt-1.5 text-xs leading-relaxed text-ink-3">
                    {setupName === null
                      ? mandatory
                        ? "请先登录后查看网站内容。输入姓名和密码；尚未设置密码的原有账号，会在下一步请你确认并启用密码。"
                        : "输入姓名和密码。尚未设置密码的原有账号，会在下一步请你确认并启用密码。"
                      : `请再次输入密码。确认后，“${setupName}”将启用密码登录，原有免密会话会失效。`}
                  </p>
                  <form
                    className="mt-5"
                    onSubmit={(event) => {
                      event.preventDefault();
                      void submit();
                    }}
                  >
                    {setupName === null ? (
                      <div className="space-y-3">
                        <input
                          ref={nicknameRef}
                          value={nickname}
                          onChange={(event) => setNickname(event.target.value)}
                          maxLength={MAX_NICKNAME_LEN}
                          placeholder="输入姓名"
                          aria-label="姓名"
                          autoComplete="username"
                          className="w-full rounded-card border border-line bg-surface/80 px-3 py-2 text-sm text-ink outline-none transition-colors duration-[180ms] placeholder:text-ink-3 focus:border-brand/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60"
                        />
                        <input
                          type="password"
                          value={password}
                          onChange={(event) => setPassword(event.target.value)}
                          minLength={MIN_PASSWORD_LEN}
                          maxLength={MAX_PASSWORD_LEN}
                          placeholder="输入密码（至少 8 个字符）"
                          aria-label="密码"
                          autoComplete="current-password"
                          className="w-full rounded-card border border-line bg-surface/80 px-3 py-2 text-sm text-ink outline-none transition-colors duration-[180ms] placeholder:text-ink-3 focus:border-brand/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60"
                        />
                      </div>
                    ) : (
                      <input
                        ref={confirmationRef}
                        type="password"
                        value={confirmation}
                        onChange={(event) => setConfirmation(event.target.value)}
                        minLength={MIN_PASSWORD_LEN}
                        maxLength={MAX_PASSWORD_LEN}
                        placeholder="再次输入密码"
                        aria-label="确认密码"
                        autoComplete="new-password"
                        className="w-full rounded-card border border-line bg-surface/80 px-3 py-2 text-sm text-ink outline-none transition-colors duration-[180ms] placeholder:text-ink-3 focus:border-brand/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand/60"
                      />
                    )}
                    {error && (
                      <p role="alert" className="mt-2 text-xs text-danger">
                        {error}
                      </p>
                    )}
                    <div className="mt-5 flex justify-end gap-2">
                      {!mandatory ? (
                        <button
                          type="button"
                          onClick={setupName === null ? onClose : restart}
                          className="rounded-lg bg-surface-2 px-3.5 py-1.5 text-sm text-ink-2 transition-colors duration-[180ms] hover:bg-line hover:text-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
                        >
                          {setupName === null ? "取消" : "返回"}
                        </button>
                      ) : setupName !== null ? (
                        <button
                          type="button"
                          onClick={restart}
                          className="rounded-lg bg-surface-2 px-3.5 py-1.5 text-sm text-ink-2 transition-colors duration-[180ms] hover:bg-line hover:text-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
                        >
                          返回
                        </button>
                      ) : null}
                      <button
                        type="submit"
                        disabled={submitting}
                        className="rounded-lg bg-brand px-4 py-1.5 text-sm font-medium text-canvas transition-all duration-[180ms] hover:bg-brand-ink hover:glow-brand disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
                      >
                        {submitting
                          ? "处理中…"
                          : setupName === null
                            ? "继续"
                            : "确认并登录"}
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
