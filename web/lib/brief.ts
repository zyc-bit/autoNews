// 每日速递（runs.summary_markdown）的前端呈现工具。
// markdown 由后端 render.py 模板生成：旧数据是英文骨架（AutoNews Frontier Brief /
// Executive Picks / Deep Dive），新数据为中文。这里统一清洗成适合阅读区的「速递摘要」：
//   * 去掉 h1 与生成时间等头部元信息（阅读区有自己的头部）
//   * 去掉每条 pick 的深度解读全文——与条目详情完全重复，是把版面撑爆的元凶
//   * 去掉入选理由/证据/风险 debug 块与结尾的方法说明、运行元数据
//   * 英文标签本地化（兼容历史数据）

import { localizeTitleFallback } from "./title";

export const BRIEF_ID = "__brief__";

const DEEP_DIVE_RE = /^#{2,6}\s*(Deep Dive|深度解读)\s*$/i;
const NEXT_PICK_RE = /^###\s+\d+[.、]/;
const TAIL_RE = /^##\s+(Method|Run Metadata|方法说明|运行元数据)\s*$/i;
const HEADER_META_RE = /^(Generated|Window|Mode|生成时间|数据窗口|模式)[:：]/;
const ITEM_BLOCK_RE = /^(Why selected|Evidence|Risks\s*\/\s*caveats|入选理由|证据链接|风险提示)[:：]\s*$/i;

/** 提取每条 pick 的标题（入口卡预览用）。 */
export function briefPicks(md: string): string[] {
  return [...md.matchAll(/^###\s+\d+[.、]\s*\[([^\]]+)\]/gm)].map((m) =>
    localizeTitleFallback(m[1]),
  );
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
    if (!seenSection) {
      if (/^##\s/.test(line)) {
        seenSection = true;
      } else {
        if (!emittedAny && /^#\s/.test(line)) continue; // 首个 h1
        if (HEADER_META_RE.test(line)) continue;
      }
    }
    const heading = line.match(/^(###\s+\d+[.、]\s*)\[([^\]]+)\]\(([^)]+)\)(.*)$/);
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
  return out.join("\n").replace(/\n{3,}/g, "\n\n").trim();
}
