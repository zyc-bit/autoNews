"use client";

import { useCallback, useEffect, useState } from "react";
import {
  applyResolvedTheme,
  DEFAULT_THEME_PREFERENCE,
  resolveTheme,
  THEME_STORAGE_KEY,
  type ThemePreference,
} from "./theme";

function loadPreference(): ThemePreference {
  try {
    const raw = window.localStorage.getItem(THEME_STORAGE_KEY);
    return raw === "light" || raw === "dark" || raw === "system" ? raw : DEFAULT_THEME_PREFERENCE;
  } catch {
    return DEFAULT_THEME_PREFERENCE;
  }
}

/**
 * 主题偏好（浅色/深色/跟随系统）。初始状态固定为 DEFAULT_THEME_PREFERENCE，与静态导出
 * 时的构建期渲染结果保持一致，避免 hydration mismatch；挂载后再读取 localStorage 真实偏好。
 * mounted 前 preference 不代表真实偏好，消费方应据此不高亮任何选项。
 *
 * localStorage 只在用户主动切换时写入：若像早期版本那样在 effect 里无条件持久化，
 * 默认值就会被首访时写入的那一份「非主动选择」永久锁死，之后改默认值对老访客无效。
 */
export function useTheme() {
  const [preference, setPreference] = useState<ThemePreference>(DEFAULT_THEME_PREFERENCE);
  const [mounted, setMounted] = useState(false);

  useEffect(() => {
    setPreference(loadPreference());
    setMounted(true);
  }, []);

  useEffect(() => {
    if (!mounted) return;
    applyResolvedTheme(resolveTheme(preference));
  }, [preference, mounted]);

  useEffect(() => {
    if (!mounted || preference !== "system") return;
    const mql = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => applyResolvedTheme(resolveTheme("system"));
    mql.addEventListener("change", onChange);
    return () => mql.removeEventListener("change", onChange);
  }, [mounted, preference]);

  const choosePreference = useCallback((next: ThemePreference) => {
    setPreference(next);
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, next);
    } catch {
      // 隐私模式等场景下写入失败可忽略
    }
  }, []);

  return { preference, setPreference: choosePreference, mounted };
}
