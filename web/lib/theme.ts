export type ThemePreference = "light" | "dark" | "system";
export type ResolvedTheme = "light" | "dark";

/** 与 app/layout.tsx 内联的防闪烁脚本共用同一个 key，两处需保持一致。
    v2 → v3：早期访问者的 localStorage 里可能存着 light，把默认的深色主题盖掉了；
    升 key 让这些旧偏好一次性作废，所有人回到深色，之后各自切换照旧记住。 */
export const THEME_STORAGE_KEY = "autonews.theme.v3";

export function resolveTheme(pref: ThemePreference): ResolvedTheme {
  if (pref === "system") {
    return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }
  return pref;
}

export function applyResolvedTheme(resolved: ResolvedTheme) {
  const root = document.documentElement;
  root.classList.toggle("dark", resolved === "dark");
  root.style.colorScheme = resolved;
}
