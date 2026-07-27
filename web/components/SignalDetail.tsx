"use client";

import { useEffect, useRef, useState } from "react";
import { motion, useReducedMotion, type Variants } from "framer-motion";
import type { ItemView } from "@/lib/types";
import { formatDate } from "@/lib/format";
import { getTitleDisplay } from "@/lib/title";
import { getTopicLabel } from "@/lib/topics";
import { safeHttpUrl } from "@/lib/url";
import { useUser } from "@/lib/user";
import Markdown from "./Markdown";
import DataError from "./DataError";
import FeedbackButtons from "./FeedbackButtons";
import CommentsSection from "./CommentsSection";

/** 分类 → 徽章配色：cat 色 12% 浅底 + 分类色文字，与列表行 SignalRow 的 CATEGORY_CHIP 对齐。 */
const CATEGORY_BADGE: Record<string, string> = {
  研究: "bg-cat-research/12 text-cat-research",
  产品: "bg-cat-product/12 text-cat-product",
  观点: "bg-cat-opinion/12 text-cat-opinion",
  政策: "bg-cat-policy/12 text-cat-policy",
  行业: "bg-cat-industry/12 text-cat-industry",
};
const CATEGORY_BADGE_DEFAULT = "bg-cat-neutral/12 text-cat-neutral";

/** 分数色阶（设计规范 §2.1）：≥0.65 success；0.45–0.65 brand；<0.45 ink-3。 */
function scoreTones(score: number): { text: string; bar: string } {
  if (score >= 0.65) return { text: "text-success", bar: "bg-success" };
  if (score >= 0.45) return { text: "text-brand-ink", bar: "bg-brand" };
  return { text: "text-ink-3", bar: "bg-ink-3" };
}

/** 小节标题：kicker 样式（设计规范 §2.3）。 */
const KICKER = "text-[11px] font-medium uppercase tracking-[0.08em] text-ink-3";

/** 入场编排：整体交错淡入上移，缓动与设计令牌 --ease-emphasized 一致。 */
const container: Variants = {
  hidden: {},
  show: { transition: { staggerChildren: 0.07, delayChildren: 0.04 } },
};
const section: Variants = {
  hidden: { opacity: 0, y: 12 },
  show: { opacity: 1, y: 0, transition: { duration: 0.45, ease: [0.16, 1, 0.3, 1] } },
};

/** 快捷键提示键帽：font-data 等宽小字，与 EmptyState 同款。 */
function Kbd({ children }: { children: string }) {
  return (
    <kbd className="rounded border border-line-2/60 bg-surface/70 px-1.5 py-px font-data text-[10px] font-medium text-ink-2">
      {children}
    </kbd>
  );
}

/** DOI / arXiv 元数据徽章：font-data 等宽小字；能拼出安全 http(s) 链接时可点（新标签页）。 */
function MetaChip({ label, href }: { label: string; href: string | null }) {
  const cls =
    "rounded-md border border-line bg-surface-2/60 px-1.5 py-0.5 font-data text-[10px] text-ink-2";
  if (!href) return <span className={cls}>{label}</span>;
  return (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      className={`${cls} transition-colors duration-150 hover:border-brand/50 hover:text-brand-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand`}
    >
      {label} ↗
    </a>
  );
}

/** 正文骨架：surface-2 脉动条模拟段落版式（prefers-reduced-motion 下由全局规则静止）。 */
function BodySkeleton({ className }: { className?: string }) {
  return (
    <div role="status" aria-label="正文加载中" className={className}>
      <div className="animate-shimmer space-y-2.5" aria-hidden="true">
        <div className="h-4 w-full rounded bg-surface-2" />
        <div className="h-4 w-full rounded bg-surface-2" />
        <div className="h-4 w-11/12 rounded bg-surface-2" />
        <div className="h-4 w-4/5 rounded bg-surface-2" />
        <div className="h-4 w-3/5 rounded bg-surface-2" />
      </div>
    </div>
  );
}

/** 未选中条目时的待机态：与 EmptyState 同一套「雷达 + font-data kicker + 快捷键提示」语言。 */
function NoSelection() {
  const reduce = useReducedMotion();
  return (
    <div className="hidden flex-[2] items-center justify-center p-10 md:flex">
      <motion.div
        variants={container}
        initial="hidden"
        animate="show"
        className="flex flex-col items-center text-center"
      >
        {/* 待机雷达：同心环 + 旋转扫描扇区（prefers-reduced-motion 下停转） */}
        <motion.div
          variants={section}
          className="relative flex size-28 items-center justify-center"
          aria-hidden="true"
        >
          <span className="absolute inset-0 rounded-full border border-brand/20" />
          <span className="absolute inset-3 overflow-hidden rounded-full border border-brand/25">
            <motion.span
              className="absolute inset-0 rounded-full"
              style={{
                background:
                  "conic-gradient(from 0deg, color-mix(in srgb, var(--brand) 45%, transparent), transparent 28%)",
              }}
              animate={reduce ? undefined : { rotate: 360 }}
              transition={{ duration: 3.2, repeat: Infinity, ease: "linear" }}
            />
          </span>
          <span className="panel-glass relative flex size-12 items-center justify-center rounded-full glow-brand">
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth={1.5}
              strokeLinecap="round"
              className="size-5 text-brand"
            >
              <circle cx="12" cy="12" r="9" opacity={0.35} />
              <circle cx="12" cy="12" r="4.5" opacity={0.55} />
              <line x1="12" y1="12" x2="19" y2="8" />
              <circle cx="15.6" cy="14.8" r="1.1" fill="currentColor" stroke="none" />
            </svg>
          </span>
        </motion.div>
        <motion.p
          variants={section}
          className="mt-6 font-data text-[11px] uppercase tracking-[0.3em] text-brand/80"
        >
          Standby · Awaiting Selection
        </motion.p>
        <motion.p variants={section} className="mt-3 text-sm font-medium text-ink-2">
          从左侧选择一条信号查看详情
        </motion.p>
        <motion.p
          variants={section}
          className="mt-4 flex flex-wrap items-center justify-center gap-x-1.5 gap-y-1 text-xs text-ink-3"
        >
          <Kbd>j</Kbd>
          <Kbd>k</Kbd>
          切换条目 ·<Kbd>o</Kbd> 打开原文 ·<Kbd>/</Kbd> 搜索
        </motion.p>
      </motion.div>
    </div>
  );
}

/** item 可能只含列表轻量字段（详情请求还在路上，bodyLoading=true），全字段到位后自动补全。 */
export default function SignalDetail({
  item,
  bodyLoading = false,
  starred = false,
  onToggleStar,
  bodyError,
  onRetry,
}: {
  item: ItemView | null;
  bodyLoading?: boolean;
  starred?: boolean;
  onToggleStar?: () => void;
  bodyError?: string | null;
  onRetry?: () => void;
}) {
  const [lang, setLang] = useState<"zh" | "en">("zh");
  const scrollRef = useRef<HTMLElement>(null);
  const { trackClick } = useUser();

  // 切换条目时回到顶部（否则缓存命中的条目会停留在上一条的滚动位置）。
  useEffect(() => {
    scrollRef.current?.scrollTo(0, 0);
  }, [item?.id]);

  if (!item) return <NoSelection />;

  const isZh = lang === "zh";
  const title = getTitleDisplay(item);
  const detailTitle = isZh ? title.primary : item.title;
  const body = isZh ? item.body_zh : null;
  const summary = isZh ? item.summary_zh || item.summary : item.summary;
  const topics = (item.topic_ids ?? [])
    .map(getTopicLabel)
    .filter((topic): topic is string => topic !== undefined);
  const evidence = (item.evidence_urls ?? [])
    .map(safeHttpUrl)
    .filter((url): url is string => url !== null);
  // 历史条目可能保留已下线主题的打分理由；与主题标签一样只展示当前目录中的主题。
  const reasons = (item.reasons ?? []).filter((reason) => {
    const topicId = /^([a-z0-9_]+):/i.exec(reason)?.[1];
    return topicId === undefined || getTopicLabel(topicId) !== undefined;
  });
  // 事实核查智能体标出的风险/存疑点（空串过滤掉）。
  const riskFlags = (item.risk_flags ?? []).filter((flag) => flag.trim().length > 0);
  // analyst 智能体产出的中文要点（与 body_zh 同层），只在中文模式展示；空行过滤掉。
  const keyPoints = (item.key_points ?? []).filter((point) => point.trim().length > 0);
  const authors = item.authors ?? [];
  const score = item.total_score ?? item.score?.total ?? null;
  // 四个子维度任一缺失就不展示该格；色阶与总分同一套映射。
  const scoreDims = (
    [
      ["相关性", item.score?.relevance],
      ["新颖性", item.score?.novelty],
      ["可信度", item.score?.credibility],
      ["影响力", item.score?.impact],
    ] as Array<[string, number | undefined]>
  )
    .filter((dim): dim is [string, number] => dim[1] !== undefined)
    .map(([label, value]) => ({ label, value }));
  const hasEn = Boolean(item.title || item.summary);
  const originalUrl = safeHttpUrl(item.url);
  const doiUrl = item.doi ? safeHttpUrl(`https://doi.org/${item.doi.trim()}`) : null;
  const arxivUrl = item.arxiv_id
    ? safeHttpUrl(`https://arxiv.org/abs/${item.arxiv_id.trim()}`)
    : null;

  return (
    <article ref={scrollRef} className="reading-cone w-full overflow-y-auto p-5 md:h-full md:flex-[2] md:p-7 xl:p-9">
      <div className="mx-auto max-w-[50rem]">
        {/* key 按条目 id 重挂：切换信号时入场编排重播一遍 */}
        <motion.div key={item.id} variants={container} initial="hidden" animate="show">
          {/* 头部：font-data kicker → chip 行 → 标题 → 原题 → 作者/主题/标识符 */}
          <motion.header
            variants={section}
            className="detail-hero card-holo relative overflow-hidden rounded-[18px] p-5 shadow-card sm:p-6"
          >
            <span aria-hidden="true" className="absolute inset-x-0 top-0 h-[2px] bg-gradient-brand" />
            <div className="relative flex items-center gap-3">
              <p className="font-data text-[10px] uppercase tracking-[0.3em] text-brand/80">
                Signal Intel
              </p>
              <span aria-hidden="true" className="h-px flex-1 bg-gradient-to-r from-brand/35 to-transparent" />
              <span className="font-data text-[9px] uppercase tracking-[0.16em] text-ink-3">
                Node {item.id.slice(0, 6)}
              </span>
            </div>
            <div className="relative mt-3 flex flex-wrap items-center gap-x-2.5 gap-y-2 text-xs">
              {item.category && (
                <span
                  className={`rounded-chip px-2.5 py-0.5 text-[11px] font-medium ${
                    CATEGORY_BADGE[item.category] ?? CATEGORY_BADGE_DEFAULT
                  }`}
                >
                  {item.category}
                </span>
              )}
              {item.explore && (
                <span
                  className="rounded-chip border border-accent/40 bg-accent/5 px-2.5 py-0.5 text-[11px] font-medium text-accent"
                  title="探索位：低于阈值的随机插入，帮系统发现你的新兴趣"
                >
                  ✦ 探索
                </span>
              )}
              {item.personal && (
                <span
                  className="rounded-chip bg-brand/10 px-2.5 py-0.5 text-[11px] font-medium text-brand"
                  title="来自你订阅的信息源，只影响你的「为我推荐」"
                >
                  我的订阅
                </span>
              )}
              {item.source && <span className="font-medium text-ink-2">{item.source}</span>}
              {item.published_at && (
                <span className="text-ink-3">· {formatDate(item.published_at)}</span>
              )}
              <span
                className="inline-flex items-center gap-1 text-ink-3"
                title="评论数（含回复）"
              >
                <span aria-hidden="true">💬</span>
                <span className="font-data text-[11px]">{item.comment_count}</span>
              </span>
              {hasEn && (
                <span className="ml-auto">
                  <button
                    type="button"
                    onClick={() => setLang(isZh ? "en" : "zh")}
                    className="inline-flex h-8 items-center rounded-lg border border-line px-2.5 text-xs text-ink-2 transition-colors duration-150 hover:border-brand/60 hover:text-brand-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
                  >
                    {isZh ? "看英文原始摘要" : "看中文解读"}
                  </button>
                </span>
              )}
            </div>

            <h1 className="relative mt-4 font-display text-[24px] font-bold leading-[1.38] tracking-[-0.015em] text-ink sm:text-[27px]">
              {detailTitle}
            </h1>
            {isZh && title.original && (
              <p className="relative mt-2 text-[15px] leading-[1.6] text-ink-3">原题：{title.original}</p>
            )}
            {!isZh && title.primary && title.primary !== item.title && (
              <p className="relative mt-2 text-sm leading-[1.6] text-ink-3">中文标题：{title.primary}</p>
            )}

            {(authors.length > 0 || topics.length > 0 || item.doi || item.arxiv_id) && (
              <div className="relative mt-3 flex flex-wrap items-center gap-x-3 gap-y-1.5 border-t border-line/70 pt-3 text-xs text-ink-3">
                {authors.length > 0 && (
                  <span>
                    {authors.slice(0, 6).join("、")}
                    {authors.length > 6 ? " 等" : ""}
                  </span>
                )}
                {item.doi && <MetaChip label={`DOI ${item.doi}`} href={doiUrl} />}
                {item.arxiv_id && <MetaChip label={`arXiv ${item.arxiv_id}`} href={arxivUrl} />}
                {topics.length > 0 && (
                  <span className="flex flex-wrap gap-1.5">
                    {topics.map((t) => (
                      <span
                        key={t}
                        className="rounded-chip bg-surface-2 px-2 py-0.5 text-[11px] text-ink-2"
                      >
                        #{t}
                      </span>
                    ))}
                  </span>
                )}
              </div>
            )}
          </motion.header>

          {/* 评分面板：大号 font-data 总分 + 总分条；四个子维度小条按同一色阶着色 */}
          {score != null && (
            <motion.section
              variants={section}
              title="综合评分（0–1）：相关性 / 新颖性 / 可信度 / 影响力加权"
              className="relative mt-5 overflow-hidden rounded-[18px] border border-line bg-surface/65 p-4 shadow-card backdrop-blur-sm"
            >
              <span aria-hidden="true" className="absolute inset-y-0 left-0 w-px bg-gradient-to-b from-brand via-accent to-transparent opacity-70" />
              <div className="flex items-center gap-4">
                <div className="flex shrink-0 items-baseline gap-1">
                  <span
                    className={`font-data text-[26px] font-semibold leading-none ${scoreTones(score).text} ${
                      score >= 0.65 ? "text-glow" : ""
                    }`}
                  >
                    {score.toFixed(2)}
                  </span>
                  <span className="font-data text-[11px] text-ink-3">/1</span>
                </div>
                <div className="min-w-0 flex-1">
                  <span className={KICKER}>综合评分</span>
                  <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-surface-2">
                    <motion.div
                      className={`h-full rounded-full ${scoreTones(score).bar}`}
                      initial={{ width: 0 }}
                      animate={{ width: `${Math.min(100, Math.max(0, score * 100))}%` }}
                      transition={{ duration: 0.75, delay: 0.2 }}
                    />
                  </div>
                </div>
              </div>
              {scoreDims.length > 0 && (
                <div className="mt-4 grid grid-cols-2 gap-x-4 gap-y-3 border-t border-line pt-3 sm:grid-cols-4">
                  {scoreDims.map((dim) => (
                    <div key={dim.label}>
                      <div className="flex items-baseline justify-between gap-2">
                        <span className="text-[11px] text-ink-3">{dim.label}</span>
                        <span className={`font-data text-[11px] ${scoreTones(dim.value).text}`}>
                          {dim.value.toFixed(2)}
                        </span>
                      </div>
                      <div className="mt-1 h-1 overflow-hidden rounded-full bg-surface-2">
                        <motion.div
                          className={`h-full rounded-full ${scoreTones(dim.value).bar}`}
                          initial={{ width: 0 }}
                          animate={{ width: `${Math.min(100, Math.max(0, dim.value * 100))}%` }}
                          transition={{ duration: 0.65, delay: 0.28 }}
                        />
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </motion.section>
          )}

          {bodyError && (
            <motion.div variants={section} className="mt-6">
              <DataError message={bodyError} onRetry={onRetry} compact />
            </motion.div>
          )}

          {isZh && keyPoints.length > 0 && (
            <motion.section variants={section} className="mt-8">
              <h2 className={`mb-3 ${KICKER}`}>要点</h2>
              <ul className="space-y-2">
                {keyPoints.map((point, i) => (
                  <li
                    key={i}
                    className="flex items-start gap-3 rounded-card border border-line bg-surface px-4 py-3 shadow-card transition-colors duration-150 hover:border-line-2"
                  >
                    <span
                      aria-hidden="true"
                      className="mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full bg-gradient-brand font-data text-[11px] font-semibold text-canvas"
                    >
                      {i + 1}
                    </span>
                    <span className="text-sm leading-[1.7] text-ink">{point}</span>
                  </li>
                ))}
              </ul>
            </motion.section>
          )}

          {/* 正文：深度解读 Markdown > 摘要 > 骨架/空态；摘要先到时下方挂骨架等待深度解读 */}
          <motion.section variants={section} className="mt-8">
            {isZh && body ? (
              <Markdown>{body}</Markdown>
            ) : summary ? (
              <p className="text-[15px] leading-[1.85] text-ink">{summary}</p>
            ) : !bodyLoading ? (
              <p className="text-sm text-ink-3">暂无正文。</p>
            ) : null}
            {isZh && !body && bodyLoading && (
              <BodySkeleton className={summary ? "mt-4" : undefined} />
            )}
            {isZh && !body && summary && !bodyLoading && (
              <p className="mt-3 text-xs text-ink-3">
                （这条深度解读未通过生成或事实核查，暂时只显示摘要）
              </p>
            )}
          </motion.section>

          {reasons.length > 0 && (
            <motion.section
              variants={section}
              className="mt-8 rounded-card border border-line bg-surface-2/40 p-4"
            >
              <h2 className={`mb-2 ${KICKER}`}>入选理由</h2>
              <ul className="list-disc space-y-1 pl-5 text-xs leading-[1.7] text-ink-3 marker:text-ink-3">
                {reasons.map((r, i) => (
                  <li key={i}>{r}</li>
                ))}
              </ul>
            </motion.section>
          )}

          {riskFlags.length > 0 && (
            <motion.section
              variants={section}
              className="mt-4 rounded-card border border-danger/25 bg-danger/5 p-4"
            >
              <h2 className="mb-2 text-[11px] font-medium uppercase tracking-[0.08em] text-danger/70">
                风险提示
              </h2>
              <ul className="list-disc space-y-1 pl-5 text-xs leading-[1.7] text-ink-2 marker:text-danger">
                {riskFlags.map((flag, i) => (
                  <li key={i}>{flag}</li>
                ))}
              </ul>
            </motion.section>
          )}

          {evidence.length > 0 && (
            <motion.section variants={section} className="mt-8">
              <h2 className={`mb-2 ${KICKER}`}>溯源</h2>
              <ul className="space-y-1.5 text-sm">
                {evidence.map((safeUrl, i) => (
                  <li key={safeUrl} className="flex items-baseline gap-2">
                    <span className="shrink-0 font-data text-[11px] text-ink-3">[{i + 1}]</span>
                    <a
                      href={safeUrl}
                      target="_blank"
                      rel="noreferrer"
                      className="break-all text-brand-ink underline decoration-line-2 underline-offset-4 transition-colors duration-150 hover:decoration-brand"
                    >
                      {safeUrl}
                    </a>
                  </li>
                ))}
              </ul>
            </motion.section>
          )}
        </motion.div>

        <hr className="my-8 border-line" />
        <CommentsSection itemId={item.id} />

        {/* 吸底操作条：panel-glass 毛玻璃浮动在正文之上；sticky 保持文档流，滚到底时自然归位不遮内容。 */}
        <div className="action-dock sticky z-10 mt-10">
          <div className="panel-glass flex flex-wrap items-center gap-2 rounded-pop px-3 py-2 shadow-pop">
            <FeedbackButtons item={item} />
            {onToggleStar && (
              <button
                type="button"
                onClick={onToggleStar}
                aria-pressed={starred}
                title={starred ? "取消收藏" : "收藏"}
                className={`inline-flex h-8 items-center gap-1 rounded-lg px-2.5 text-xs transition-colors duration-150 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand ${
                  starred ? "bg-gold/10 text-gold" : "text-ink-3 hover:bg-surface-2 hover:text-gold"
                }`}
              >
                {starred ? "★ 已收藏" : "☆ 收藏"}
              </button>
            )}
            {originalUrl && (
              <a
                href={originalUrl}
                target="_blank"
                rel="noreferrer"
                onClick={() => trackClick(item.id)}
                className="ml-auto inline-flex h-8 items-center gap-1 rounded-lg bg-brand px-3.5 text-xs font-medium text-canvas transition-all duration-150 hover:bg-brand-ink hover:glow-brand focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
              >
                阅读原文 ↗
              </a>
            )}
          </div>
        </div>
      </div>
    </article>
  );
}
