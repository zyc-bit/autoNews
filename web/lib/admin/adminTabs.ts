// 管理面板中栏的专题分区。
//
// 单独一个模块是为了让「告警」能指向某个 tab，而不必让 lib 反向依赖页面组件
// （告警派生在 lib/adminAlerts.ts，tab 切换在 app/admin/page.tsx，两边都只
// 依赖这里的常量）。
//
// key 同时用作 URL hash，所以改名会让别人存下的链接失效。

export const ADMIN_TABS = [
  { key: "overview", label: "概览" },
  { key: "pipeline", label: "管线" },
  { key: "users", label: "用户" },
  { key: "sources", label: "信源" },
  { key: "board", label: "社区帖子" },
  { key: "messages", label: "消息" },
  { key: "config", label: "配置" },
] as const;

export type AdminTab = (typeof ADMIN_TABS)[number]["key"];

const KEYS = new Set<string>(ADMIN_TABS.map((tab) => tab.key));

/** 把 location.hash 解析成 tab，无法识别时回落到概览。 */
export function tabFromHash(hash: string): AdminTab {
  const key = hash.replace(/^#/, "");
  return KEYS.has(key) ? (key as AdminTab) : "overview";
}
