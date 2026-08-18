"use client";

// 信息源订阅弹窗（mission-control 玻璃质感），含两个视图：
//   · 提交请求：引导式表单（类型 → 名称/链接 → 补充说明 → 关注时长），提交后后端 agent
//     即时分析，回复气泡原地展示（resolved 成功 / pending 处理中 / rejected 警示）。
//   · 我的订阅：具体 URL 源、持续检索（均可移除）和订阅请求记录。
// 订阅只影响本人的「我的专属内容」，不影响全局日报与其他用户。
// 由首页「＋ 添加信息源」唤起；需登录（未登录由调用方先走 requestLogin()，401 兜底再引导一次）。

import { useEffect, useRef, useState } from "react";
import { motion } from "framer-motion";
import {
  deleteMyInterest,
  deleteMySource,
  isApiError,
  listMyInterests,
  listMySourceRequests,
  listMySources,
  postSourceRequest,
  type ApiInterestSubscription,
  type ApiSourceRequest,
  type ApiUserSource,
} from "@/lib/api";
import { formatDateTime, relativeTime } from "@/lib/shared/format";
import { useUser } from "@/lib/auth/user";
import DataError from "@/components/ui/DataError";

const MAX_NOTE_LEN = 500;

type SourceKind = "wechat" | "site" | "conference" | "other";
type DialogView = "form" | "manage";

/** 各类型分段选项的引导文案：placeholder / 一行提示 / 是否显示链接输入框。 */
const KIND_OPTIONS: {
  value: SourceKind;
  label: string;
  placeholder: string;
  hint: string;
  showUrl: boolean;
}[] = [
  {
    value: "wechat",
    label: "公众号",
    placeholder: "如：新智元",
    hint: "填名称即可记录；如已有 RSS 桥接地址，可立即校验生效",
    showUrl: true,
  },
  {
    value: "site",
    label: "网站·博客",
    placeholder: "如：OpenAI Blog",
    hint: "填官网或 RSS 链接，可立即校验生效",
    showUrl: true,
  },
  {
    value: "conference",
    label: "会议·期刊",
    placeholder: "如：NeurIPS 2026",
    hint: "识别会议/期刊与年份，建立每日持续检索",
    showUrl: false,
  },
  {
    value: "other",
    label: "其他方向",
    placeholder: "如：AI Agent 产品动态",
    hint: "用自然语描述想看与不想看的内容，系统会建立保存检索",
    showUrl: false,
  },
];

/** 请求类型中文名（与订阅表单分段选项一致；topic 为后端保留枚举）。 */
const REQUEST_KIND_LABEL: Record<ApiSourceRequest["kind"], string> = {
  wechat: "公众号",
  site: "网站·博客",
  conference: "会议·期刊",
  topic: "主题",
  other: "其他",
};

/** 状态 chip 语义色：成功=success / 失败·拒绝=danger / 处理中·过期=gold / 其余中性。 */
type ChipTone = "success" | "danger" | "gold" | "neutral";

const CHIP_TONE: Record<ChipTone, string> = {
  success: "border-success/30 bg-success/10 text-success",
  danger: "border-danger/30 bg-danger/10 text-danger",
  gold: "border-gold/30 bg-gold/10 text-gold",
  neutral: "border-line bg-surface-2/70 text-ink-3",
};

function StatusChip({
  tone,
  label,
  pulse = false,
}: {
  tone: ChipTone;
  label: string;
  pulse?: boolean;
}) {
  return (
    <span
      className={`inline-flex shrink-0 items-center gap-1.5 rounded-chip border px-2 py-px text-[11px] font-medium ${CHIP_TONE[tone]}`}
    >
      <span
        aria-hidden="true"
        className={`size-1 rounded-full bg-current ${pulse ? "animate-blink" : ""}`}
      />
      {label}
    </span>
  );
}

/** 订阅源状态徽章：active=已生效 / failed=失败 / expired=已过期 / removed=已移除（列表中已过滤）。 */
const SOURCE_STATUS: Record<ApiUserSource["status"], { label: string; tone: ChipTone }> = {
  active: { label: "已生效", tone: "success" },
  failed: { label: "失败", tone: "danger" },
  expired: { label: "已过期", tone: "gold" },
  removed: { label: "已移除", tone: "neutral" },
};

/** 订阅请求状态徽章：pending=处理中 / resolved=已生效 / rejected=未接入。 */
const REQUEST_STATUS: Record<ApiSourceRequest["status"], { label: string; tone: ChipTone }> = {
  pending: { label: "处理中", tone: "gold" },
  resolved: { label: "已生效", tone: "success" },
  rejected: { label: "未接入", tone: "danger" },
};

/** agent 回复气泡底色按请求状态分档（chip 之外的容器描边/底）。 */
const REPLY_TONE: Record<ApiSourceRequest["status"], string> = {
  resolved: "border-success/30 bg-success/10",
  pending: "border-gold/30 bg-gold/10",
  rejected: "border-danger/30 bg-danger/10",
};

const FOCUS_RING =
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand";
/** 输入控件：深色玻璃底 + 聚焦时品牌辉光描边。 */
const INPUT_CLASS =
  "w-full rounded-card border border-line bg-surface/70 px-3 py-2 text-sm text-ink outline-none transition-all duration-150 placeholder:text-ink-3 focus-visible:border-brand/60 focus-visible:glow-brand";
/** 幽灵按钮（取消/继续添加）。 */
const GHOST_BUTTON =
  "rounded-chip border border-line/70 px-4 py-1.5 text-sm text-ink-2 transition-colors duration-150 hover:bg-surface-2 hover:text-ink";
/** 主按钮（提交/关闭）：品牌时刻，hover 叠加辉光。 */
const PRIMARY_BUTTON =
  "rounded-chip bg-brand px-5 py-1.5 text-sm font-semibold text-canvas transition-all duration-150 hover:glow-brand disabled:cursor-not-allowed disabled:opacity-50";
/** 小节标题 kicker（设计规范 §2.3）。 */
const SECTION_KICKER = "text-[11px] font-medium tracking-[0.08em] text-ink-3";

function IconClose({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.5}
      strokeLinecap="round"
      aria-hidden="true"
      className={className}
    >
      <path d="M18 6 6 18M6 6l12 12" />
    </svg>
  );
}

export default function SourceRequestDialog({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const { user, requestLogin } = useUser();
  const activeUserId = useRef(user?.id ?? null);
  activeUserId.current = user?.id ?? null;
  const [view, setView] = useState<DialogView>("form");
  const [kind, setKind] = useState<SourceKind>("wechat");
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [note, setNote] = useState("");
  const [duration, setDuration] = useState<ApiSourceRequest["duration"]>("long");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ApiSourceRequest | null>(null);
  const nameRef = useRef<HTMLInputElement>(null);
  // 「我的订阅」视图：个人订阅源 + 订阅请求记录（进入视图时才拉取，与表单互不阻塞）。
  const [sources, setSources] = useState<ApiUserSource[] | null>(null);
  const [interests, setInterests] = useState<ApiInterestSubscription[] | null>(null);
  const [requests, setRequests] = useState<ApiSourceRequest[] | null>(null);
  const [subsLoading, setSubsLoading] = useState(false);
  const [subsError, setSubsError] = useState<string | null>(null);
  const [subsRetry, setSubsRetry] = useState(0);
  // 移除两步确认：先点「移除」进入确认态，再点「确认移除」才真正删除。
  const [confirmingId, setConfirmingId] = useState<number | null>(null);
  const [removingId, setRemovingId] = useState<number | null>(null);
  const [confirmingInterestId, setConfirmingInterestId] = useState<number | null>(null);
  const [removingInterestId, setRemovingInterestId] = useState<number | null>(null);

  // 每次打开重置表单与视图，并聚焦名称输入框。
  useEffect(() => {
    if (!open) return;
    setView("form");
    setKind("wechat");
    setName("");
    setUrl("");
    setNote("");
    setDuration("long");
    setSubmitting(false);
    setError(null);
    setResult(null);
    setConfirmingId(null);
    setConfirmingInterestId(null);
    // 等弹窗渲染完再聚焦。
    const t = window.setTimeout(() => nameRef.current?.focus(), 0);
    return () => window.clearTimeout(t);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  // 「我的订阅」数据：每次切入该视图（或重试/删除后）重新拉取，保证与服务端对齐。
  useEffect(() => {
    if (!open || view !== "manage") return;
    let active = true;
    const requestUserId = user?.id;
    setSources(null);
    setInterests(null);
    setRequests(null);
    if (!requestUserId) {
      setSources(null);
      setInterests(null);
      setRequests(null);
      setSubsLoading(false);
      return () => {
        active = false;
      };
    }
    setSubsLoading(true);
    setSubsError(null);
    Promise.all([listMySources(), listMyInterests(), listMySourceRequests()])
      .then(([sourcesData, interestsData, requestsData]) => {
        if (!active || activeUserId.current !== requestUserId) return;
        setSources(sourcesData.sources);
        setInterests(interestsData.interests);
        setRequests(requestsData.requests);
      })
      .catch((cause) => {
        if (!active || activeUserId.current !== requestUserId) return;
        setSubsError(isApiError(cause) ? cause.message : "加载订阅信息失败");
      })
      .finally(() => {
        if (active && activeUserId.current === requestUserId) setSubsLoading(false);
      });
    return () => {
      active = false;
    };
  }, [open, view, subsRetry, user?.id]);

  // A nickname switch invalidates any result or in-flight action belonging to
  // the previous account before the new management request resolves.
  useEffect(() => {
    setResult(null);
    setError(null);
    setSubmitting(false);
    setRemovingId(null);
    setRemovingInterestId(null);
    setConfirmingId(null);
    setConfirmingInterestId(null);
    setSources(null);
    setInterests(null);
    setRequests(null);
  }, [user?.id]);

  if (!open) return null;

  const option = KIND_OPTIONS.find((o) => o.value === kind) ?? KIND_OPTIONS[0];

  const submit = async () => {
    const trimmedName = name.trim();
    if (!trimmedName) {
      setError("请填写名称");
      return;
    }
    setSubmitting(true);
    setError(null);
    const requestUserId = activeUserId.current;
    try {
      const data = await postSourceRequest({
        kind,
        name: trimmedName,
        url: option.showUrl && url.trim() ? url.trim() : undefined,
        note: note.trim() ? note.trim() : undefined,
        duration,
      });
      if (activeUserId.current === requestUserId) setResult(data.request);
    } catch (cause) {
      if (activeUserId.current !== requestUserId) return;
      if (isApiError(cause, 401)) {
        // 会话过期等场景兜底：引导重新登录，表单内容保留。
        setError("登录已失效，请重新登录后再提交");
        requestLogin();
      } else {
        setError(
          isApiError(cause)
            ? cause.status === 0
              ? "无法连接后端服务，请稍后重试"
              : cause.message
            : "提交失败，请稍后重试",
        );
      }
    } finally {
      if (activeUserId.current === requestUserId) setSubmitting(false);
    }
  };

  const removeSource = (id: number) => {
    const requestUserId = activeUserId.current;
    setRemovingId(id);
    deleteMySource(id)
      .catch(() => {
        // 404（已被移除）等失败统一靠重新拉取对齐服务端状态
      })
      .finally(() => {
        if (activeUserId.current !== requestUserId) return;
        setRemovingId(null);
        setConfirmingId(null);
        setSubsRetry((v) => v + 1);
      });
  };

  const removeInterest = (id: number) => {
    const requestUserId = activeUserId.current;
    setRemovingInterestId(id);
    deleteMyInterest(id)
      .catch(() => {
        // 服务端为最终状态，失败后重新拉取即可。
      })
      .finally(() => {
        if (activeUserId.current !== requestUserId) return;
        setRemovingInterestId(null);
        setConfirmingInterestId(null);
        setSubsRetry((v) => v + 1);
      });
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4 backdrop-blur-sm"
      onClick={onClose}
      role="presentation"
    >
      <motion.div
        role="dialog"
        aria-modal="true"
        aria-label="订阅信息源"
        initial={{ opacity: 0, scale: 0.96, y: 12 }}
        animate={{ opacity: 1, scale: 1, y: 0 }}
        transition={{ duration: 0.35, ease: [0.16, 1, 0.3, 1] }}
        className="panel-glass relative max-h-[90vh] w-full max-w-lg overflow-y-auto rounded-pop p-6 shadow-pop"
        onClick={(e) => e.stopPropagation()}
      >
        {/* 顶部品牌渐变细条（玻璃面板自带 1px 边，无需再叠 border） */}
        <span
          aria-hidden="true"
          className="absolute inset-x-0 top-0 h-[2px] bg-gradient-brand opacity-80"
        />

        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <p className="font-data text-[10px] uppercase tracking-[0.28em] text-brand/75">
              Source Uplink
            </p>
            <h2 className="mt-1 font-display text-lg font-semibold text-ink">
              订阅信息源
            </h2>
            <p className="mt-1 text-xs leading-relaxed text-ink-3">
              订阅后的内容只出现在你的「我的专属内容」，不影响全局日报。
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭"
            className={`shrink-0 rounded-full p-1.5 text-ink-3 transition-colors duration-150 hover:bg-surface-2 hover:text-ink ${FOCUS_RING}`}
          >
            <IconClose className="size-4" />
          </button>
        </div>

        {/* 视图切换：提交请求 / 我的订阅 */}
        <div
          role="group"
          aria-label="弹窗视图"
          className="mt-4 inline-flex gap-1 rounded-chip border border-line/70 bg-surface-2/50 p-[3px]"
        >
          {(
            [
              { value: "form", label: "提交请求" },
              { value: "manage", label: "我的订阅" },
            ] as const
          ).map((o) => (
            <button
              key={o.value}
              type="button"
              aria-pressed={view === o.value}
              onClick={() => setView(o.value)}
              className={`inline-flex h-8 items-center rounded-chip px-3.5 text-[13px] font-medium transition-all duration-150 ${FOCUS_RING} ${
                view === o.value
                  ? "bg-surface text-ink shadow-sm"
                  : "text-ink-2 hover:text-ink"
              }`}
            >
              {o.label}
            </button>
          ))}
        </div>

        {view === "manage" ? (
          <div className="mt-4">
            {subsLoading && sources === null ? (
              <div className="space-y-2" role="status" aria-label="加载中">
                {[0, 1, 2].map((i) => (
                  <div
                    key={i}
                    className="h-10 animate-shimmer rounded-card bg-surface-2/60"
                    style={{ animationDelay: `${i * 120}ms` }}
                  />
                ))}
              </div>
            ) : subsError ? (
              <DataError
                compact
                message={`加载订阅信息失败：${subsError}`}
                onRetry={() => setSubsRetry((v) => v + 1)}
              />
            ) : sources !== null && interests !== null && requests !== null ? (
              <>
                {/* 个人订阅源：状态 chip + 两步确认移除 */}
                <div className="flex items-baseline justify-between gap-2">
                  <h3 className={SECTION_KICKER}>个人订阅源</h3>
                  <span className="font-data text-[11px] text-ink-3">
                    只影响你的「我的专属内容」
                  </span>
                </div>
                {(() => {
                  const visible = sources.filter((s) => s.status !== "removed");
                  return visible.length === 0 ? (
                    <p className="mt-3 rounded-card border border-dashed border-line-2/60 px-4 py-5 text-center text-[13px] leading-relaxed text-ink-3">
                      还没有订阅信息源。切到「提交请求」，告诉我你想关注什么。
                    </p>
                  ) : (
                    <ul className="mt-3 space-y-2">
                      {visible.map((s) => {
                        const meta = SOURCE_STATUS[s.status];
                        return (
                          <li
                            key={s.id}
                            className="flex items-center gap-2.5 rounded-card border border-line/60 bg-surface/60 px-3 py-2.5"
                          >
                            <span className="min-w-0 flex-1">
                              <span className="block truncate text-sm text-ink">
                                {s.name}
                              </span>
                              {s.expiresAt && (
                                <span className="mt-0.5 block font-data text-[11px] text-ink-3">
                                  {formatDateTime(s.expiresAt)} 到期
                                </span>
                              )}
                            </span>
                            <StatusChip tone={meta.tone} label={meta.label} />
                            {confirmingId === s.id ? (
                              <span className="flex shrink-0 items-center gap-1.5">
                                <button
                                  type="button"
                                  disabled={removingId === s.id}
                                  onClick={() => removeSource(s.id)}
                                  className={`rounded-chip border border-danger/40 bg-danger/10 px-2.5 py-1 text-xs font-medium text-danger transition-all duration-150 hover:glow-danger disabled:cursor-not-allowed disabled:opacity-50 ${FOCUS_RING}`}
                                >
                                  {removingId === s.id ? "移除中…" : "确认移除"}
                                </button>
                                <button
                                  type="button"
                                  onClick={() => setConfirmingId(null)}
                                  className={`rounded-chip px-2 py-1 text-xs text-ink-3 transition-colors duration-150 hover:text-ink ${FOCUS_RING}`}
                                >
                                  取消
                                </button>
                              </span>
                            ) : (
                              <button
                                type="button"
                                onClick={() => setConfirmingId(s.id)}
                                className={`shrink-0 rounded-chip border border-line/70 px-2.5 py-1 text-xs text-ink-3 transition-colors duration-150 hover:border-danger/40 hover:text-danger ${FOCUS_RING}`}
                              >
                                移除
                              </button>
                            )}
                          </li>
                        );
                      })}
                    </ul>
                  );
                })()}

                {/* 自然语言保存检索：与具体 URL 源分开管理 */}
                <div className="mt-5 flex items-baseline justify-between gap-2 border-t border-line/70 pt-4">
                  <h3 className={SECTION_KICKER}>持续检索</h3>
                  <span className="font-data text-[11px] text-ink-3">
                    每日匹配新内容
                  </span>
                </div>
                {(() => {
                  const visible = interests.filter((interest) => interest.status !== "removed");
                  return visible.length === 0 ? (
                    <p className="mt-3 rounded-card border border-dashed border-line-2/60 px-4 py-4 text-center text-[13px] leading-relaxed text-ink-3">
                      还没有会议、期刊或自然语言检索订阅。
                    </p>
                  ) : (
                    <ul className="mt-3 space-y-2">
                      {visible.map((interest) => {
                        const meta = SOURCE_STATUS[interest.status];
                        const includes = interest.query.include_terms ?? [];
                        const excludes = interest.query.exclude_terms ?? [];
                        return (
                          <li
                            key={interest.id}
                            className="rounded-card border border-line/60 bg-surface/60 px-3 py-2.5"
                          >
                            <div className="flex items-center gap-2.5">
                              <span className="min-w-0 flex-1">
                                <span className="block truncate text-sm text-ink">
                                  {interest.name}
                                </span>
                                <span className="mt-0.5 block truncate text-[11px] text-ink-3">
                                  {interest.query.query ?? interest.rawText}
                                </span>
                              </span>
                              <StatusChip tone={meta.tone} label={meta.label} />
                              {confirmingInterestId === interest.id ? (
                                <span className="flex shrink-0 items-center gap-1.5">
                                  <button
                                    type="button"
                                    disabled={removingInterestId === interest.id}
                                    onClick={() => removeInterest(interest.id)}
                                    className={`rounded-chip border border-danger/40 bg-danger/10 px-2.5 py-1 text-xs font-medium text-danger disabled:opacity-50 ${FOCUS_RING}`}
                                  >
                                    {removingInterestId === interest.id ? "移除中…" : "确认移除"}
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => setConfirmingInterestId(null)}
                                    className={`rounded-chip px-2 py-1 text-xs text-ink-3 ${FOCUS_RING}`}
                                  >
                                    取消
                                  </button>
                                </span>
                              ) : (
                                <button
                                  type="button"
                                  onClick={() => setConfirmingInterestId(interest.id)}
                                  className={`shrink-0 rounded-chip border border-line/70 px-2.5 py-1 text-xs text-ink-3 hover:border-danger/40 hover:text-danger ${FOCUS_RING}`}
                                >
                                  移除
                                </button>
                              )}
                            </div>
                            {(includes.length > 0 || excludes.length > 0 || interest.expiresAt) && (
                              <div className="mt-2 flex flex-wrap gap-1.5 text-[10px]">
                                {includes.slice(0, 4).map((term) => (
                                  <span key={`in-${term}`} className="rounded-chip bg-brand/10 px-2 py-px text-brand">
                                    + {term}
                                  </span>
                                ))}
                                {excludes.slice(0, 4).map((term) => (
                                  <span key={`out-${term}`} className="rounded-chip bg-danger/10 px-2 py-px text-danger">
                                    − {term}
                                  </span>
                                ))}
                                {interest.expiresAt && (
                                  <span className="rounded-chip bg-surface-2 px-2 py-px text-ink-3">
                                    {formatDateTime(interest.expiresAt)} 到期
                                  </span>
                                )}
                              </div>
                            )}
                          </li>
                        );
                      })}
                    </ul>
                  );
                })()}

                {/* 订阅请求记录 */}
                <h3 className={`mt-5 border-t border-line/70 pt-4 ${SECTION_KICKER}`}>
                  订阅请求记录
                </h3>
                {requests.length === 0 ? (
                  <p className="mt-3 rounded-card border border-dashed border-line-2/60 px-4 py-5 text-center text-[13px] leading-relaxed text-ink-3">
                    还没有提交过订阅请求。
                  </p>
                ) : (
                  <ul className="mt-3 space-y-2">
                    {requests.slice(0, 20).map((r) => {
                      const meta = REQUEST_STATUS[r.status];
                      return (
                        <li
                          key={r.id}
                          className="rounded-card border border-line/60 bg-surface/60 px-3 py-2.5"
                        >
                          <div className="flex items-center gap-2">
                            <span className="shrink-0 rounded-chip bg-surface-2 px-2 py-px text-[11px] font-medium text-ink-2">
                              {REQUEST_KIND_LABEL[r.kind]}
                            </span>
                            <span className="min-w-0 flex-1 truncate text-sm text-ink">
                              {r.name}
                            </span>
                            <StatusChip
                              tone={meta.tone}
                              label={meta.label}
                              pulse={r.status === "pending"}
                            />
                            <span className="shrink-0 font-data text-[11px] text-ink-3">
                              {relativeTime(r.createdAt)}
                            </span>
                          </div>
                          {r.reply && (
                            <p className="mt-2 rounded-lg border-l-2 border-brand/40 bg-surface-2/70 px-2.5 py-1.5 text-xs leading-relaxed text-ink-2">
                              {r.reply}
                            </p>
                          )}
                        </li>
                      );
                    })}
                  </ul>
                )}
              </>
            ) : null}
          </div>
        ) : result ? (
          <div className="mt-4">
            {/* agent 回复气泡：状态 chip + 分档底色 */}
            <div
              className={`rounded-card border px-4 py-3.5 ${REPLY_TONE[result.status]}`}
            >
              <StatusChip
                tone={REQUEST_STATUS[result.status].tone}
                label={
                  result.status === "resolved"
                    ? "已生效"
                    : result.status === "pending"
                      ? "已收到，处理中"
                      : "暂时无法接入"
                }
                pulse={result.status === "pending"}
              />
              <p className="mt-2.5 text-sm leading-relaxed text-ink">
                {result.reply ?? "已收到你的订阅请求。"}
              </p>
            </div>
            <div className="mt-4 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => {
                  setResult(null);
                  setName("");
                  setUrl("");
                  setNote("");
                  setError(null);
                  nameRef.current?.focus();
                }}
                className={`${GHOST_BUTTON} ${FOCUS_RING}`}
              >
                继续添加
              </button>
              <button
                type="button"
                onClick={onClose}
                className={`${PRIMARY_BUTTON} ${FOCUS_RING}`}
              >
                关闭
              </button>
            </div>
          </div>
        ) : (
          <form
            className="mt-4 space-y-4"
            onSubmit={(e) => {
              e.preventDefault();
              void submit();
            }}
          >
            {/* 类型分段选择 */}
            <fieldset>
              <legend className="text-xs font-medium text-ink-2">信息源类型</legend>
              <div
                role="group"
                aria-label="信息源类型"
                className="mt-2 inline-flex flex-wrap gap-1 rounded-chip border border-line/70 bg-surface-2/50 p-[3px]"
              >
                {KIND_OPTIONS.map((o) => (
                  <button
                    key={o.value}
                    type="button"
                    aria-pressed={kind === o.value}
                    onClick={() => setKind(o.value)}
                    className={`inline-flex h-8 items-center rounded-chip px-3 text-[13px] font-medium transition-all duration-150 ${FOCUS_RING} ${
                      kind === o.value
                        ? "bg-surface text-ink shadow-sm"
                        : "text-ink-2 hover:text-ink"
                    }`}
                  >
                    {o.label}
                  </button>
                ))}
              </div>
            </fieldset>

            {/* 名称（按类型给 placeholder 与提示） */}
            <div>
              <label htmlFor="source-name" className="text-xs font-medium text-ink-2">
                名称
              </label>
              <input
                id="source-name"
                ref={nameRef}
                value={name}
                onChange={(e) => setName(e.target.value)}
                maxLength={100}
                placeholder={option.placeholder}
                className={`mt-1.5 ${INPUT_CLASS}`}
              />
              <p className="mt-1.5 text-xs leading-relaxed text-ink-3">{option.hint}</p>
            </div>

            {/* 链接：网站·博客与公众号桥接均可填写。 */}
            {option.showUrl && (
              <div>
                <label htmlFor="source-url" className="text-xs font-medium text-ink-2">
                  链接（可选）
                </label>
                <input
                  id="source-url"
                  type="url"
                  value={url}
                  onChange={(e) => setUrl(e.target.value)}
                  placeholder="https://…"
                  className={`mt-1.5 ${INPUT_CLASS}`}
                />
              </div>
            )}

            {/* 补充说明（可选） */}
            <div>
              <label htmlFor="source-note" className="text-xs font-medium text-ink-2">
                补充说明（可选）
              </label>
              <textarea
                id="source-note"
                value={note}
                onChange={(e) => setNote(e.target.value)}
                maxLength={MAX_NOTE_LEN}
                rows={3}
                placeholder="想重点关注什么方面"
                className={`mt-1.5 resize-none leading-relaxed ${INPUT_CLASS}`}
              />
              <p className="mt-1 text-right font-data text-[11px] text-ink-3">
                {note.length}/{MAX_NOTE_LEN}
              </p>
            </div>

            {/* 关注时长：原生 radio 视觉隐藏，label 呈现为可选中卡片 */}
            <fieldset>
              <legend className="text-xs font-medium text-ink-2">关注时长</legend>
              <div className="mt-2 grid grid-cols-2 gap-2">
                {(
                  [
                    { value: "long", label: "长期关注" },
                    { value: "temp", label: "临时关注（7 天）" },
                  ] as const
                ).map((o) => (
                  <label
                    key={o.value}
                    className="flex cursor-pointer items-center justify-center gap-2 rounded-card border border-line bg-surface/70 px-3 py-2 text-[13px] text-ink-2 transition-all duration-150 has-[:checked]:border-brand/50 has-[:checked]:bg-brand-soft/60 has-[:checked]:font-medium has-[:checked]:text-brand-ink has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-offset-2 has-[:focus-visible]:outline-brand"
                  >
                    <input
                      type="radio"
                      name="source-duration"
                      value={o.value}
                      checked={duration === o.value}
                      onChange={() => setDuration(o.value)}
                      className="peer sr-only"
                    />
                    <span
                      aria-hidden="true"
                      className="size-1.5 rounded-full bg-ink-3/50 transition-colors duration-150 peer-checked:bg-brand"
                    />
                    {o.label}
                  </label>
                ))}
              </div>
            </fieldset>

            {error && (
              <p role="alert" className="text-xs text-danger">
                {error}
              </p>
            )}
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={onClose}
                className={`${GHOST_BUTTON} ${FOCUS_RING}`}
              >
                取消
              </button>
              <button
                type="submit"
                disabled={submitting}
                className={`${PRIMARY_BUTTON} ${FOCUS_RING}`}
              >
                {submitting ? "提交中…" : "提交订阅请求"}
              </button>
            </div>
          </form>
        )}
      </motion.div>
    </div>
  );
}
