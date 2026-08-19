"use client";

// 管理员全员消息：先校验并生成预览，再由管理员二次确认后真正投递。
// 确认快照与编辑态分开保存，保证预览之后即使字段发生变化，也不会把未经
// 确认的新内容发出去；任何编辑都会退出确认态，要求重新预览。

import { useState, type FormEvent } from "react";
import { broadcastAdminMessage } from "@/lib/admin/adminApi";
import { formatDateTime } from "@/lib/shared/format";
import { Panel, SectionTitle } from "./Primitives";
import SiteNoticeEditor from "./SiteNoticeEditor";

const TITLE_MAX_LENGTH = 100;
const CONTENT_MAX_LENGTH = 5_000;
const FOCUS_RING =
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand";

type MessageDraft = {
  title: string;
  content: string;
};

function validateDraft(title: string, content: string): string | null {
  if (!title.trim()) return "请输入消息标题。";
  if (!content.trim()) return "请输入消息正文。";
  if (title.length > TITLE_MAX_LENGTH) {
    return `消息标题不能超过 ${TITLE_MAX_LENGTH} 个字符。`;
  }
  if (content.length > CONTENT_MAX_LENGTH) {
    return `消息正文不能超过 ${CONTENT_MAX_LENGTH.toLocaleString("zh-CN")} 个字符。`;
  }
  return null;
}

export default function MessagesTab({ recipientCount }: { recipientCount: number }) {
  const [title, setTitle] = useState("");
  const [content, setContent] = useState("");
  const [confirmation, setConfirmation] = useState<MessageDraft | null>(null);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  function editDraft(next: Partial<MessageDraft>) {
    if (next.title !== undefined) setTitle(next.title);
    if (next.content !== undefined) setContent(next.content);
    // 已预览后发生的任何编辑都必须重新确认，避免发送未经复核的内容。
    setConfirmation(null);
    setError(null);
    setNotice(null);
  }

  function preview(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (sending) return;

    const validationError = validateDraft(title, content);
    setError(validationError);
    setNotice(null);
    if (validationError) {
      setConfirmation(null);
      return;
    }

    setConfirmation({ title: title.trim(), content: content.trim() });
  }

  async function send() {
    if (!confirmation || sending) return;

    setSending(true);
    setError(null);
    setNotice(null);
    try {
      const result = await broadcastAdminMessage(confirmation);
      setNotice(
        `广播 #${result.broadcastId} 已于 ${formatDateTime(result.createdAt)} 发送给 ${result.recipientCount.toLocaleString("zh-CN")} 位用户。`,
      );
      setTitle("");
      setContent("");
      setConfirmation(null);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "消息发送失败，请稍后重试。");
    } finally {
      setSending(false);
    }
  }

  const canPreview = Boolean(title.trim() && content.trim()) && !sending;

  return (
    <div className="space-y-4">
      <SiteNoticeEditor />

      <Panel className="card-holo">
        <SectionTitle
          kicker="Broadcast"
          title="发送全员消息"
          aside={
            <span className="font-data text-[11px] text-ink-3">
              当前 {recipientCount.toLocaleString("zh-CN")} 位用户（含管理员）
            </span>
          }
        />
        <p className="mt-3 max-w-3xl text-[12px] leading-relaxed text-ink-3">
          消息会进入每位用户的站内信箱，适合发送公告、维护通知等全站信息。
          用户数以最终发送时服务端统计为准。
        </p>

        <form onSubmit={preview} className="mt-5 space-y-4" noValidate>
          <div>
            <div className="flex items-baseline justify-between gap-3">
              <label htmlFor="admin-message-title" className="text-[12px] font-medium text-ink-2">
                消息标题
              </label>
              <span className="font-data text-[10px] tabular-nums text-ink-3">
                {title.length} / {TITLE_MAX_LENGTH}
              </span>
            </div>
            <input
              id="admin-message-title"
              type="text"
              value={title}
              onChange={(event) => editDraft({ title: event.target.value })}
              disabled={sending}
              maxLength={TITLE_MAX_LENGTH}
              autoComplete="off"
              placeholder="例如：系统维护公告"
              className={`mt-1.5 w-full rounded-lg border border-line-2/70 bg-surface-2/60 px-3.5 py-2.5 text-[13px] text-ink placeholder:text-ink-3 focus:border-brand/60 focus:outline-none disabled:cursor-not-allowed disabled:opacity-55 ${FOCUS_RING}`}
            />
          </div>

          <div>
            <div className="flex items-baseline justify-between gap-3">
              <label htmlFor="admin-message-content" className="text-[12px] font-medium text-ink-2">
                消息正文
              </label>
              <span className="font-data text-[10px] tabular-nums text-ink-3">
                {content.length.toLocaleString("zh-CN")} /{" "}
                {CONTENT_MAX_LENGTH.toLocaleString("zh-CN")}
              </span>
            </div>
            <textarea
              id="admin-message-content"
              value={content}
              onChange={(event) => editDraft({ content: event.target.value })}
              disabled={sending}
              maxLength={CONTENT_MAX_LENGTH}
              rows={10}
              placeholder="输入要发送给全体用户的消息内容…"
              className={`mt-1.5 block w-full resize-y rounded-lg border border-line-2/70 bg-surface-2/60 px-3.5 py-3 text-[13px] leading-relaxed text-ink placeholder:text-ink-3 focus:border-brand/60 focus:outline-none disabled:cursor-not-allowed disabled:opacity-55 ${FOCUS_RING}`}
            />
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line-2/50 pt-4">
            <p className="text-[11px] leading-relaxed text-ink-3">
              下一步只生成预览，不会立即发送。
            </p>
            <button
              type="submit"
              disabled={!canPreview}
              className={`rounded-chip bg-brand px-5 py-2 text-[12px] font-semibold text-canvas transition-all duration-150 hover:glow-brand disabled:cursor-not-allowed disabled:opacity-45 ${FOCUS_RING}`}
            >
              预览并确认
            </button>
          </div>
        </form>

        <div aria-live="polite" className="mt-3 min-h-4 text-[11px] leading-relaxed">
          {error ? (
            <p role="alert" className="text-danger">
              {error}
            </p>
          ) : notice ? (
            <p className="text-success">{notice}</p>
          ) : null}
        </div>
      </Panel>

      {confirmation ? (
        <Panel className="border-gold/40">
          <SectionTitle
            kicker="Final Check"
            title="确认发送内容"
            aside={<span className="font-data text-[11px] text-gold">尚未发送</span>}
          />
          <div className="mt-4 overflow-hidden rounded-lg border border-line-2/70 bg-surface-2/50">
            <div className="border-b border-line-2/60 px-4 py-3">
              <p className="text-[10px] uppercase tracking-[0.16em] text-ink-3">标题</p>
              <p className="mt-1 text-[14px] font-semibold text-ink">{confirmation.title}</p>
            </div>
            <div className="px-4 py-3">
              <p className="text-[10px] uppercase tracking-[0.16em] text-ink-3">正文</p>
              <p className="mt-1.5 whitespace-pre-wrap break-words text-[13px] leading-relaxed text-ink-2">
                {confirmation.content}
              </p>
            </div>
          </div>
          <p className="mt-3 text-[11px] leading-relaxed text-danger">
            确认后将立即投递给全体用户，已投递的消息无法从此处撤回。
          </p>
          <div className="mt-4 flex flex-wrap justify-end gap-2">
            <button
              type="button"
              onClick={() => {
                setConfirmation(null);
                setError(null);
              }}
              disabled={sending}
              className={`rounded-chip border border-line-2/70 px-4 py-2 text-[12px] text-ink-2 transition-colors hover:border-brand/60 disabled:cursor-not-allowed disabled:opacity-45 ${FOCUS_RING}`}
            >
              返回修改
            </button>
            <button
              type="button"
              onClick={() => void send()}
              disabled={sending}
              className="rounded-chip bg-danger px-5 py-2 text-[12px] font-semibold text-white transition-opacity hover:opacity-90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-danger disabled:cursor-not-allowed disabled:opacity-45"
            >
              {sending ? "发送中…" : "确认发送给全体用户"}
            </button>
          </div>
        </Panel>
      ) : null}
    </div>
  );
}
