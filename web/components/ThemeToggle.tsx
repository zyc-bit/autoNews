"use client";

import { useId } from "react";
import { motion } from "framer-motion";
import { useTheme } from "@/lib/useTheme";
import type { ThemePreference } from "@/lib/theme";

const OPTIONS: { value: ThemePreference; label: string; title: string }[] = [
  { value: "light", label: "浅色", title: "浅色模式" },
  { value: "dark", label: "深色", title: "深色模式" },
  { value: "system", label: "系统", title: "跟随系统" },
];

/**
 * 明/暗/跟随系统三态切换。挂载前不高亮任何一项，避免本地偏好读取前的视觉跳变。
 * 激活项的滑块用 framer-motion 的共享 layoutId 做弹性滑动；useId 保证页面内
 * 多个实例互不串扰。
 */
export default function ThemeToggle() {
  const { preference, setPreference, mounted } = useTheme();
  const pillId = useId();

  return (
    <div
      role="group"
      aria-label="主题切换"
      className="panel-glass inline-flex gap-0.5 rounded-full p-[3px]"
    >
      {OPTIONS.map((opt) => {
        const active = mounted && preference === opt.value;
        return (
          <button
            key={opt.value}
            type="button"
            title={opt.title}
            aria-pressed={active}
            onClick={() => setPreference(opt.value)}
            className={`relative rounded-full px-3 py-1.5 text-xs font-medium transition-colors duration-150 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand ${
              active ? "text-brand-ink" : "text-ink-2 hover:text-ink"
            }`}
          >
            {active && (
              <motion.span
                layoutId={pillId}
                aria-hidden="true"
                className="absolute inset-0 rounded-full border border-brand/40 bg-brand-soft"
                transition={{ type: "spring", stiffness: 500, damping: 40 }}
              />
            )}
            <span className="relative z-10">{opt.label}</span>
          </button>
        );
      })}
    </div>
  );
}
