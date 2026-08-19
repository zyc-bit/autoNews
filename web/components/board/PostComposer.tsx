"use client";

// 发帖编辑器保持纯文本合同不变，但补齐真正写一段内容需要的体验：
// 用户级本地草稿、写作脚手架、光标处快捷插入、原样预览与快捷发布。

import { useEffect, useRef, useState, type KeyboardEvent, type RefObject } from "react";

const TITLE_MAX_LENGTH = 120;
const BODY_MAX_LENGTH = 2000;
const DRAFT_KEY_PREFIX = "autonews.board-draft.v1";

const FOCUS_RING =
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand";

type DraftNote = "idle" | "restored" | "saved" | "conflict" | "unavailable";
type PublishedPost = { id: number; label: string };
type DraftContent = { title: string; body: string };
type StoredDraft = DraftContent & { writerId: string | null; updatedAt: number | null };

type WritingStarter = {
  label: string;
  description: string;
  body: string;
};

const WRITING_STARTERS: WritingStarter[] = [
  {
    label: "分享发现",
    description: "交代发现、价值和线索",
    body: "我最近注意到：\n\n这件事值得关注，因为：\n\n参考线索：",
  },
  {
    label: "提出问题",
    description: "说明背景与具体困惑",
    body: "我想请教：\n\n目前的背景 / 判断：\n\n最想讨论的问题：",
  },
  {
    label: "征集建议",
    description: "写明进展和需要的反馈",
    body: "我正在验证：\n\n目前的进展：\n\n希望获得的建议：",
  },
];

function parseDraft(raw: string | null): StoredDraft | null {
  if (!raw) return null;
  try {
    const parsed: unknown = JSON.parse(raw);
    if (typeof parsed !== "object" || parsed === null) return null;
    const record = parsed as Record<string, unknown>;
    const title = typeof record.title === "string" ? record.title.slice(0, TITLE_MAX_LENGTH) : "";
    const body = typeof record.body === "string" ? record.body.slice(0, BODY_MAX_LENGTH) : "";
    const writerId = typeof record.writerId === "string" ? record.writerId : null;
    const updatedAt = typeof record.updatedAt === "number" ? record.updatedAt : null;
    return title || body ? { title, body, writerId, updatedAt } : null;
  } catch {
    return null;
  }
}

function readDraft(storageKey: string): StoredDraft | null {
  try {
    return parseDraft(window.localStorage.getItem(storageKey));
  } catch {
    return null;
  }
}

function saveDraft(
  storageKey: string,
  title: string,
  body: string,
  writerId: string,
): boolean {
  try {
    if (!title && !body) {
      window.localStorage.removeItem(storageKey);
    } else {
      window.localStorage.setItem(
        storageKey,
        JSON.stringify({ title, body, writerId, updatedAt: Date.now() }),
      );
    }
    return true;
  } catch {
    return false;
  }
}

function clearDraftIfOwned(
  storageKey: string,
  writerId: string,
  publishedDraft: DraftContent,
): void {
  try {
    const stored = readDraft(storageKey);
    // 旧版草稿没有 writerId；当前页既然成功发布了它，可以安全清掉。
    if (
      stored === null ||
      stored.writerId === null ||
      stored.writerId === writerId ||
      (stored.title === publishedDraft.title && stored.body === publishedDraft.body)
    ) {
      window.localStorage.removeItem(storageKey);
    }
  } catch {
    // 发布已经成功；本地存储不可用不应把成功结果改判成失败。
  }
}

function makeWriterId(): string {
  try {
    return globalThis.crypto.randomUUID();
  } catch {
    return `${Date.now()}-${Math.random().toString(36).slice(2)}`;
  }
}

function DraftIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.7}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className="size-3.5"
    >
      <path d="M5 4h11l3 3v13H5z" />
      <path d="M8 4v6h8V5M8 20v-6h8v6" />
    </svg>
  );
}

export default function PostComposer({
  userId,
  nickname,
  posting,
  error,
  titleInputRef,
  onDraftChange,
  onSubmit,
}: {
  userId: number;
  nickname: string;
  posting: boolean;
  error: string | null;
  titleInputRef: RefObject<HTMLInputElement | null>;
  onDraftChange: () => void;
  onSubmit: (title: string, body: string) => Promise<PublishedPost | null>;
}) {
  const storageKey = `${DRAFT_KEY_PREFIX}:${userId}`;
  const bodyInputRef = useRef<HTMLTextAreaElement>(null);
  const bodyHasBeenFocusedRef = useRef(false);
  const writerIdRef = useRef("");
  if (!writerIdRef.current) writerIdRef.current = makeWriterId();
  const currentDraftRef = useRef<DraftContent>({ title: "", body: "" });
  const conflictRef = useRef(false);
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [mode, setMode] = useState<"write" | "preview">("write");
  const [draftNote, setDraftNote] = useState<DraftNote>("idle");
  const [externalDraft, setExternalDraft] = useState<DraftContent | null>(null);
  const [publishedPost, setPublishedPost] = useState<PublishedPost | null>(null);

  currentDraftRef.current = { title, body };

  useEffect(() => {
    const draft = readDraft(storageKey);
    if (!draft) return;
    currentDraftRef.current = { title: draft.title, body: draft.body };
    setTitle(draft.title);
    setBody(draft.body);
    setDraftNote("restored");
  }, [storageKey]);

  useEffect(() => {
    const handleStorage = (event: StorageEvent) => {
      if (event.storageArea !== window.localStorage || event.key !== storageKey) return;
      const incoming = parseDraft(event.newValue);
      if (incoming?.writerId === writerIdRef.current) return;
      const next = incoming
        ? { title: incoming.title, body: incoming.body }
        : { title: "", body: "" };
      const current = currentDraftRef.current;
      if (next.title === current.title && next.body === current.body) {
        conflictRef.current = false;
        setExternalDraft(null);
        setDraftNote(next.title || next.body ? "saved" : "idle");
        return;
      }
      // 不让两个标签页互相静默覆盖。当前页仍可继续编辑，但在用户明确
      // 选择保留哪一版之前，暂缓写回 localStorage。
      conflictRef.current = true;
      setExternalDraft(next);
      setDraftNote("conflict");
      setPublishedPost(null);
    };
    window.addEventListener("storage", handleStorage);
    return () => window.removeEventListener("storage", handleStorage);
  }, [storageKey]);

  useEffect(() => {
    if (mode !== "write") return;
    const input = bodyInputRef.current;
    if (!input) return;
    input.style.height = "auto";
    input.style.height = `${Math.min(Math.max(input.scrollHeight, 176), 420)}px`;
  }, [body, mode]);

  const persist = (nextTitle: string, nextBody: string) => {
    if (conflictRef.current) {
      setDraftNote("conflict");
      return;
    }
    const saved = saveDraft(storageKey, nextTitle, nextBody, writerIdRef.current);
    setDraftNote(saved ? (nextTitle || nextBody ? "saved" : "idle") : "unavailable");
  };

  const updateTitle = (value: string) => {
    currentDraftRef.current = { title: value, body };
    setTitle(value);
    setPublishedPost(null);
    persist(value, body);
    onDraftChange();
  };

  const updateBody = (value: string) => {
    currentDraftRef.current = { title, body: value };
    setBody(value);
    setPublishedPost(null);
    persist(title, value);
    onDraftChange();
  };

  const insertAtCursor = (value: string) => {
    const input = bodyInputRef.current;
    const start = input && bodyHasBeenFocusedRef.current ? input.selectionStart : body.length;
    const room = BODY_MAX_LENGTH - body.length;
    if (room <= 0) return;
    const insertion = value.slice(0, room);
    // 快捷结构只在光标处插入，绝不覆盖当前选中的文字；即使用户刚选中
    // 一段内容后误点工具栏，原稿也不会因此丢失。
    const next = `${body.slice(0, start)}${insertion}${body.slice(start)}`;
    updateBody(next);
    setMode("write");
    window.requestAnimationFrame(() => {
      const cursor = start + insertion.length;
      bodyInputRef.current?.focus();
      bodyInputRef.current?.setSelectionRange(cursor, cursor);
    });
  };

  const useStarter = (starter: WritingStarter) => {
    const separator = body && !body.endsWith("\n") ? "\n\n" : "";
    insertAtCursor(`${separator}${starter.body}`);
  };

  const submit = async () => {
    if (posting || (!title.trim() && !body.trim())) return;
    const publishedDraft = { title, body };
    const published = await onSubmit(title, body);
    if (!published) return;
    setTitle("");
    setBody("");
    currentDraftRef.current = { title: "", body: "" };
    setMode("write");
    clearDraftIfOwned(storageKey, writerIdRef.current, publishedDraft);
    const remaining = readDraft(storageKey);
    if (remaining && remaining.writerId !== writerIdRef.current) {
      conflictRef.current = true;
      setExternalDraft({ title: remaining.title, body: remaining.body });
      setDraftNote("conflict");
    } else {
      conflictRef.current = false;
      setExternalDraft(null);
      setDraftNote("idle");
    }
    setPublishedPost(published);
  };

  const resolveDraftConflict = (choice: "current" | "external") => {
    const chosen =
      choice === "external" && externalDraft !== null
        ? externalDraft
        : currentDraftRef.current;
    conflictRef.current = false;
    setExternalDraft(null);
    currentDraftRef.current = chosen;
    setTitle(chosen.title);
    setBody(chosen.body);
    setPublishedPost(null);
    bodyHasBeenFocusedRef.current = false;
    const saved = saveDraft(
      storageKey,
      chosen.title,
      chosen.body,
      writerIdRef.current,
    );
    setDraftNote(
      saved ? (chosen.title || chosen.body ? "saved" : "idle") : "unavailable",
    );
    onDraftChange();
  };

  const handleFormShortcut = (event: KeyboardEvent<HTMLFormElement>) => {
    if (event.nativeEvent.isComposing) return;
    if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
      event.preventDefault();
      void submit();
    }
  };

  const handleTitleKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (
      event.nativeEvent.isComposing ||
      event.key !== "Enter" ||
      event.metaKey ||
      event.ctrlKey
    ) {
      return;
    }
    // 标题里的普通 Enter 进入正文；只有明确的 ⌘/Ctrl + Enter 才会发布，
    // 避免用户刚写完标题就意外提交一篇空正文帖子。
    event.preventDefault();
    bodyHasBeenFocusedRef.current = true;
    bodyInputRef.current?.focus();
  };

  const hasContent = Boolean(title.trim() || body.trim());
  const bodyRemaining = BODY_MAX_LENGTH - body.length;
  const counterClass =
    bodyRemaining <= 80 ? "text-danger" : bodyRemaining <= 240 ? "text-gold" : "text-ink-3";

  return (
    <form
      className="mt-4 overflow-hidden rounded-pop border border-line-2/80 bg-surface shadow-card"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
      onKeyDown={handleFormShortcut}
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-surface-2/45 px-3 py-2.5 sm:px-4">
        <div className="flex items-center gap-1" role="group" aria-label="编辑模式">
          <button
            type="button"
            onClick={() => setMode("write")}
            aria-pressed={mode === "write"}
            className={`rounded-lg px-3 py-1.5 text-xs transition-colors duration-[180ms] ${
              mode === "write"
                ? "bg-surface font-semibold text-brand-ink shadow-card"
                : "text-ink-3 hover:text-ink"
            } ${FOCUS_RING}`}
          >
            编辑
          </button>
          <button
            type="button"
            onClick={() => {
              bodyHasBeenFocusedRef.current = false;
              setMode("preview");
            }}
            aria-pressed={mode === "preview"}
            className={`rounded-lg px-3 py-1.5 text-xs transition-colors duration-[180ms] ${
              mode === "preview"
                ? "bg-surface font-semibold text-brand-ink shadow-card"
                : "text-ink-3 hover:text-ink"
            } ${FOCUS_RING}`}
          >
            发布前预览
          </button>
        </div>

        <span
          role="status"
          aria-live="polite"
          className={`inline-flex items-center gap-1.5 text-[11px] ${
            draftNote === "unavailable"
              ? "text-danger"
              : draftNote === "conflict"
                ? "text-gold"
                : "text-ink-3"
          }`}
        >
          <DraftIcon />
          {draftNote === "restored"
            ? "已恢复上次草稿"
            : draftNote === "saved"
              ? "草稿已保存在本机"
              : draftNote === "conflict"
                ? "另一标签页更新了草稿"
                : draftNote === "unavailable"
                  ? "本机草稿暂不可用"
                  : "内容仅在发布后公开"}
        </span>
      </div>

      {mode === "write" ? (
        <div className="px-3 py-4 sm:px-5 sm:py-5">
          <div className="flex items-center justify-between gap-3">
            <label htmlFor={`board-title-${userId}`} className="text-xs font-semibold text-ink-2">
              标题 <span className="font-normal text-ink-3">（可选）</span>
            </label>
            <span className="font-data text-[10px] tabular-nums text-ink-3">
              {title.length}/{TITLE_MAX_LENGTH}
            </span>
          </div>
          <input
            id={`board-title-${userId}`}
            ref={titleInputRef}
            value={title}
            onChange={(event) => updateTitle(event.target.value)}
            onKeyDown={handleTitleKeyDown}
            maxLength={TITLE_MAX_LENGTH}
            disabled={posting}
            placeholder="用一句话说清你想讨论什么"
            className="mt-2 w-full border-0 border-b border-line bg-transparent px-0 pb-3 text-lg font-semibold tracking-[-0.01em] text-ink outline-none transition-colors duration-[180ms] placeholder:text-sm placeholder:font-normal placeholder:text-ink-3 focus:border-brand disabled:cursor-wait disabled:opacity-60"
          />

          <div className="mt-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <label htmlFor={`board-body-${userId}`} className="text-xs font-semibold text-ink-2">
                正文
              </label>
              <span className="text-[11px] text-ink-3">不知道怎么开头？选择一个写作框架</span>
            </div>
            <div className="mt-2 flex flex-wrap gap-2">
              {WRITING_STARTERS.map((starter) => (
                <button
                  key={starter.label}
                  type="button"
                  onClick={() => useStarter(starter)}
                  disabled={posting || body.length >= BODY_MAX_LENGTH}
                  title={starter.description}
                  className={`rounded-chip border border-line bg-surface-2/55 px-3 py-1.5 text-[11px] text-ink-2 transition-all duration-[180ms] hover:border-brand/45 hover:bg-brand-soft/45 hover:text-brand-ink disabled:cursor-not-allowed disabled:opacity-45 ${FOCUS_RING}`}
                >
                  {starter.label}
                </button>
              ))}
            </div>
          </div>

          <div className="mt-3 overflow-hidden rounded-card border border-line bg-surface-2/25 transition-colors focus-within:border-brand/50 focus-within:ring-2 focus-within:ring-brand/20">
            <div className="flex flex-wrap items-center gap-1 border-b border-line/80 bg-surface-2/45 px-2 py-1.5" role="toolbar" aria-label="正文快捷插入">
              {[
                ["要点", "\n- "],
                ["引用", "\n> "],
                ["参考链接", "\n参考链接：https://"],
                ["补充结论", "\n\n我的结论是："],
              ].map(([label, value]) => (
                <button
                  key={label}
                  type="button"
                  onMouseDown={(event) => event.preventDefault()}
                  onClick={() => insertAtCursor(value)}
                  disabled={posting || body.length >= BODY_MAX_LENGTH}
                  className={`rounded-md px-2.5 py-1.5 text-[11px] text-ink-3 transition-colors duration-[180ms] hover:bg-surface hover:text-brand-ink disabled:cursor-not-allowed disabled:opacity-45 ${FOCUS_RING}`}
                >
                  + {label}
                </button>
              ))}
            </div>
            <textarea
              id={`board-body-${userId}`}
              ref={bodyInputRef}
              value={body}
              onChange={(event) => updateBody(event.target.value)}
              onFocus={() => {
                bodyHasBeenFocusedRef.current = true;
              }}
              rows={7}
              maxLength={BODY_MAX_LENGTH}
              disabled={posting}
              placeholder={`以「${nickname}」的身份，写下背景、判断和希望讨论的问题…`}
              aria-describedby={`board-body-hint-${userId}${error ? ` board-post-error-${userId}` : ""}`}
              className="block min-h-44 w-full resize-none overflow-y-auto bg-transparent px-3 py-3.5 text-[14px] leading-[1.8] text-ink outline-none placeholder:text-ink-3 disabled:cursor-wait disabled:opacity-60 sm:px-4"
            />
          </div>
        </div>
      ) : (
        <div className="min-h-72 px-4 py-5 sm:px-6 sm:py-6" aria-label="帖子发布预览">
          <p className="font-data text-[10px] uppercase tracking-[0.22em] text-brand/75">
            Preview · 发布后的样子
          </p>
          {hasContent ? (
            <article className="mt-4 rounded-card border border-line bg-surface-2/35 p-4 sm:p-5">
              <p className="text-xs font-medium text-ink-2">{nickname}</p>
              {title.trim() && (
                <h3 className="mt-2 text-[17px] font-semibold leading-snug tracking-[-0.01em] text-ink">
                  {title.trim()}
                </h3>
              )}
              {body.trim() && body.trim() !== title.trim() && (
                <p className={`${title.trim() ? "mt-2" : "mt-1"} whitespace-pre-wrap break-words text-[14px] leading-[1.8] text-ink`}>
                  {body.trim()}
                </p>
              )}
            </article>
          ) : (
            <div className="mt-4 flex min-h-44 items-center justify-center rounded-card border border-dashed border-line-2 bg-surface-2/30 px-4 text-center text-sm text-ink-3">
              写下标题或正文后，就能在这里确认发布效果。
            </div>
          )}
        </div>
      )}

      {externalDraft !== null && (
        <div
          role="alert"
          className="mx-3 mb-3 flex flex-wrap items-center justify-between gap-3 rounded-card border border-gold/30 bg-gold/8 px-3 py-2.5 text-xs text-ink-2 sm:mx-5"
        >
          <span>
            {externalDraft.title || externalDraft.body
              ? "另一标签页保存了不同版本。请选择要继续使用的草稿，系统不会自动覆盖。"
              : "另一标签页已清空或发布了这份草稿。请选择是否保留本页内容。"}
          </span>
          <span className="ml-auto inline-flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => resolveDraftConflict("external")}
              disabled={posting}
              className={`rounded-chip border border-gold/35 px-3 py-1.5 font-medium text-gold transition-colors hover:bg-gold/10 disabled:cursor-wait disabled:opacity-50 ${FOCUS_RING}`}
            >
              采用另一页版本
            </button>
            <button
              type="button"
              onClick={() => resolveDraftConflict("current")}
              disabled={posting}
              className={`rounded-chip bg-ink px-3 py-1.5 font-medium text-canvas transition-opacity hover:opacity-85 disabled:cursor-wait disabled:opacity-50 ${FOCUS_RING}`}
            >
              保留本页版本
            </button>
          </span>
        </div>
      )}

      {error && (
        <p id={`board-post-error-${userId}`} role="alert" className="mx-3 mb-2 rounded-card border border-danger/25 bg-danger/8 px-3 py-2 text-xs text-danger sm:mx-5">
          {error}
        </p>
      )}

      {publishedPost && !error && (
        <div role="status" className="mx-3 mb-2 flex flex-wrap items-center justify-between gap-2 rounded-card border border-success/25 bg-success/8 px-3 py-2 text-xs text-success sm:mx-5">
          <span>“{publishedPost.label}”已发布，并会出现在首页社区新帖中。</span>
          <a
            href={`/board/?thread=${encodeURIComponent(String(publishedPost.id))}#post-${publishedPost.id}`}
            className={`font-semibold underline decoration-success/40 underline-offset-4 hover:decoration-success ${FOCUS_RING}`}
          >
            查看帖子
          </a>
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line bg-surface-2/35 px-3 py-3 sm:px-5">
        <div id={`board-body-hint-${userId}`} className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-ink-3">
          <span>保持友善，分享可验证的线索</span>
          <span aria-hidden="true" className="hidden text-line-2 sm:inline">·</span>
          <span>
            <kbd className="font-data">⌘/Ctrl + Enter</kbd> 发布
          </span>
        </div>
        <div className="ml-auto flex items-center gap-3">
          <span className={`font-data text-[10px] tabular-nums ${counterClass}`}>
            {body.length}/{BODY_MAX_LENGTH}
          </span>
          <button
            type="submit"
            disabled={posting || !hasContent}
            className={`inline-flex min-h-9 items-center rounded-lg bg-brand px-5 text-xs font-semibold text-canvas transition-all duration-[180ms] hover:bg-brand-ink hover:glow-brand disabled:cursor-not-allowed disabled:opacity-45 ${FOCUS_RING}`}
          >
            {posting ? "发布中…" : "发布帖子"}
          </button>
        </div>
      </div>
    </form>
  );
}
