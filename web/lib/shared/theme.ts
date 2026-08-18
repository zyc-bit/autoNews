export type ThemePreference = "light" | "dark" | "system";
export type ResolvedTheme = "light" | "dark";

/** 与 app/layout.tsx 内联的防闪烁脚本共用同一个 key，两处需保持一致。
    v3 → v4：默认主题从深色改回浅色，而 v3 期间 useTheme 无条件写入偏好，
    所有访问过的人本地都存着 dark，新默认值对他们不起作用；升 key 让这些
    非主动选择的旧值一次性作废。useTheme 现在只在用户主动切换时写入，
    以后再调默认值不必再升 key。 */
export const THEME_STORAGE_KEY = "autonews.theme.v4";

/** 无本地偏好时的主题。lib/useTheme.ts 与 app/layout.tsx 的内联脚本都以它为准。 */
export const DEFAULT_THEME_PREFERENCE: ThemePreference = "light";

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
