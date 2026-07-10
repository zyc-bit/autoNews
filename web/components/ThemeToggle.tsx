"use client";

import { useTheme } from "@/lib/useTheme";
import type { ThemePreference } from "@/lib/theme";

const OPTIONS: { value: ThemePreference; label: string; title: string }[] = [
  { value: "light", label: "浅色", title: "浅色模式" },
  { value: "dark", label: "深色", title: "深色模式" },
  { value: "system", label: "系统", title: "跟随系统" },
];

/** 明/暗/跟随系统三态切换。挂载前不高亮任何一项，避免本地偏好读取前的视觉跳变。 */
export default function ThemeToggle() {
  const { preference, setPreference, mounted } = useTheme();

  return (
    <div
      role="group"
      aria-label="主题切换"
      className="inline-flex gap-0.5 rounded-lg bg-surface-2 p-0.5"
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
            className={`rounded-md px-2.5 py-1 text-xs transition-colors duration-150 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand ${
              active
                ? "bg-surface text-ink shadow-sm"
                : "text-ink-2 hover:text-ink"
            }`}
          >
            {opt.label}
          </button>
        );
      })}
    </div>
  );
}
