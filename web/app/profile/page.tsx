"use client";

// 个人画像页（/profile）：mission-control 风格的「个人数据仪表盘」——
// 页头（昵称首字头像 + 双语 kicker）、反馈统计卡（font-data 大数字 + 语义色图标）、
// LLM 画像文本（card-holo 渐变描边，属 AI 时刻）、主题权重横向条形图（入场生长动画）、
// 最近反馈时间线（信号语义色节点）。静态导出友好的纯 client page：
// 数据在浏览器侧经 /api/profile/me 拉取（需登录）。
// 「个人订阅源 / 订阅请求记录」的管理已并入 SourceRequestDialog（首页「＋ 添加信息源」唤起）。

import { useEffect, useRef, useState, type ReactNode } from "react";
import { motion, useReducedMotion, type Variants } from "framer-motion";
import * as api from "@/lib/api";
import { AvatarImageError, normalizeAvatarFile } from "@/lib/auth/avatarImage";
import { relativeTime } from "@/lib/shared/format";
import { getTopicLabel } from "@/lib/brief/topics";
import { useUser } from "@/lib/auth/user";
import DataError from "@/components/ui/DataError";
import UserAvatar from "@/components/auth/UserAvatar";
import ThemeToggle from "@/components/ui/ThemeToggle";
import AmbientBackground from "@/components/ui/AmbientBackground";

/** 入场编排：整体交错淡入上移，缓动与设计令牌 --ease-emphasized 一致。 */
const container: Variants = {
  hidden: {},
  show: { transition: { staggerChildren: 0.12, delayChildren: 0.05 } },
};
const item: Variants = {
  hidden: { opacity: 0, y: 12 },
  show: { opacity: 1, y: 0, transition: { duration: 0.5, ease: [0.16, 1, 0.3, 1] } },
};
/** 统计卡网格：自身不变换，仅作为子卡交错入场的发令器。 */
const statGrid: Variants = {
  hidden: {},
  show: { transition: { staggerChildren: 0.07 } },
};
const statItem: Variants = {
  hidden: { opacity: 0, y: 10 },
  show: { opacity: 1, y: 0, transition: { duration: 0.45, ease: [0.16, 1, 0.3, 1] } },
};

type IconProps = { className?: string };

/** 线性图标基底：与 DataError/EmptyState 同一套 stroke 语言。 */
function SvgBase({ className, children }: IconProps & { children: ReactNode }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.5}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className={className}
    >
      {children}
    </svg>
  );
}

function IconFeedback({ className }: IconProps) {
  return (
    <SvgBase className={className}>
      <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
    </SvgBase>
  );
}
function IconThumbUp({ className }: IconProps) {
  return (
    <SvgBase className={className}>
      <path d="M7 10v12" />
      <path d="M15 5.88 14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2a3.13 3.13 0 0 1 3 3.88Z" />
    </SvgBase>
  );
}
function IconThumbDown({ className }: IconProps) {
  return (
    <SvgBase className={className}>
      <path d="M17 14V2" />
      <path d="M9 18.12 10 14H4.17a2 2 0 0 1-1.92-2.56l2.33-8A2 2 0 0 1 6.5 2H20a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-2.76a2 2 0 0 0-1.79 1.11L12 22a3.13 3.13 0 0 1-3-3.88Z" />
    </SvgBase>
  );
}
function IconClick({ className }: IconProps) {
  return (
    <SvgBase className={className}>
      <path d="m4 4 7.07 16.97 2.51-7.39 7.39-2.51L4 4z" />
    </SvgBase>
  );
}
function IconExpand({ className }: IconProps) {
  return (
    <SvgBase className={className}>
      <path d="M8 3H3v5" />
      <path d="m3 3 6 6" />
      <path d="M16 21h5v-5" />
      <path d="m21 21-6-6" />
    </SvgBase>
  );
}
function IconStar({ className }: IconProps) {
  return (
    <SvgBase className={className}>
      <path d="M12 2l3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01L12 2z" />
    </SvgBase>
  );
}
function IconUser({ className }: IconProps) {
  return (
    <SvgBase className={className}>
      <path d="M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2" />
      <circle cx="12" cy="7" r="4" />
    </SvgBase>
  );
}

/** 统计卡：图标底色按信号语义分色（反馈=青 / 赞=success / 踩=danger / 点击=accent / 收藏=gold）。 */
const STATS: {
  key: keyof api.ApiProfile["stats"];
  label: string;
  tile: string;
  icon: ReactNode;
}[] = [
  {
    key: "feedbackCount",
    label: "反馈",
    tile: "border-brand/25 bg-brand/10 text-brand",
    icon: <IconFeedback className="size-4" />,
  },
  {
    key: "likeCount",
    label: "点赞",
    tile: "border-success/25 bg-success/10 text-success",
    icon: <IconThumbUp className="size-4" />,
  },
  {
    key: "dislikeCount",
    label: "点踩",
    tile: "border-danger/25 bg-danger/10 text-danger",
    icon: <IconThumbDown className="size-4" />,
  },
  {
    key: "clickCount",
    label: "原文去重",
    tile: "border-accent/25 bg-accent/10 text-accent",
    icon: <IconClick className="size-4" />,
  },
  {
    key: "originalOpenCount30d",
    label: "近30天原文打开",
    tile: "border-brand/25 bg-brand/10 text-brand",
    icon: <IconClick className="size-4" />,
  },
  {
    key: "expandCount30d",
    label: "近30天展开",
    tile: "border-accent/25 bg-accent/10 text-accent",
    icon: <IconExpand className="size-4" />,
  },
  {
    key: "favoriteCount",
    label: "收藏",
    tile: "border-gold/25 bg-gold/10 text-gold",
    icon: <IconStar className="size-4" />,
  },
];

/** 时间线节点：信号 → 语义色（赞=success / 踩=danger / 点击=brand；未知信号落回中性）。 */
const SIGNAL_META: Record<string, { label: string; dot: string; text: string }> = {
  like: { label: "点赞", dot: "bg-success", text: "text-success" },
  dislike: { label: "点踩", dot: "bg-danger", text: "text-danger" },
  click: { label: "原文去重", dot: "bg-brand", text: "text-brand" },
};

const FOCUS_RING =
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand";

/**
 * 页头的头像编辑位：点头像换图，有头像时可删除。
 * 图片在浏览器侧归一化（居中裁方 → 256×256 → WebP），所以出网的是几十 KB
 * 的小方图；每人只保留一张，上传即覆盖旧图（由服务端主键保证）。
 */
function AvatarEditor({ nickname }: { nickname: string }) {
  const { user, applyAvatarVersion, requestLogin } = useUser();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  if (!user) return null;

  const pick = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    // 重置 value：否则再次选择同一个文件不会触发 change。
    event.target.value = "";
    if (!file || busy) return;
    setBusy(true);
    setError(null);
    try {
      const { dataBase64 } = await normalizeAvatarFile(file);
      const res = await api.uploadMyAvatar(dataBase64);
      applyAvatarVersion(user.id, res.avatarVersion);
    } catch (cause) {
      if (api.isApiError(cause, 401)) {
        requestLogin();
      } else if (cause instanceof AvatarImageError) {
        setError(cause.message);
      } else {
        setError(api.isApiError(cause) ? cause.message : "上传头像失败");
      }
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await api.deleteMyAvatar();
      applyAvatarVersion(user.id, null);
    } catch (cause) {
      if (api.isApiError(cause, 401)) requestLogin();
      else setError(api.isApiError(cause) ? cause.message : "删除头像失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex min-w-0 items-start gap-4">
      <div className="relative shrink-0">
        <button
          type="button"
          onClick={() => inputRef.current?.click()}
          disabled={busy}
          aria-label="更换头像"
          title="更换头像"
          className={`group relative block rounded-full disabled:cursor-wait ${FOCUS_RING}`}
        >
          <UserAvatar
            userId={user.id}
            nickname={nickname}
            version={user.avatarVersion}
            className="card-holo glow-brand size-14"
            badgeClassName="card-holo glow-brand text-xl font-semibold text-brand-ink"
          />
          <span
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 flex items-center justify-center rounded-full bg-canvas/70 text-[11px] font-medium text-brand-ink opacity-0 transition-opacity duration-150 group-hover:opacity-100"
          >
            {busy ? "" : "更换"}
          </span>
          {busy && (
            <span
              aria-hidden="true"
              className="pointer-events-none absolute inset-0 flex items-center justify-center rounded-full bg-canvas/70"
            >
              <span className="size-2 animate-blink rounded-full bg-brand" />
            </span>
          )}
        </button>
        <input
          ref={inputRef}
          type="file"
          accept="image/png,image/jpeg,image/webp,image/*"
          onChange={pick}
          className="sr-only"
        />
      </div>
      <div className="min-w-0">
        <p className="font-data text-[10px] uppercase tracking-[0.3em] text-brand/75">
          Personal Dossier
        </p>
        <h1 className="mt-1 truncate font-display text-2xl font-bold tracking-[-0.01em] text-ink">
          我的画像
        </h1>
        <p className="mt-1 truncate text-[13px] text-ink-2">
          {nickname} · 你的反馈正在塑造「我的专属内容」
        </p>
        <p className="mt-1.5 text-[11px] text-ink-3">
          点击头像可上传；建议正方形图片，系统会自动裁切并压缩到 256×256，每人仅保留一张
          {user.avatarVersion != null && (
            <>
              {" · "}
              <button
                type="button"
                onClick={remove}
                disabled={busy}
                className={`text-danger transition-colors duration-150 hover:underline disabled:opacity-50 ${FOCUS_RING}`}
              >
                删除头像
              </button>
            </>
          )}
        </p>
        {error && (
          <p role="alert" className="mt-1 text-[12px] text-danger">
            {error}
          </p>
        )}
      </div>
    </div>
  );
}

/** 区块标题：英文 kicker（font-data 大写宽字距）+ 中文标题 + 可选右侧附属信息。 */
function SectionTitle({
  kicker,
  title,
  tone = "brand",
  aside,
}: {
  kicker: string;
  title: string;
  tone?: "brand" | "accent";
  aside?: ReactNode;
}) {
  return (
    <div className="flex items-end justify-between gap-3">
      <div className="min-w-0">
        <p
          className={`font-data text-[10px] uppercase tracking-[0.28em] ${
            tone === "accent" ? "text-accent/75" : "text-brand/75"
          }`}
        >
          {kicker}
        </p>
        <h2 className="mt-1 text-[15px] font-semibold text-ink">{title}</h2>
      </div>
      {aside}
    </div>
  );
}

export default function ProfilePage() {
  const { user, authLoading, requestLogin } = useUser();
  const [profile, setProfile] = useState<api.ApiProfile | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  const reduce = useReducedMotion();

  useEffect(() => {
    if (authLoading || !user) return;
    let active = true;
    setLoading(true);
    setError(null);
    api
      .getMyProfile()
      .then((data) => {
        if (active) setProfile(data);
      })
      .catch((cause) => {
        if (!active) return;
        setError(api.isApiError(cause) ? cause.message : "加载画像失败");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [authLoading, user, retry]);

  const maxAbsWeight = profile
    ? Math.max(0.01, ...profile.topicWeights.map((w) => Math.abs(w.weight)))
    : 1;

  return (
    <div className="app-shell relative isolate min-h-screen bg-canvas text-ink">
      <AmbientBackground />
      <header className="command-bar panel-glass sticky top-0 z-30 border-x-0 border-t-0 md:top-3 md:mx-auto md:max-w-4xl md:rounded-[20px] md:border">
        <div className="mx-auto flex max-w-4xl items-center justify-between gap-2 px-4 py-3">
          <a
            href="/"
            className={`rounded-chip px-3 py-1.5 text-sm font-medium text-brand-ink transition-colors duration-150 hover:bg-brand-soft ${FOCUS_RING}`}
          >
            ← 返回首页
          </a>
          <span className="font-data text-[11px] uppercase tracking-[0.2em] text-ink-3">
            我的画像
          </span>
          <ThemeToggle compact />
        </div>
      </header>

      <main className="relative z-10 mx-auto max-w-4xl px-4 py-6 sm:py-10">
        {authLoading ? (
          <p
            role="status"
            className="flex items-center justify-center gap-2.5 py-20 text-sm text-ink-3"
          >
            <span aria-hidden="true" className="size-2 animate-blink rounded-full bg-brand" />
            身份核验中…
          </p>
        ) : !user ? (
          /* 未登录引导：网格淡出底纹 + 辉光图标 + 主按钮 */
          <motion.div
            initial={{ opacity: 0, scale: 0.97, y: 10 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            transition={{ duration: 0.4, ease: [0.16, 1, 0.3, 1] }}
            className="relative flex flex-col items-center overflow-hidden rounded-pop border border-line bg-surface/80 px-8 py-14 text-center shadow-pop backdrop-blur-md"
          >
            <span
              aria-hidden="true"
              className="bg-grid-fade pointer-events-none absolute inset-0"
            />
            <span
              aria-hidden="true"
              className="glow-brand relative flex size-16 items-center justify-center rounded-full border border-brand/30 bg-brand-soft/50"
            >
              <IconUser className="size-7 text-brand" />
            </span>
            <p className="relative mt-6 font-data text-[10px] uppercase tracking-[0.3em] text-brand/75">
              Auth Required
            </p>
            <p className="relative mt-3 text-[15px] font-semibold text-ink">
              登录后查看你的个人画像
            </p>
            <p className="relative mt-1.5 max-w-sm text-sm leading-relaxed text-ink-3">
              你的 👍/👎、原文去重与收藏形成偏好画像；原文打开和展开另计阅读统计。
            </p>
            <button
              type="button"
              onClick={requestLogin}
              className={`relative mt-6 rounded-chip bg-brand px-6 py-2 text-sm font-semibold text-canvas transition-all duration-150 hover:glow-brand ${FOCUS_RING}`}
            >
              昵称登录
            </button>
          </motion.div>
        ) : loading && !profile ? (
          <p
            role="status"
            className="flex items-center justify-center gap-2.5 py-20 text-sm text-ink-3"
          >
            <span aria-hidden="true" className="size-2 animate-blink rounded-full bg-brand" />
            画像数据接入中…
          </p>
        ) : error && !profile ? (
          <DataError
            message={`加载画像失败：${error}`}
            onRetry={() => setRetry((v) => v + 1)}
          />
        ) : profile ? (
          <motion.div
            variants={container}
            initial="hidden"
            animate="show"
            className="space-y-5"
          >
            {/* 页头：头像（可上传/删除） + 双语 kicker + 大标题 */}
            <motion.header variants={item}>
              <AvatarEditor nickname={profile.nickname} />
            </motion.header>

            {/* 统计区：画像信号 + 近 30 天阅读行为，font-data 大数字 + 语义色图标 */}
            <motion.section
              variants={statGrid}
              aria-label="画像与阅读统计"
              className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-7"
            >
              {STATS.map((s, i) => (
                <motion.div
                  key={s.key}
                  variants={statItem}
                  className={`rounded-card border border-line bg-surface/80 px-4 py-3.5 shadow-card backdrop-blur-sm transition-colors duration-150 hover:border-line-2 ${
                    i === STATS.length - 1
                      ? "col-span-2 sm:col-span-2 lg:col-span-1"
                      : ""
                  }`}
                >
                  <span
                    aria-hidden="true"
                    className={`flex size-8 items-center justify-center rounded-[10px] border ${s.tile}`}
                  >
                    {s.icon}
                  </span>
                  <div className="mt-2.5 font-data text-[26px] font-semibold leading-none text-ink">
                    {profile.stats[s.key]}
                  </div>
                  <div className="mt-2 text-[11px] font-medium tracking-[0.08em] text-ink-3">
                    {s.label}
                  </div>
                </motion.div>
              ))}
            </motion.section>

            {/* LLM 画像文本：card-holo 渐变描边（AI 时刻） */}
            <motion.section variants={item} className="card-holo rounded-card shadow-card">
              <div className="p-5">
                <SectionTitle
                  tone="accent"
                  kicker="Preference Model"
                  title="系统理解的你的偏好"
                  aside={
                    <span className="font-data text-[10px] uppercase tracking-[0.2em] text-accent/60">
                      AI
                    </span>
                  }
                />
                {profile.profileText ? (
                  <p className="mt-3.5 text-[15px] leading-[1.8] text-ink">
                    {profile.profileText}
                  </p>
                ) : (
                  <div className="mt-3.5">
                    <p className="text-[15px] leading-[1.8] text-ink-2">
                      还没有足够反馈——去给感兴趣的条目点几个 👍，系统会逐步学会你的口味。
                    </p>
                    <a
                      href="/"
                      className={`mt-4 inline-flex h-9 items-center rounded-chip bg-brand px-4 text-[13px] font-semibold text-canvas transition-all duration-150 hover:glow-brand ${FOCUS_RING}`}
                    >
                      回到信号列表 →
                    </a>
                  </div>
                )}
              </div>
            </motion.section>

            {/* 主题权重：横向条形图，宽度按 |weight| 归一化，入场生长动画 */}
            <motion.section
              variants={item}
              className="rounded-card border border-line bg-surface/80 p-5 shadow-card backdrop-blur-sm"
            >
              <SectionTitle
                kicker="Topic Weights"
                title="主题权重"
                aside={
                  <span className="font-data text-[11px] text-ink-3">按 |权重| 归一化</span>
                }
              />
              {profile.topicWeights.length === 0 ? (
                <p className="mt-3.5 text-[13px] leading-relaxed text-ink-3">
                  还没有反馈数据。对条目 👍/👎 或点击原文后，这里会显示各主题的偏好权重。
                </p>
              ) : (
                <ul className="mt-5 space-y-3.5">
                  {profile.topicWeights.map((w, i) => {
                    const label = getTopicLabel(w.topicId) ?? w.topicId;
                    const pct = Math.min(
                      100,
                      (Math.abs(w.weight) / maxAbsWeight) * 100,
                    );
                    return (
                      <li key={w.topicId} className="flex items-center gap-3">
                        <span className="w-6 shrink-0 font-data text-[11px] text-ink-3">
                          {String(i + 1).padStart(2, "0")}
                        </span>
                        <span
                          className="w-24 shrink-0 truncate text-[13px] font-medium text-ink-2 sm:w-36"
                          title={label}
                        >
                          {label}
                        </span>
                        <span
                          aria-hidden="true"
                          className="h-2 flex-1 overflow-hidden rounded-full bg-surface-2"
                        >
                          <motion.span
                            className={`block h-full rounded-full ${
                              w.weight >= 0 ? "bg-gradient-brand" : "bg-danger"
                            }`}
                            initial={reduce ? false : { width: 0 }}
                            animate={{ width: `${pct}%` }}
                            transition={{
                              duration: 0.7,
                              ease: [0.16, 1, 0.3, 1],
                              delay: 0.35 + i * 0.06,
                            }}
                          />
                        </span>
                        <span
                          className={`w-14 shrink-0 text-right font-data text-xs ${
                            w.weight >= 0 ? "text-ink-2" : "text-danger"
                          }`}
                        >
                          {w.weight >= 0 ? "+" : ""}
                          {w.weight.toFixed(2)}
                        </span>
                        <span className="w-12 shrink-0 text-right font-data text-[11px] text-ink-3">
                          {w.n} 次
                        </span>
                      </li>
                    );
                  })}
                </ul>
              )}
            </motion.section>

            {/* 最近反馈：时间线，节点按信号语义着色 */}
            <motion.section
              variants={item}
              className="rounded-card border border-line bg-surface/80 p-5 shadow-card backdrop-blur-sm"
            >
              <SectionTitle
                kicker="Feedback Stream"
                title="最近反馈"
                aside={
                  <div className="flex shrink-0 items-center gap-3 text-[11px] text-ink-3">
                    {(
                      [
                        ["bg-success", "赞"],
                        ["bg-danger", "踩"],
                        ["bg-brand", "原文去重"],
                      ] as const
                    ).map(([dot, label]) => (
                      <span key={label} className="flex items-center gap-1">
                        <span
                          aria-hidden="true"
                          className={`size-1.5 rounded-full ${dot}`}
                        />
                        {label}
                      </span>
                    ))}
                  </div>
                }
              />
              {profile.recentFeedback.length === 0 ? (
                <p className="mt-3.5 text-[13px] leading-relaxed text-ink-3">
                  还没有反馈记录。看到感兴趣的条目，随手点个 👍 或
                  👎，这里会留下你的足迹。
                </p>
              ) : (
                <ul className="relative mt-5">
                  <span
                    aria-hidden="true"
                    className="absolute bottom-2.5 left-[4.5px] top-2.5 w-px bg-gradient-to-b from-brand/50 via-line-2/70 to-transparent"
                  />
                  {profile.recentFeedback.slice(0, 20).map((f, i) => {
                    const meta = SIGNAL_META[f.signal] ?? {
                      label: f.signal,
                      dot: "bg-ink-3",
                      text: "text-ink-3",
                    };
                    return (
                      <li
                        key={`${f.itemId}:${f.createdAt}:${i}`}
                        className="relative flex items-baseline gap-3 pb-3.5 pl-5 last:pb-0"
                      >
                        <span
                          aria-hidden="true"
                          className={`absolute left-0 top-[6px] size-[10px] rounded-full border-2 border-surface ${meta.dot}`}
                        />
                        <span className="min-w-0 flex-1 truncate text-sm text-ink">
                          {f.title}
                        </span>
                        <span
                          className={`shrink-0 text-[11px] font-medium ${meta.text}`}
                        >
                          {meta.label}
                        </span>
                        <span className="shrink-0 font-data text-[11px] text-ink-3">
                          {relativeTime(f.createdAt)}
                        </span>
                      </li>
                    );
                  })}
                </ul>
              )}
            </motion.section>
          </motion.div>
        ) : null}
      </main>
    </div>
  );
}
