"use client";

// 顶栏/侧栏的用户入口：未登录显示「登录」按钮（唤起昵称登录框）；
// 已登录显示昵称 + 小菜单（我的画像 / 管理后台 / 切换账号）。
// 身份状态来自 useUser()（/api/me 判定），本组件不持有状态。
// compact 用于顶栏（菜单向下展开），否则用于侧栏底部（菜单向上展开）。

import { useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import { useUser } from "@/lib/auth/user";
import UserAvatar from "@/components/auth/UserAvatar";

export default function UserMenu({ compact = false }: { compact?: boolean }) {
  const { user, authLoading, requestLogin } = useUser();
  const [menuOpen, setMenuOpen] = useState(false);

  // 首次 /api/me 判定完成前不渲染入口，避免「登录」↔ 昵称来回闪烁。
  if (authLoading) return null;

  if (!user) {
    return (
      <button
        type="button"
        onClick={requestLogin}
        className="inline-flex h-8 items-center rounded-chip bg-brand px-3.5 text-xs font-medium text-canvas transition-all duration-[180ms] hover:bg-brand-ink hover:glow-brand focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
      >
        登录
      </button>
    );
  }

  const itemCls =
    "block w-full rounded-lg px-3 py-1.5 text-left text-sm text-ink-2 transition-colors duration-[180ms] hover:bg-surface-2 hover:text-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand";
  // 菜单展开方向与入场位移一致：顶栏向下、侧栏向上。
  const offset = compact ? -6 : 6;

  return (
    <div className="relative">
      <button
        type="button"
        onClick={() => setMenuOpen((v) => !v)}
        aria-expanded={menuOpen}
        aria-haspopup="menu"
        title={`已登录：${user.nickname}`}
        className={`flex h-8 max-w-full items-center gap-1.5 rounded-chip border border-line bg-surface pl-1 pr-2.5 text-xs text-ink transition-all duration-[180ms] hover:border-brand/50 hover:text-brand-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand ${
          compact ? "max-w-[7rem]" : ""
        }`}
      >
        <UserAvatar
          userId={user.id}
          nickname={user.nickname}
          version={user.avatarVersion}
          className="size-6"
          badgeClassName="bg-linear-to-br from-brand/30 to-accent/25 text-[10px] font-semibold text-brand-ink ring-1 ring-brand/30"
        />
        <span className="truncate">{user.nickname}</span>
      </button>
      <AnimatePresence>
        {menuOpen && [
          // 透明遮罩：点击菜单外任意处关闭
          <div key="overlay" className="fixed inset-0 z-40" onClick={() => setMenuOpen(false)} aria-hidden="true" />,
          <motion.div
            key="panel"
            initial={{ opacity: 0, y: offset, scale: 0.97 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: offset, scale: 0.97 }}
            transition={{ duration: 0.2, ease: [0.16, 1, 0.3, 1] }}
            role="menu"
            className={`panel-glass absolute z-50 w-40 rounded-pop p-1.5 shadow-pop ${
              compact ? "right-0 top-full mt-2" : "bottom-full left-0 mb-2"
            }`}
          >
            <p className="truncate px-3 pb-1.5 pt-1 text-[11px] text-ink-3">
              已登录 <span className="font-medium text-ink-2">{user.nickname}</span>
            </p>
            <a href="/profile" role="menuitem" className={itemCls} onClick={() => setMenuOpen(false)}>
              我的画像
            </a>
            {user.isAdmin ? (
              <a href="/admin" role="menuitem" className={itemCls} onClick={() => setMenuOpen(false)}>
                管理后台
              </a>
            ) : null}
            <button
              type="button"
              role="menuitem"
              className={itemCls}
              onClick={() => {
                setMenuOpen(false);
                requestLogin();
              }}
            >
              切换账号
            </button>
          </motion.div>,
        ]}
      </AnimatePresence>
    </div>
  );
}
