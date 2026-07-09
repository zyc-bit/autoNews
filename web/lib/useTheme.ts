"use client";

import { useEffect, useState } from "react";
import { applyResolvedTheme, resolveTheme, THEME_STORAGE_KEY, type ThemePreference } from "./theme";

function loadPreference(): ThemePreference {
  try {
    const raw = window.localStorage.getItem(THEME_STORAGE_KEY);
    return raw === "light" || raw === "dark" || raw === "system" ? raw : "system";
  } catch {
    return "system";
  }
}

/**
 * 主题偏好（浅色/深色/跟随系统）。初始状态固定为 "system"，与静态导出时的构建期
 * 渲染结果保持一致，避免 hydration mismatch；挂载后再读取 localStorage 真实偏好。
 * mounted 前 preference 不代表真实偏好，消费方应据此不高亮任何选项。
 */
export function useTheme() {
  const [preference, setPreference] = useState<ThemePreference>("system");
  const [mounted, setMounted] = useState(false);

  useEffect(() => {
    setPreference(loadPreference());
    setMounted(true);
  }, []);

  useEffect(() => {
    if (!mounted) return;
    applyResolvedTheme(resolveTheme(preference));
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, preference);
    } catch {
      // 隐私模式等场景下写入失败可忽略
    }
  }, [preference, mounted]);

  useEffect(() => {
    if (!mounted || preference !== "system") return;
    const mql = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => applyResolvedTheme(resolveTheme("system"));
    mql.addEventListener("change", onChange);
    return () => mql.removeEventListener("change", onChange);
  }, [mounted, preference]);

  return { preference, setPreference, mounted };
}
