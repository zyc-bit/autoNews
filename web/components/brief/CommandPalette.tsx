"use client";

// ⌘K 命令面板：单栏长河把侧栏和筛选条全删了，导航能力必须有地方兜住。
// 这里统一收纳「切视图 / 换领域 / 换排序 / 跳信号 / 加信息源 / 换主题」，
// 日常阅读动线上因此一个多余控件都不需要常驻。

import { useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import type { ItemSummary } from "@/lib/brief/types";
import type { SignalSort } from "@/lib/brief/queries";
import type { CategoryCount } from "@/lib/brief/category";
import { TOPICS } from "@/lib/brief/topics";
import { getTitleDisplay } from "@/lib/brief/title";
import { useTheme } from "@/lib/shared/useTheme";

export type RiverView = "all" | "starred";

type Command = {
  id: string;
  group: string;
  label: string;
  hint?: string;
  active?: boolean;
  run: () => void;
};

const GROUP_ORDER = ["视图", "领域", "栏目", "排序", "信号", "操作"];

export default function CommandPalette({
  open,
  onClose,
  items,
  view,
  onViewChange,
  topicId,
  onTopicChange,
  categories,
  category,
  onCategoryChange,
  sortMode,
  onSortChange,
  onOpenSignal,
  onAddSource,
}: {
  open: boolean;
  onClose: () => void;
  items: ItemSummary[];
  view: RiverView;
  onViewChange: (view: RiverView) => void;
  topicId: string | null;
  onTopicChange: (topicId: string | null) => void;
  categories: CategoryCount[];
  category: string | null;
  onCategoryChange: (category: string | null) => void;
  sortMode: SignalSort;
  onSortChange: (sort: SignalSort) => void;
  onOpenSignal: (id: string) => void;
  onAddSource: () => void;
}) {
  const [query, setQuery] = useState("");
  const [cursor, setCursor] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const router = useRouter();
  const { preference, setPreference } = useTheme();

  // 每次打开都从空查询开始：面板是「随手一敲」的入口，不该记住上次输入。
  useEffect(() => {
    if (!open) return;
    setQuery("");
    setCursor(0);
    const id = window.setTimeout(() => inputRef.current?.focus(), 10);
    return () => window.clearTimeout(id);
  }, [open]);

  const commands = useMemo<Command[]>(() => {
    const base: Command[] = [
      {
        id: "view:all",
        group: "视图",
        label: "全部信号",
        hint: "回到完整长河",
        active: view === "all" && topicId === null,
        run: () => {
          onViewChange("all");
          onTopicChange(null);
        },
      },
      {
        id: "view:starred",
        group: "视图",
        label: "我的收藏",
        hint: "只看收藏过的条目",
        active: view === "starred",
        run: () => onViewChange("starred"),
      },
      ...TOPICS.map<Command>((topic) => ({
        id: `topic:${topic.id}`,
        group: "领域",
        label: topic.label,
        hint: topicId === topic.id ? "再次选择可取消筛选" : "只看这个领域",
        active: topicId === topic.id,
        run: () => {
          onViewChange("all");
          onTopicChange(topicId === topic.id ? null : topic.id);
        },
      })),
      {
        id: "category:all",
        group: "栏目",
        label: "全部栏目",
        hint: "不按体裁筛选",
        active: category === null,
        run: () => onCategoryChange(null),
      },
      ...categories.map<Command>((entry) => ({
        id: `category:${entry.name}`,
        group: "栏目",
        label: entry.name,
        hint: `${entry.count} 条`,
        active: category === entry.name,
        run: () => onCategoryChange(category === entry.name ? null : entry.name),
      })),
      {
        id: "sort:personal",
        group: "排序",
        label: "我的专属内容",
        hint: "按个人画像重排（需登录）",
        active: sortMode === "personal",
        run: () => onSortChange("personal"),
      },
      {
        id: "sort:global",
        group: "排序",
        label: "全站热度",
        hint: "所有人看到同一顺序",
        active: sortMode === "global",
        run: () => onSortChange("global"),
      },
      {
        id: "action:source",
        group: "操作",
        label: "个性化定制信息源",
        hint: "提交一个想订阅的来源",
        run: onAddSource,
      },
      {
        id: "action:profile",
        group: "操作",
        label: "我的画像",
        hint: "反馈统计与主题权重",
        run: () => router.push("/profile"),
      },
      {
        id: "action:theme",
        group: "操作",
        label: preference === "light" ? "切换到深色" : "切换到浅色",
        hint: "当前：" + (preference === "light" ? "浅色" : preference === "dark" ? "深色" : "跟随系统"),
        run: () => setPreference(preference === "light" ? "dark" : "light"),
      },
    ];

    const keyword = query.trim().toLocaleLowerCase();
    if (!keyword) return base;

    const matchedCommands = base.filter((command) =>
      `${command.label} ${command.hint ?? ""}`.toLocaleLowerCase().includes(keyword),
    );
    const matchedSignals = items
      .filter((item) => getTitleDisplay(item).searchText.toLocaleLowerCase().includes(keyword))
      .slice(0, 8)
      .map<Command>((item) => ({
        id: `signal:${item.id}`,
        group: "信号",
        label: getTitleDisplay(item).primary,
        hint: [item.source, item.category].filter(Boolean).join(" · "),
        run: () => onOpenSignal(item.id),
      }));
    return [...matchedSignals, ...matchedCommands];
  }, [
    query,
    items,
    view,
    topicId,
    categories,
    category,
    sortMode,
    preference,
    onViewChange,
    onTopicChange,
    onCategoryChange,
    onSortChange,
    onOpenSignal,
    onAddSource,
    router,
    setPreference,
  ]);

  const ordered = useMemo(() => {
    const groups = new Map<string, Command[]>();
    for (const command of commands) {
      const list = groups.get(command.group);
      if (list) list.push(command);
      else groups.set(command.group, [command]);
    }
    return GROUP_ORDER.filter((group) => groups.has(group)).map((group) => ({
      group,
      list: groups.get(group)!,
    }));
  }, [commands]);

  const flat = useMemo(() => ordered.flatMap((entry) => entry.list), [ordered]);

  useEffect(() => {
    setCursor((prev) => (prev < flat.length ? prev : 0));
  }, [flat.length]);

  // 高亮项跟随键盘滚动，长列表下不会走丢。
  useEffect(() => {
    if (!open) return;
    listRef.current
      ?.querySelector<HTMLElement>(`[data-command-index="${cursor}"]`)
      ?.scrollIntoView({ block: "nearest" });
  }, [cursor, open]);

  if (!open) return null;

  const runAt = (index: number) => {
    const command = flat[index];
    if (!command) return;
    command.run();
    onClose();
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="命令面板"
      className="fixed inset-0 z-50 flex items-start justify-center px-4 pt-[12vh]"
      onKeyDown={(event) => {
        if (event.key === "Escape") {
          event.preventDefault();
          onClose();
        } else if (event.key === "ArrowDown") {
          event.preventDefault();
          setCursor((prev) => (flat.length === 0 ? 0 : (prev + 1) % flat.length));
        } else if (event.key === "ArrowUp") {
          event.preventDefault();
          setCursor((prev) => (flat.length === 0 ? 0 : (prev - 1 + flat.length) % flat.length));
        } else if (event.key === "Enter") {
          event.preventDefault();
          runAt(cursor);
        }
      }}
    >
      <button
        type="button"
        aria-label="关闭命令面板"
        onClick={onClose}
        className="absolute inset-0 cursor-default bg-canvas/70 backdrop-blur-sm"
      />
      <div className="panel-glass relative w-full max-w-[560px] overflow-hidden rounded-pop shadow-pop">
        <div className="flex items-center gap-2.5 border-b border-line px-4">
          <span aria-hidden="true" className="font-data text-[11px] text-brand">
            ⌘K
          </span>
          <input
            ref={inputRef}
            value={query}
            onChange={(event) => {
              setQuery(event.target.value);
              setCursor(0);
            }}
            placeholder="搜索已加载的信号，或输入命令…"
            aria-label="搜索信号或命令"
            className="h-12 flex-1 bg-transparent text-[14px] text-ink outline-none placeholder:text-ink-3"
          />
          <kbd className="rounded border border-line bg-surface-2 px-1.5 py-px font-data text-[10px] text-ink-3">
            ESC
          </kbd>
        </div>

        <div ref={listRef} className="max-h-[52vh] overflow-y-auto py-2">
          {flat.length === 0 ? (
            <p className="px-4 py-6 text-center text-[13px] text-ink-3">
              没有匹配项。搜索只覆盖已加载的条目，可先在长河底部加载更多。
            </p>
          ) : (
            ordered.map((entry) => (
              <div key={entry.group} className="mb-1">
                <div className="px-4 py-1.5 font-data text-[9px] uppercase tracking-[0.2em] text-ink-3">
                  {entry.group}
                </div>
                {entry.list.map((command) => {
                  const index = flat.indexOf(command);
                  const highlighted = index === cursor;
                  return (
                    <button
                      key={command.id}
                      type="button"
                      data-command-index={index}
                      onMouseEnter={() => setCursor(index)}
                      onClick={() => runAt(index)}
                      className={`flex w-full items-center gap-2.5 px-4 py-2 text-left transition-colors duration-100 ${
                        highlighted ? "bg-brand-soft text-brand-ink" : "text-ink-2 hover:bg-surface-2/60"
                      }`}
                    >
                      <span className="min-w-0 flex-1 truncate text-[13.5px]">{command.label}</span>
                      {command.active && (
                        <span className="shrink-0 font-data text-[10px] text-brand">当前</span>
                      )}
                      {command.hint && (
                        <span className="hidden shrink-0 text-[11.5px] text-ink-3 sm:inline">
                          {command.hint}
                        </span>
                      )}
                    </button>
                  );
                })}
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
