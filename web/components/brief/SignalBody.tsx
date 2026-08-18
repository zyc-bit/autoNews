"use client";

// 原地展开区的内容体（B3「点标题就地长出全文」的那一段）。
// 头版头条与长河条目共用同一个组件，保证「展开后看到的东西」两处完全一致；
// 差别只在栏宽，由外层容器决定。
//
// 顺序刻意与原型一致：原题/byline → 四维评分 → 核心要点 → 深度解读 →
// 入选理由/风险 → 溯源 → 操作行 → 评论。评分与要点排在正文前面，是为了让
// 「值不值得读完」这个判断先于阅读发生。

import { useState } from "react";
import type { ItemView } from "@/lib/brief/types";
import { formatDateTime } from "@/lib/shared/format";
import { getTitleDisplay } from "@/lib/brief/title";
import { getTopicLabel } from "@/lib/brief/topics";
import { safeHttpUrl } from "@/lib/shared/url";
import { useUser } from "@/lib/auth/user";
import Markdown from "../ui/Markdown";
import DataError from "../ui/DataError";
import CommentsSection from "./CommentsSection";

/** 小节标题 kicker（设计规范 §2.3）。 */
const LABEL = "text-[11px] font-medium uppercase tracking-[0.14em] text-ink-3";

/** 分数色阶（设计规范 §2.1）：≥0.65 success；0.45–0.65 brand；<0.45 ink-3。 */
function scoreTones(score: number): { text: string; bar: string } {
  if (score >= 0.65) return { text: "text-success", bar: "bg-success" };
  if (score >= 0.45) return { text: "text-brand-ink", bar: "bg-brand" };
  return { text: "text-ink-3", bar: "bg-ink-3" };
}

/** DOI / arXiv 徽章：能拼出安全 http(s) 链接时可点。 */
function MetaChip({ label, href }: { label: string; href: string | null }) {
  const cls = "rounded-md border border-line bg-surface-2/60 px-1.5 py-0.5 font-data text-[10px] text-ink-2";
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

function BodySkeleton() {
  return (
    <div role="status" aria-label="正文加载中" className="mt-4">
      <div className="animate-shimmer space-y-2.5" aria-hidden="true">
        <div className="h-3.5 w-full rounded bg-surface-2" />
        <div className="h-3.5 w-full rounded bg-surface-2" />
        <div className="h-3.5 w-11/12 rounded bg-surface-2" />
        <div className="h-3.5 w-3/5 rounded bg-surface-2" />
      </div>
    </div>
  );
}

export default function SignalBody({
  item,
  loading = false,
  error,
  onRetry,
  onCollapse,
  hideScores = false,
}: {
  item: ItemView;
  loading?: boolean;
  error?: string | null;
  onRetry?: () => void;
  onCollapse?: () => void;
  /** 头版头条的四维评级已经在右栏展示过，展开区里不再重复一遍。 */
  hideScores?: boolean;
}) {
  const { favorites, toggleFavorite, trackClick } = useUser();
  const [commentsOpen, setCommentsOpen] = useState(item.comment_count > 0);

  const title = getTitleDisplay(item);
  const starred = favorites.has(item.id);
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
  const riskFlags = (item.risk_flags ?? []).filter((flag) => flag.trim().length > 0);
  const keyPoints = (item.key_points ?? []).filter((point) => point.trim().length > 0);
  const authors = item.authors ?? [];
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

  const originalUrl = safeHttpUrl(item.url);
  const doiUrl = item.doi ? safeHttpUrl(`https://doi.org/${item.doi.trim()}`) : null;
  const arxivUrl = item.arxiv_id ? safeHttpUrl(`https://arxiv.org/abs/${item.arxiv_id.trim()}`) : null;
  const body = item.body_zh;

  return (
    <div className="mt-4 border-t border-line pt-4">
      {/* 原题 + byline：先把「这到底是哪篇东西」交代清楚 */}
      {title.original && (
        <p className="text-[12.5px] leading-[1.5] text-ink-3">{title.original}</p>
      )}
      <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1.5 text-[12px] text-ink-3">
        {item.source && <span className="font-semibold text-ink-2">{item.source}</span>}
        {authors.length > 0 && (
          <span>
            · {authors.slice(0, 6).join("、")}
            {authors.length > 6 ? ` 等 ${authors.length} 人` : ""}
          </span>
        )}
        {item.published_at && <span>· {formatDateTime(item.published_at)} 收录</span>}
        {item.doi && <MetaChip label={`DOI ${item.doi}`} href={doiUrl} />}
        {item.arxiv_id && <MetaChip label={`arXiv ${item.arxiv_id}`} href={arxivUrl} />}
        {topics.map((topic) => (
          <span key={topic} className="rounded-chip bg-surface-2 px-2 py-0.5 text-[11px] text-ink-2">
            #{topic}
          </span>
        ))}
      </div>

      {error && (
        <div className="mt-4">
          <DataError message={error} onRetry={onRetry} compact />
        </div>
      )}

      {!hideScores && scoreDims.length > 0 && (
        <div className="mt-4 grid grid-cols-2 gap-x-5 gap-y-3 sm:grid-cols-4">
          {scoreDims.map((dim) => (
            <div key={dim.label}>
              <div className="flex items-baseline justify-between gap-2">
                <span className="text-[11.5px] text-ink-3">{dim.label}</span>
                <span className={`font-data text-[11.5px] font-semibold ${scoreTones(dim.value).text}`}>
                  {dim.value.toFixed(2)}
                </span>
              </div>
              <div className="mt-1 h-1 overflow-hidden rounded-full bg-surface-2">
                <div
                  className={`h-full rounded-full ${scoreTones(dim.value).bar}`}
                  style={{ width: `${Math.min(100, Math.max(0, dim.value * 100))}%` }}
                />
              </div>
            </div>
          ))}
        </div>
      )}

      {keyPoints.length > 0 && (
        <section className="mt-5">
          <h3 className={LABEL}>核心要点</h3>
          <ul className="mt-2 space-y-2">
            {keyPoints.map((point, i) => (
              <li key={i} className="flex items-baseline gap-2.5 text-[13.5px] leading-[1.65] text-ink">
                <span aria-hidden="true" className="shrink-0 font-data text-[11px] font-bold text-brand">
                  {i + 1}
                </span>
                <span>{point}</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {/* 摘要由折叠态那一行负责展示（展开后它会自动放开行数限制），这里只放深度解读，
          两处不重复同一段文字。 */}
      <section className="mt-5">
        {body ? (
          <>
            <h3 className={LABEL}>深度解读</h3>
            <div className="mt-2">
              <Markdown compact>{body}</Markdown>
            </div>
          </>
        ) : loading ? (
          <BodySkeleton />
        ) : (
          <p className="text-[12.5px] text-ink-3">
            这条暂无深度解读（未通过生成或事实核查），以上为摘要与评分。
          </p>
        )}
      </section>

      {reasons.length > 0 && (
        <section className="mt-5 border-l-2 border-line-2 pl-3.5">
          <h3 className={LABEL}>入选理由</h3>
          <ul className="mt-1.5 list-disc space-y-1 pl-4 text-[12px] leading-[1.7] text-ink-3 marker:text-ink-3">
            {reasons.map((reason, i) => (
              <li key={i}>{reason}</li>
            ))}
          </ul>
        </section>
      )}

      {riskFlags.length > 0 && (
        <section className="mt-4 border-l-2 border-danger/40 pl-3.5">
          <h3 className="text-[11px] font-medium uppercase tracking-[0.14em] text-danger/80">风险提示</h3>
          <ul className="mt-1.5 list-disc space-y-1 pl-4 text-[12px] leading-[1.7] text-ink-2 marker:text-danger">
            {riskFlags.map((flag, i) => (
              <li key={i}>{flag}</li>
            ))}
          </ul>
        </section>
      )}

      {evidence.length > 0 && (
        <section className="mt-5">
          <h3 className={LABEL}>溯源</h3>
          <ul className="mt-1.5 space-y-1">
            {evidence.map((url, i) => (
              <li key={url} className="flex items-baseline gap-2 text-[12.5px]">
                <span className="shrink-0 font-data text-[11px] text-ink-3">[{i + 1}]</span>
                <a
                  href={url}
                  target="_blank"
                  rel="noreferrer"
                  className="break-all text-brand-ink underline decoration-line-2 underline-offset-4 transition-colors duration-150 hover:decoration-brand"
                >
                  {url}
                </a>
              </li>
            ))}
          </ul>
        </section>
      )}

      {/* 操作行：收藏 / 收起 / 原文。收起放在这里，读完就能原地关掉继续往下。 */}
      <div className="mt-5 flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={() => toggleFavorite(item.id)}
          aria-pressed={starred}
          className={`inline-flex h-8 items-center rounded-lg border px-2.5 text-xs transition-colors duration-150 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand ${
            starred
              ? "border-gold/40 bg-gold/10 text-gold"
              : "border-line text-ink-2 hover:border-gold/40 hover:text-gold"
          }`}
        >
          {starred ? "★ 已收藏" : "☆ 收藏"}
        </button>
        {!commentsOpen && (
          <button
            type="button"
            onClick={() => setCommentsOpen(true)}
            className="inline-flex h-8 items-center rounded-lg border border-line px-2.5 text-xs text-ink-2 transition-colors duration-150 hover:border-brand/50 hover:text-brand-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
          >
            写下第一条评论
          </button>
        )}
        <span className="flex-1" />
        {onCollapse && (
          <button
            type="button"
            onClick={onCollapse}
            className="inline-flex h-8 items-center rounded-lg border border-line px-2.5 text-xs text-ink-2 transition-colors duration-150 hover:border-brand/50 hover:text-brand-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
          >
            收起 ↑
          </button>
        )}
        {originalUrl && (
          <a
            href={originalUrl}
            target="_blank"
            rel="noreferrer"
            onClick={() => trackClick(item.id)}
            className="inline-flex h-8 items-center rounded-lg bg-brand px-3.5 text-xs font-medium text-canvas transition-all duration-150 hover:bg-brand-ink hover:glow-brand focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
          >
            查看原文 ↗
          </a>
        )}
      </div>

      {commentsOpen && (
        <div className="mt-6 border-t border-line pt-5">
          <CommentsSection itemId={item.id} />
        </div>
      )}
    </div>
  );
}
