// 分类（栏目）的配色、取值与计数：头版、长河、展开区、左侧栏目栏共用同一套定义，
// 免得同一条信号在几个区里显示成不同颜色、或者被数进不同的桶。

import type { ItemSummary } from "./types";

/** 栏目标签的固定展示顺序；渲染时只保留实际有数据的。 */
export const CATEGORY_ORDER = ["研究", "产品", "观点", "政策", "行业", "其他", "未分类"];

export const UNCATEGORIZED = "未分类";

export function categoryOf(item: ItemSummary): string {
  return item.category ?? UNCATEGORIZED;
}

export type CategoryCount = { name: string; count: number };

/**
 * 按固定顺序统计各栏目条数，只保留实际有数据的栏目。
 * 统计样本必须是「当前已加载的整批条目」，与用户选了哪个栏目无关——
 * 否则点一下栏目，其它栏目的数字就跟着变了。
 */
export function countCategories(items: ItemSummary[]): CategoryCount[] {
  const counts = new Map<string, number>();
  for (const item of items) {
    const name = categoryOf(item);
    counts.set(name, (counts.get(name) ?? 0) + 1);
  }
  return CATEGORY_ORDER.filter((name) => counts.has(name)).map((name) => ({
    name,
    count: counts.get(name)!,
  }));
}

/** 分类中文名 → chip 配色（cat 色 12% 底 + cat 色字，设计规范 §3.2）；未知归中性色。 */
export const CATEGORY_CHIP: Readonly<Record<string, string>> = {
  研究: "bg-cat-research/12 text-cat-research",
  产品: "bg-cat-product/12 text-cat-product",
  观点: "bg-cat-opinion/12 text-cat-opinion",
  政策: "bg-cat-policy/12 text-cat-policy",
  行业: "bg-cat-industry/12 text-cat-industry",
  其他: "bg-cat-neutral/12 text-cat-neutral",
};

export const CATEGORY_CHIP_DEFAULT = "bg-cat-neutral/12 text-cat-neutral";

/** 栏目标签栏的色点：与 chip 同一套分类色，让左栏和条目上的 chip 对得上。 */
export const CATEGORY_DOT: Readonly<Record<string, string>> = {
  研究: "bg-cat-research",
  产品: "bg-cat-product",
  观点: "bg-cat-opinion",
  政策: "bg-cat-policy",
  行业: "bg-cat-industry",
  其他: "bg-cat-neutral",
  未分类: "bg-cat-neutral",
};

export function categoryDotClass(category: string): string {
  return CATEGORY_DOT[category] ?? "bg-cat-neutral";
}

export function categoryChipClass(category: string | null | undefined): string {
  return (category && CATEGORY_CHIP[category]) || CATEGORY_CHIP_DEFAULT;
}

/** 分数色阶（设计规范 §2.1）：≥0.65 success；0.45–0.65 brand；<0.45 ink-3。 */
export function scoreTones(score: number): { text: string; bar: string } {
  if (score >= 0.65) return { text: "text-success", bar: "bg-success" };
  if (score >= 0.45) return { text: "text-brand-ink", bar: "bg-brand" };
  return { text: "text-ink-3", bar: "bg-ink-3" };
}

/** 「高分」阈值：长河左侧品牌色标与头版头条大号评级的高亮都用它。 */
export const HOT_SCORE = 0.65;
