"use client";

import { useId } from "react";
import { motion } from "framer-motion";
import { useTheme } from "@/lib/shared/useTheme";
import type { ThemePreference } from "@/lib/shared/theme";

const OPTIONS: { value: ThemePreference; label: string; title: string }[] = [
  { value: "light", label: "浅色", title: "浅色模式" },
  { value: "dark", label: "深色", title: "深色模式" },
  { value: "system", label: "系统", title: "跟随系统" },
];

const NEXT_THEME: Record<ThemePreference, ThemePreference> = {
  light: "dark",
  dark: "system",
  system: "light",
};

function CompactThemeIcon({ preference }: { preference: ThemePreference }) {
  return (
    <motion.svg
      key={preference}
      aria-hidden="true"
      viewBox="0 0 24 24"
      fill="none"
      className="size-[18px]"
      initial={{ opacity: 0, rotate: -35, scale: 0.7 }}
      animate={{ opacity: 1, rotate: 0, scale: 1 }}
      transition={{ type: "spring", stiffness: 420, damping: 25 }}
    >
      {preference === "light" && (
        <>
          <circle cx="12" cy="12" r="3.25" fill="currentColor" fillOpacity="0.18" />
          <circle cx="12" cy="12" r="3.25" stroke="currentColor" strokeWidth="1.5" />
          <path
            d="M12 3v2M12 19v2M3 12h2M19 12h2M5.64 5.64l1.42 1.42M16.94 16.94l1.42 1.42M18.36 5.64l-1.42 1.42M7.06 16.94l-1.42 1.42"
            stroke="currentColor"
            strokeWidth="1.5"
            strokeLinecap="round"
          />
        </>
      )}
      {preference === "dark" && (
        <path
          d="M19.1 14.48A7.35 7.35 0 0 1 9.52 4.9 7.36 7.36 0 1 0 19.1 14.48Z"
          fill="currentColor"
          fillOpacity="0.18"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinejoin="round"
        />
      )}
      {preference === "system" && (
        <>
          <rect
            x="3.75"
            y="5"
            width="16.5"
            height="12"
            rx="2.25"
            fill="currentColor"
            fillOpacity="0.12"
            stroke="currentColor"
            strokeWidth="1.5"
          />
          <path
            d="M8 11h2l1.15-2.2 1.7 4.4L14 11h2M12 17v3M9.5 20h5"
            stroke="currentColor"
            strokeWidth="1.35"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </>
      )}
    </motion.svg>
  );
}

type ThemeToggleProps = {
  compact?: boolean;
};

/**
 * 明/暗/跟随系统三态切换。挂载前不高亮任何一项，避免本地偏好读取前的视觉跳变。
 * 激活项的滑块用 framer-motion 的共享 layoutId 做弹性滑动；useId 保证页面内
 * 多个实例互不串扰。
 */
export default function ThemeToggle({ compact = false }: ThemeToggleProps) {
  const { preference, setPreference, mounted } = useTheme();
  const pillId = useId();

  if (compact) {
    const currentOption = OPTIONS.find((option) => option.value === preference) ?? OPTIONS[0];
    const nextPreference = NEXT_THEME[preference];
    const nextOption = OPTIONS.find((option) => option.value === nextPreference) ?? OPTIONS[1];
    const accessibilityHint = mounted
      ? `当前为${currentOption.title}，点击切换至${nextOption.title}`
      : "主题切换，正在读取当前设置";

    return (
      <button
        type="button"
        title={accessibilityHint}
        aria-label={accessibilityHint}
        onClick={() => setPreference(nextPreference)}
        className="compact-theme-toggle panel-glass group relative inline-grid size-8 shrink-0 place-items-center overflow-hidden rounded-full text-brand-ink transition-all duration-200 hover:bg-brand-soft hover:glow-brand active:scale-90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
      >
        <span
          aria-hidden="true"
          className="absolute inset-[3px] rounded-full border border-dashed border-brand/25 transition-transform duration-500 group-hover:rotate-90"
        />
        <span className="relative z-10">
          <CompactThemeIcon preference={preference} />
        </span>
        <span className="sr-only" aria-live="polite">
          {mounted ? `当前主题：${currentOption.title}` : "正在读取主题设置"}
        </span>
      </button>
    );
  }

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
