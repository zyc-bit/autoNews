// 每日速递（runs.summary_markdown）的前端呈现工具。
// markdown 由后端 render.py 模板生成：旧数据是英文骨架（AutoNews Frontier Brief /
// Executive Picks / Deep Dive），新数据为中文。这里统一清洗成适合阅读区的「速递摘要」：
//   * 去掉 h1 与生成时间等头部元信息（阅读区有自己的头部）
//   * 去掉每条 pick 的深度解读全文——与条目详情完全重复，是把版面撑爆的元凶
//   * 去掉入选理由/证据/风险 debug 块与结尾的方法说明、运行元数据
//   * 英文标签本地化（兼容历史数据）

import { getTitleDisplay, localizeTitleFallback } from "./title";
import { getTopicLabel, TOPICS } from "./topics";
import type { ItemSummary } from "./types";

export const BRIEF_ID = "__brief__";

const DEEP_DIVE_RE = /^(?:#{2,6}\s*(?:Deep Dive|深度解读)|\*\*(?:Deep Dive|深度解读)\*\*)\s*$/i;
const NEXT_PICK_RE = /^(?:###\s+\d+[.、]|##\s+\*\*\d+[.、])/;
const TAIL_RE = /^##\s+(Method|Run Metadata|方法说明|运行元数据)\s*$/i;
const HEADER_META_RE = /^(Generated|Window|Mode|生成时间|数据窗口|模式)[:：]/;
const ITEM_BLOCK_RE = /^(Why selected|Evidence|Risks\s*\/\s*caveats|入选理由|证据链接|风险提示)[:：]\s*$/i;

/** 提取每条 pick 的标题（入口卡预览用）。 */
export function briefPicks(md: string): string[] {
  const standard = [...md.matchAll(/^###\s+\d+[.、]\s*\[([^\]]+)\]/gm)];
  const bold = [...md.matchAll(/^##\s+\*\*\d+[.、]\s*\[([^\]]+)\]/gm)];
  return [...standard, ...bold].map((match) => localizeTitleFallback(match[1]));
}

/** 「作者未知」对阅读没有信息量，清洗时直接丢弃这行（兼容英文源 Unknown authors 与已中文化两种形态）。 */
const UNKNOWN_AUTHORS_RE = /^-\s*(Authors:\s*Unknown authors|作者：\s*作者未知)\s*$/i;

type BriefMetadata = Record<string, unknown> | null | undefined;

export type BriefOverviewSection = {
  label: string | null;
  title: string | null;
  text: string;
  bullets: string[];
  topicId: string | null;
  itemId: string | null;
};

export type BriefOverview = {
  lead: string | null;
  points: string[];
  sections: BriefOverviewSection[];
  themes: string[];
  mode: "topic" | "ordinal" | "sentence" | "plain" | "personal";
};

type TopicCandidate = { topicId: string; label: string; aliases: string[] };
type TopicMarker = TopicCandidate & { start: number; bodyStart: number };
type StructureMarker = {
  start: number;
  bodyStart: number;
  label: string | null;
  topicId: string | null;
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function stringArray(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === "string" && item.trim().length > 0)
    : [];
}

function metadataThemes(metadata: BriefMetadata): string[] {
  if (!isRecord(metadata)) return [];
  return [...new Set(stringArray(metadata.themes).map((theme) => theme.trim()).filter(Boolean))];
}

function topicCandidates(metadata: BriefMetadata): TopicCandidate[] {
  const metadataNames = isRecord(metadata) && isRecord(metadata.topic_names) ? metadata.topic_names : null;
  return TOPICS.map((topic) => {
    const metadataLabel = metadataNames?.[topic.id];
    const label = typeof metadataLabel === "string" && metadataLabel.trim() ? metadataLabel.trim() : topic.label;
    const aliases = new Set([label, topic.label]);
    if (topic.id === "ai4s") aliases.add("AI4S");
    for (const value of [...aliases]) {
      const withoutQualifier = value.replace(/[（(][^）)]*[）)]/g, "").trim();
      if (withoutQualifier) aliases.add(withoutQualifier);
    }
    return { topicId: topic.id, label, aliases: [...aliases] };
  });
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function flexibleLabelPattern(label: string): string {
  return label
    .trim()
    .split(/\s+/)
    .map(escapeRegExp)
    .join("\\s*");
}

/** 识别「主题：」「【主题】方面，」「主题方向」等编辑器常见段首标记。 */
function findTopicMarkers(text: string, metadata: BriefMetadata): TopicMarker[] {
  const markers: TopicMarker[] = [];
  for (const candidate of topicCandidates(metadata)) {
    for (const alias of candidate.aliases) {
      const labelPattern = flexibleLabelPattern(alias);
      const pattern = new RegExp(
        `(^|[。！？；;\\n])\\s*(?:【\\s*${labelPattern}\\s*】(?:\\s*(?:方面|方向|领域))?[，,:：]?|${labelPattern}\\s*(?:：|:|方面[，,:：]?|方向[，,:：]?|领域[，,:：]?))`,
        "giu",
      );
      for (const match of text.matchAll(pattern)) {
        const boundaryLength = match[1]?.length ?? 0;
        markers.push({
          ...candidate,
          start: (match.index ?? 0) + boundaryLength,
          bodyStart: (match.index ?? 0) + match[0].length,
        });
      }
    }
  }
  const unique = new Map<number, TopicMarker>();
  for (const marker of markers.sort((a, b) => a.start - b.start || b.bodyStart - a.bodyStart)) {
    if (!unique.has(marker.start)) unique.set(marker.start, marker);
  }
  return [...unique.values()].sort((a, b) => a.start - b.start);
}

/**
 * 兼容「今日要点：【主题】…」「今日焦点集中于【主题】…」及组合标签。
 * 只有句首或短的今日导语后才认作结构标记，避免正文里的普通书名号式括注误切段。
 */
function findBracketMarkers(text: string, metadata: BriefMetadata): StructureMarker[] {
  const pattern = /【\s*([^】]{2,48})\s*】(?:\s*(?:方面|方向|领域))?[，,:：]?/gu;
  const candidates = topicCandidates(metadata);
  const normalize = (value: string) => value.replace(/\s+/g, "").toLocaleLowerCase();
  const markers: StructureMarker[] = [];
  for (const match of text.matchAll(pattern)) {
    const start = match.index ?? 0;
    const previousBoundary = Math.max(
      text.lastIndexOf("。", start - 1),
      text.lastIndexOf("！", start - 1),
      text.lastIndexOf("？", start - 1),
      text.lastIndexOf("；", start - 1),
      text.lastIndexOf("\n", start - 1),
    );
    const prefix = text.slice(previousBoundary + 1, start).trim();
    const followsShortLead =
      prefix.length <= 40 && /今日|本期|本日|要点|焦点|主线|关注|集中/.test(prefix);
    if (prefix && !followsShortLead) continue;

    const rawLabel = match[1].trim();
    const normalizedLabel = normalize(rawLabel);
    const exact = candidates.find((candidate) =>
      candidate.aliases.some((alias) => normalize(alias) === normalizedLabel),
    );
    markers.push({
      start,
      bodyStart: start + match[0].length,
      label: exact?.label ?? rawLabel,
      topicId: exact?.topicId ?? null,
    });
  }
  return markers;
}

/** 识别「AGI 与智能体方向最密集」「AI4S 与地球系统模型方面」等非方括号标题。 */
function findNamedDirectionMarkers(text: string, metadata: BriefMetadata): StructureMarker[] {
  const pattern =
    /(^|[。！？；;\n])\s*([^。！？；;\n：:，,]{2,48}?)(?:方面|方向)(?:最密集)?[，,:：]?/gu;
  const candidates = topicCandidates(metadata);
  const normalize = (value: string) => value.replace(/\s+/g, "").toLocaleLowerCase();
  const markers: StructureMarker[] = [];
  for (const match of text.matchAll(pattern)) {
    const rawLabel = match[2].trim();
    const normalizedLabel = normalize(rawLabel);
    const matchedTopics = candidates.filter((candidate) =>
      candidate.aliases.some((alias) => normalizedLabel.includes(normalize(alias))),
    );
    if (matchedTopics.length === 0) continue;
    markers.push({
      start: (match.index ?? 0) + (match[1]?.length ?? 0),
      bodyStart: (match.index ?? 0) + match[0].length,
      label: matchedTopics.length === 1 ? matchedTopics[0].label : rawLabel,
      topicId: matchedTopics.length === 1 ? matchedTopics[0].topicId : null,
    });
  }
  return markers;
}

/** 序数/承接词也视作明确主线边界，支持出现在文本开头或完整句之后。 */
function findOrdinalMarkers(text: string): StructureMarker[] {
  const pattern =
    /(^|[。！？；;\n])\s*(?:其[一二三四五六七八九十]|第[一二三四五六七八九十]|此外|同时|另外|最后)[，,:：\s]*/gu;
  return [...text.matchAll(pattern)].map((match) => ({
    start: (match.index ?? 0) + (match[1]?.length ?? 0),
    bodyStart: (match.index ?? 0) + match[0].length,
    label: null,
    topicId: null,
  }));
}

function findStructureMarkers(text: string, metadata: BriefMetadata): StructureMarker[] {
  const topicMarkers: StructureMarker[] = findTopicMarkers(text, metadata).map((marker) => ({
    start: marker.start,
    bodyStart: marker.bodyStart,
    label: marker.label,
    topicId: marker.topicId,
  }));
  const all = [
    ...topicMarkers,
    ...findBracketMarkers(text, metadata),
    ...findNamedDirectionMarkers(text, metadata),
    ...findOrdinalMarkers(text),
  ];
  const unique = new Map<number, StructureMarker>();
  for (const marker of all.sort((a, b) => {
    if (a.start !== b.start) return a.start - b.start;
    if (Boolean(a.topicId) !== Boolean(b.topicId)) return a.topicId ? -1 : 1;
    return b.bodyStart - a.bodyStart;
  })) {
    if (!unique.has(marker.start)) unique.set(marker.start, marker);
  }
  return [...unique.values()].sort((a, b) => a.start - b.start);
}

function splitClauses(text: string): string[] {
  const clauses = text
    .match(/[^；;]+(?:[；;]|$)/g)
    ?.map((part) => part.trim().replace(/[；;]$/, ""))
    .filter(Boolean) ?? [];
  return clauses.length >= 2 ? clauses : [];
}

function makeSection(
  text: string,
  options?: Partial<Pick<BriefOverviewSection, "label" | "title" | "topicId" | "itemId" | "bullets">>,
): BriefOverviewSection {
  const cleaned = text.trim();
  return {
    label: options?.label ?? null,
    title: options?.title ?? null,
    text: cleaned,
    bullets: options?.bullets ?? splitClauses(cleaned),
    topicId: options?.topicId ?? null,
    itemId: options?.itemId ?? null,
  };
}

function overviewResult(
  lead: string | null,
  sections: BriefOverviewSection[],
  themes: string[],
  mode: BriefOverview["mode"],
): BriefOverview {
  return {
    lead,
    sections,
    themes,
    mode,
    points: sections.map((section) =>
      [section.label, section.title, section.text].filter(Boolean).join("："),
    ),
  };
}

/**
 * 把编辑器的密集 brief_zh 拆成可展示的情报主线。优先使用原文里的主题标记，
 * 其次识别序数结构，最后保守按完整句切分；所有正文均来自原字符串切片，不改写事实。
 */
export function splitBriefOverview(
  briefZh: string | null | undefined,
  metadata?: BriefMetadata,
): BriefOverview {
  const text = (briefZh ?? "").trim();
  const themes = metadataThemes(metadata);
  if (!text) return overviewResult(null, [], themes, "plain");

  const markers = findStructureMarkers(text, metadata);
  const firstPrefix = markers.length > 0 ? text.slice(0, markers[0].start).trim() : "";
  const usableStructuredMarkers =
    markers.length >= 2 ||
    (markers.length === 1 && markers[0].label !== null && firstPrefix.length <= 100);
  if (usableStructuredMarkers) {
    const lead = text.slice(0, markers[0].start).trim() || null;
    const sections = markers
      .map((marker, index) =>
        makeSection(text.slice(marker.bodyStart, markers[index + 1]?.start ?? text.length), {
          label: marker.label,
          topicId: marker.topicId,
        }),
      )
      .filter((section) => section.text.length > 0);
    if (sections.length > 0) {
      return overviewResult(
        lead,
        sections,
        themes,
        markers.some((marker) => marker.label !== null) ? "topic" : "ordinal",
      );
    }
  }

  const sentences = text.match(/[^。！？\n]+(?:[。！？]+|$)/g)?.map((part) => part.trim()).filter(Boolean) ?? [];
  if (sentences.length >= 2) {
    const firstIsLead =
      sentences[0].length <= 72 && /今日|本期|本日|条目|焦点|看点|主线|领域/.test(sentences[0]);
    const sectionTexts = firstIsLead ? sentences.slice(1) : sentences;
    return overviewResult(
      firstIsLead ? sentences[0] : null,
      sectionTexts.map((part) => makeSection(part)),
      themes,
      "sentence",
    );
  }

  return overviewResult(null, [makeSection(text)], themes, "plain");
}

/** 用服务端画像排序后的条目构造个人导读；排序本身不在前端重复计算。 */
export function briefOverviewFromPicks(
  picks: ItemSummary[],
  personalizedFor: string | null,
  limit = 4,
): BriefOverview {
  const sections = picks.slice(0, limit).map((item) => {
    const title = getTitleDisplay(item).primary;
    const topicId = item.topic_ids?.[0] ?? null;
    const summary = (item.summary_zh ?? "").trim();
    const keyPointBullets = (item.key_points ?? []).map((point) => point.trim()).filter(Boolean).slice(0, 3);
    const summaryBullets =
      summary.match(/[^。！？\n]+(?:[。！？]+|$)/g)?.map((part) => part.trim()).filter(Boolean).slice(0, 3) ?? [];
    const bullets = keyPointBullets.length > 0 ? keyPointBullets : summaryBullets.length >= 2 ? summaryBullets : [];
    return makeSection(summary, {
      label: (topicId && getTopicLabel(topicId)) || item.category || null,
      title,
      topicId,
      itemId: item.id,
      bullets,
    });
  });
  const themes = [
    ...new Set(
      sections.map((section) => section.label).filter((label): label is string => Boolean(label)),
    ),
  ];
  const lead = personalizedFor
    ? `已结合 ${personalizedFor} 的兴趣画像、反馈与个人订阅源，优先呈现今天与你最相关的情报主线。`
    : null;
  return overviewResult(lead, sections, themes, "personal");
}

const OVERVIEW_SECTION_RE = /(^## 今日导读\s*\n+)([\s\S]*?)(?=\n##\s|$)/m;

function pointizeOverviewParagraph(cleaned: string): string {
  return cleaned.replace(OVERVIEW_SECTION_RE, (whole, heading: string, body: string) => {
    if (/^\s*[-*]\s/m.test(body)) return whole;
    const overview = splitBriefOverview(body);
    if (overview.sections.length < 2) return whole;
    const lead = overview.lead ? `${overview.lead}\n\n` : "";
    const points = overview.sections
      .map((section) => `- ${section.label ? `**${section.label}**：` : ""}${section.text}`)
      .join("\n");
    return `${heading}${lead}${points}`;
  });
}

function localize(line: string): string {
  return line
    .replace(/^##\s+Executive Picks\s*$/i, "## 今日精选")
    .replace(/^- Source:\s*/, "- 来源：")
    .replace(/^- Published:\s*/, "- 发表：")
    .replace(/^- Authors:\s*Unknown authors\s*$/, "- 作者：作者未知")
    .replace(/^- Authors:\s*/, "- 作者：")
    .replace(/^- Topics:\s*unclassified\s*$/, "- 主题：未分类")
    .replace(/^- Topics:\s*/, "- 主题：")
    .replace(
      /^- Score:\s*total\s+([\d.]+),\s*relevance\s+([\d.]+),\s*novelty\s+([\d.]+),\s*credibility\s+([\d.]+).*$/,
      "- 评分：总分 $1（相关 $2 · 新颖 $3 · 可信 $4）",
    )
    .replace(/^Original title:\s*/, "原题：")
    .replace(
      /^No candidate crossed the configured thresholds in this window\.$/,
      "本窗口内没有条目跨过配置的阈值。",
    );
}

export function cleanBriefMarkdown(md: string): string {
  const out: string[] = [];
  let mode: "normal" | "deep" | "block" | "tail" = "normal";
  let seenSection = false;
  let emittedAny = false;

  for (const line of md.split("\n")) {
    if (mode === "tail") continue;
    if (TAIL_RE.test(line)) {
      mode = "tail";
      continue;
    }
    if (mode === "deep") {
      if (NEXT_PICK_RE.test(line)) mode = "normal"; // 下一条 pick，落回正常处理
      else continue;
    }
    if (mode === "block") {
      if (/^\s*$/.test(line) || /^-\s/.test(line)) continue;
      mode = "normal"; // 非空且非 bullet：debug 块结束，当前行按正常处理
    }
    if (DEEP_DIVE_RE.test(line)) {
      mode = "deep";
      continue;
    }
    if (ITEM_BLOCK_RE.test(line)) {
      mode = "block";
      continue;
    }
    if (UNKNOWN_AUTHORS_RE.test(line)) continue;
    if (!seenSection) {
      if (/^##\s/.test(line)) {
        seenSection = true;
      } else {
        if (!emittedAny && /^#\s/.test(line)) continue; // 首个 h1
        if (HEADER_META_RE.test(line)) continue;
      }
    }
    const heading = line.match(/^((?:###\s+|##\s+\*\*)\d+[.、]\s*)\[([^\]]+)\]\(([^)]+)\)(.*)$/);
    if (heading) {
      const [, prefix, rawTitle, url, suffix] = heading;
      const localizedTitle = localizeTitleFallback(rawTitle);
      if (localizedTitle && localizedTitle !== rawTitle) {
        out.push(`${prefix}[${localizedTitle}](${url})${suffix}`, "", `原题：${rawTitle}`);
        emittedAny = true;
        continue;
      }
    }

    const l = localize(line);
    if (l.trim()) emittedAny = true;
    out.push(l);
  }
  const joined = out.join("\n").replace(/\n{3,}/g, "\n\n").trim();
  return pointizeOverviewParagraph(joined);
}
