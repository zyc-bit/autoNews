"use client";

// 站点入口浮窗的管理编辑器。公开接口负责读取当前版本，写入则始终走管理员接口；
// 保存成功后以服务端返回值覆盖草稿，确保版本号、更新时间与最终入库内容一致。

import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { getSiteNotice, isApiError, type ApiSiteNotice } from "@/lib/api";
import { updateAdminSiteNotice } from "@/lib/admin/adminApi";
import { formatDateTime } from "@/lib/shared/format";
import { Panel, SectionTitle } from "./Primitives";

const CONTENT_MAX_LENGTH = 5_000;
const CONFLICT_MESSAGE = "当前通知已被其他管理员更新，请先载入最新版本再编辑。";
const FOCUS_RING =
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand";

function errorMessage(cause: unknown, fallback: string): string {
  return cause instanceof Error && cause.message ? cause.message : fallback;
}

export default function SiteNoticeEditor() {
  const [siteNotice, setSiteNotice] = useState<ApiSiteNotice | null>(null);
  const [content, setContent] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [conflicted, setConflicted] = useState(false);
  const loadEpoch = useRef(0);

  const load = useCallback(async () => {
    const epoch = ++loadEpoch.current;
    setLoading(true);
    setLoadError(null);
    setSaveError(null);
    setSuccess(null);
    try {
      const current = await getSiteNotice();
      if (loadEpoch.current !== epoch) return;
      setSiteNotice(current);
      setContent(current.content);
      setConflicted(false);
    } catch (cause) {
      if (loadEpoch.current !== epoch) return;
      setLoadError(errorMessage(cause, "加载站点通知失败，请稍后重试。"));
    } finally {
      if (loadEpoch.current === epoch) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    return () => {
      loadEpoch.current += 1;
    };
  }, [load]);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!siteNotice || saving) return;

    const normalized = content.trim();
    if (!normalized) {
      setSaveError("通知内容不能为空。");
      setSuccess(null);
      return;
    }
    if (Array.from(normalized).length > CONTENT_MAX_LENGTH) {
      setSaveError(
        `通知内容不能超过 ${CONTENT_MAX_LENGTH.toLocaleString("zh-CN")} 个字符。`,
      );
      setSuccess(null);
      return;
    }

    setSaving(true);
    setSaveError(null);
    setSuccess(null);
    try {
      const updated = await updateAdminSiteNotice(normalized, siteNotice.revision);
      setSiteNotice(updated);
      setContent(updated.content);
      setConflicted(false);
      setSuccess(
        `第 ${updated.revision.toLocaleString("zh-CN")} 版已保存，用户下次进入站点时需要重新确认。`,
      );
    } catch (cause) {
      if (isApiError(cause, 401) || isApiError(cause, 404)) {
        // 让管理页重新执行统一的 disabled / locked 门控，避免公开 GET 仍可用时
        // 编辑器看似正常、实际却永远保存失败。
        window.location.reload();
        return;
      }
      if (isApiError(cause, 409)) {
        setConflicted(true);
        setSaveError(CONFLICT_MESSAGE);
      } else {
        setSaveError(errorMessage(cause, "保存站点通知失败，请稍后重试。"));
      }
    } finally {
      setSaving(false);
    }
  }

  const normalized = content.trim();
  const normalizedCharacterCount = Array.from(normalized).length;
  const canSave =
    siteNotice !== null &&
    !loading &&
    !saving &&
    !conflicted &&
    normalizedCharacterCount >= 1 &&
    normalizedCharacterCount <= CONTENT_MAX_LENGTH &&
    normalized !== siteNotice.content;

  return (
    <Panel className="card-holo">
      <SectionTitle
        kicker="Entry Notice"
        title="站点浮窗通知"
        aside={
          siteNotice ? (
            <span className="font-data text-[11px] text-ink-3">
              第 {siteNotice.revision.toLocaleString("zh-CN")} 版 · {formatDateTime(siteNotice.updatedAt)}
            </span>
          ) : (
            <span className="font-data text-[11px] text-ink-3">
              {loading ? "正在载入…" : "版本未知"}
            </span>
          )
        }
      />
      <p id="site-notice-help" className="mt-3 max-w-3xl text-[12px] leading-relaxed text-ink-3">
        这段内容会在读者进入站点时居中显示。保存新版本后，已经确认过旧版本的用户也需要再次点击“已读”。
      </p>

      <form onSubmit={save} className="mt-5 space-y-4" noValidate>
        <div>
          <div className="flex items-baseline justify-between gap-3">
            <label htmlFor="admin-site-notice-content" className="text-[12px] font-medium text-ink-2">
              浮窗内容
            </label>
            <span className="font-data text-[10px] tabular-nums text-ink-3">
              {normalizedCharacterCount.toLocaleString("zh-CN")} /{" "}
              {CONTENT_MAX_LENGTH.toLocaleString("zh-CN")}
            </span>
          </div>
          <textarea
            id="admin-site-notice-content"
            value={content}
            onChange={(event) => {
              setContent(event.target.value);
              setSaveError(conflicted ? CONFLICT_MESSAGE : null);
              setSuccess(null);
            }}
            disabled={loading || saving || siteNotice === null}
            minLength={1}
            rows={7}
            required
            aria-describedby="site-notice-help site-notice-feedback"
            placeholder={loading ? "正在载入当前通知…" : "输入读者进入站点时看到的通知…"}
            className={`mt-1.5 block w-full resize-y rounded-lg border border-line-2/70 bg-surface-2/60 px-3.5 py-3 text-[13px] leading-relaxed text-ink placeholder:text-ink-3 focus:border-brand/60 focus:outline-none disabled:cursor-not-allowed disabled:opacity-55 ${FOCUS_RING}`}
          />
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line-2/50 pt-4">
          <div id="site-notice-feedback" aria-live="polite" className="min-h-4 text-[11px] leading-relaxed">
            {loading ? (
              <p role="status" className="text-ink-3">
                正在载入当前通知…
              </p>
            ) : loadError ? (
              <p role="alert" className="text-danger">
                {loadError}{" "}
                <button
                  type="button"
                  onClick={() => void load()}
                  className={`underline underline-offset-2 hover:text-ink ${FOCUS_RING}`}
                >
                  重试
                </button>
              </p>
            ) : saveError ? (
              <p role="alert" className="text-danger">
                {saveError}{" "}
                {conflicted ? (
                  <button
                    type="button"
                    onClick={() => void load()}
                    className={`underline underline-offset-2 hover:text-ink ${FOCUS_RING}`}
                  >
                    载入最新版本
                  </button>
                ) : null}
              </p>
            ) : success ? (
              <p className="text-success">{success}</p>
            ) : (
              <p className="text-ink-3">只有内容实际变化时才会生成新版本。</p>
            )}
          </div>
          <button
            type="submit"
            disabled={!canSave}
            className={`rounded-chip bg-brand px-5 py-2 text-[12px] font-semibold text-canvas transition-all duration-150 hover:glow-brand disabled:cursor-not-allowed disabled:opacity-45 ${FOCUS_RING}`}
          >
            {saving ? "保存中…" : "保存新版本"}
          </button>
        </div>
      </form>
    </Panel>
  );
}
