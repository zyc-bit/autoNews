type TitleLike = {
  title: string;
  title_zh?: string | null;
};

const CJK_RE = /[\u3400-\u9fff\uf900-\ufaff]/;
const EXACT_TITLE_TRANSLATIONS: Record<string, string> = {
  "biological motifs for agentic control": "生物学模体用于代理式控制",
  "mentalthink: shaping thoughts in mental svg world": "MentalThink：在 Mental SVG 世界中塑造思维",
  "forethought: verifiable reasoning from neurosymbolic primitive programming":
    "Forethought：基于神经符号原语编程的可验证推理",
  "labeled-data-free meta-learning: efficient task generation using pre-trained models and unlabeled data":
    "无标注数据元学习：利用预训练模型和无标注数据高效生成任务",
  "post-generation curation of synthetic images via homogeneous-heterogeneous splitting":
    "通过同质-异质拆分筛选生成后的合成图像",
  "out-of-distribution generalization of risk aversion in language models":
    "语言模型中风险规避的分布外泛化",
  "efficient bias mitigation in t2i diffusion models using concept graphs":
    "使用概念图高效缓解文生图扩散模型偏见",
  "demonstrating generalization failures via mixtures of conditional policies":
    "通过条件策略混合展示泛化失败",
  "omnifocus: query-guided modality-balanced token compression for omni-modal large language models":
    "OmniFocus：面向全模态大语言模型的查询引导模态均衡 token 压缩",
  "an active learning framework for data-efficient, human-in-the-loop enzyme function prediction":
    "面向数据高效人在回路酶功能预测的主动学习框架",
  "oyster-ii: reinforcement learning for constructive safety alignment in large language models":
    "Oyster-II：面向大语言模型建设性安全对齐的强化学习",
  "auditing the audit: five failure modes in benchmark-validity audits":
    "审计之审计：基准有效性审计的五种失效模式",
  "internal pluralism and the limits of pairwise comparisons": "内在多元主义与成对比较的局限",
  "object-centric environment modeling for agentic tasks": "面向代理任务的以对象为中心环境建模",
  "silicon sampling via cross-survey transfer": "通过跨调查迁移进行硅采样",
  "when aggregate alignment misleads: auditing policy repair without per-state expert actions":
    "当整体对齐产生误导：在缺少逐状态专家动作时审计策略修复",
  "from mobile data to business insights: an end-to-end analytics framework for large-scale urban mobility analysis and decision support":
    "从移动数据到商业洞察：面向大规模城市出行分析与决策支持的端到端分析框架",
  "safe inference-time alignment via lagrangian reward augmentation":
    "通过拉格朗日奖励增强实现安全推理时对齐",
  "bootstrap flow-map tree sampling enables online feedback driven search":
    "Bootstrap Flow-Map Tree 采样支持在线反馈驱动搜索",
  "cofend: a cross-modal fusion end-to-end network for cold-start drug-drug interaction prediction":
    "CoFEND：用于冷启动药物相互作用预测的跨模态融合端到端网络",
  "do ecg foundation models transfer to rare cardiac diseases? evidence from brugada syndrome detection":
    "ECG 基础模型能否迁移到罕见心脏病？来自 Brugada 综合征检测的证据",
  "can model merging improve aggregation in diloco?": "模型合并能否改善 DiLoCo 中的聚合？",
  "robustness meets uncertainty: evidential adversarial training for robust selective classification":
    "鲁棒性遇上不确定性：用于鲁棒选择性分类的证据式对抗训练",
};
const GLOSSARY: Array<[RegExp, string]> = [
  [/\bOut-of-Distribution\b/gi, "分布外"],
  [/\bReinforcement Learning\b/gi, "强化学习"],
  [/\bLarge Language Models?\b/gi, "大语言模型"],
  [/\bLanguage Models?\b/gi, "语言模型"],
  [/\bFoundation Models?\b/gi, "基础模型"],
  [/\bDiffusion Models?\b/gi, "扩散模型"],
  [/\bText-to-Image\b|\bT2I\b/gi, "文生图"],
  [/\bInference-Time Alignment\b/gi, "推理时对齐"],
  [/\bSafety Alignment\b/gi, "安全对齐"],
  [/\bQuery-Guided\b/gi, "查询引导"],
  [/\bModality-Balanced\b/gi, "模态均衡"],
  [/\bToken Compression\b/gi, "token 压缩"],
  [/\bOmni-Modal\b/gi, "全模态"],
  [/\bRobust Selective Classification\b/gi, "鲁棒选择性分类"],
  [/\bRobustness\b/gi, "鲁棒性"],
  [/\bUncertainty\b/gi, "不确定性"],
  [/\bEvidential Adversarial Training\b/gi, "证据式对抗训练"],
  [/\bAdversarial Training\b/gi, "对抗训练"],
  [/\bActive Learning\b/gi, "主动学习"],
  [/\bData-Efficient\b/gi, "数据高效"],
  [/\bHuman-in-the-Loop\b/gi, "人在回路"],
  [/\bEnzyme Function Prediction\b/gi, "酶功能预测"],
  [/\bBiological Motifs\b/gi, "生物学模体"],
  [/\bAgentic Control\b/gi, "代理式控制"],
  [/\bAgentic Tasks\b/gi, "代理任务"],
  [/\bObject-Centric Environment Modeling\b/gi, "以对象为中心的环境建模"],
  [/\bInternal Pluralism\b/gi, "内在多元主义"],
  [/\bPairwise Comparisons\b/gi, "成对比较"],
  [/\bLimits\b/gi, "局限"],
  [/\bBias Mitigation\b/gi, "偏见缓解"],
  [/\bConcept Graphs\b/gi, "概念图"],
  [/\bGeneralization Failures\b/gi, "泛化失败"],
  [/\bConditional Policies\b/gi, "条件策略"],
  [/\bShaping Thoughts\b/gi, "塑造思维"],
  [/\bMental SVG World\b/gi, "Mental SVG 世界"],
  [/\bVerifiable Reasoning\b/gi, "可验证推理"],
  [/\bNeurosymbolic Primitive Programming\b/gi, "神经符号原语编程"],
  [/\bPost-Generation Curation\b/gi, "生成后筛选"],
  [/\bSynthetic Images\b/gi, "合成图像"],
  [/\bHomogeneous-Heterogeneous Splitting\b/gi, "同质-异质拆分"],
  [/\bRisk Aversion\b/gi, "风险规避"],
  [/\bLabeled-Data-Free Meta-Learning\b/gi, "无标注数据元学习"],
  [/\bPre-trained Models\b/gi, "预训练模型"],
  [/\bUnlabeled Data\b/gi, "无标注数据"],
  [/\bBootstrap Flow-Map Tree Sampling\b/gi, "Bootstrap Flow-Map Tree 采样"],
  [/\bOnline Feedback Driven Search\b/gi, "在线反馈驱动搜索"],
  [/\bCross-Modal Fusion\b/gi, "跨模态融合"],
  [/\bEnd-to-End Network\b/gi, "端到端网络"],
  [/\bCold-Start Drug-Drug Interaction Prediction\b/gi, "冷启动药物相互作用预测"],
  [/\bECG Foundation Models\b/gi, "ECG 基础模型"],
  [/\bRare Cardiac Diseases\b/gi, "罕见心脏疾病"],
  [/\bBrugada Syndrome Detection\b/gi, "Brugada 综合征检测"],
  [/\bModel Merging\b/gi, "模型合并"],
  [/\bAggregation\b/gi, "聚合"],
  [/\bSilicon Sampling\b/gi, "硅采样"],
  [/\bCross-Survey Transfer\b/gi, "跨调查迁移"],
  [/\bBenchmark-Validity Audits\b/gi, "基准有效性审计"],
  [/\bAuditing the Audit\b/gi, "审计之审计"],
  [/\bLagrangian Reward Augmentation\b/gi, "拉格朗日奖励增强"],
  [/\bEfficient\b/gi, "高效"],
  [/\bSafe\b/gi, "安全"],
];

function cleanTitle(value?: string | null): string {
  return value?.replace(/\s+/g, " ").trim() ?? "";
}

export function hasChineseTitle(value?: string | null): boolean {
  return CJK_RE.test(cleanTitle(value));
}

export function localizeTitleFallback(value: string): string {
  let title = cleanTitle(value);
  if (!title || hasChineseTitle(title)) return title;
  const exact = EXACT_TITLE_TRANSLATIONS[title.toLowerCase()];
  if (exact) return exact;

  const question = title.match(/^Can (.+?) Improve (.+?)\?$/i);
  if (question) {
    title = `${question[1]} 能否改善 ${question[2]}？`;
  }

  const evidence = title.match(/^Do (.+?) Transfer to (.+?)\?\s*Evidence from (.+)$/i);
  if (evidence) {
    title = `${evidence[1]}能否迁移到${evidence[2]}？来自${evidence[3]}的证据`;
  }

  for (const [pattern, replacement] of GLOSSARY) title = title.replace(pattern, replacement);
  return title
    .replace(/\s*:\s*/g, "：")
    .replace(/\s+via\s+/gi, "：通过")
    .replace(/\s+using\s+/gi, "：使用")
    .replace(/\s+without\s+/gi, "：无需")
    .replace(/\s+with\s+/gi, "：结合")
    .replace(/\s+for\s+/gi, "：面向")
    .replace(/\s+in\s+/gi, "：在")
    .replace(/\s+from\s+/gi, "：从")
    .replace(/\s+to\s+/gi, "到")
    .replace(/\s+towards?\s+/gi, "：迈向")
    .replace(/\s+and\s+/gi, "与")
    .replace(/\s+of\s+/gi, "的")
    .replace(/\s{2,}/g, " ")
    .replace(/\s+([：？，])/g, "$1")
    .replace(/([：？，])\s+/g, "$1")
    .trim();
}

export function getTitleDisplay(item: TitleLike): {
  primary: string;
  original?: string;
  searchText: string;
} {
  const original = cleanTitle(item.title);
  const zh = cleanTitle(item.title_zh);
  const originalIsChinese = hasChineseTitle(original);
  const zhIsDistinct = Boolean(zh && zh !== original);

  if (originalIsChinese) {
    return {
      primary: original,
      searchText: `${original} ${zh}`.trim(),
    };
  }

  if (zh) {
    return {
      primary: zh,
      original: zhIsDistinct ? original : undefined,
      searchText: `${zh} ${original}`.trim(),
    };
  }

  const localized = localizeTitleFallback(original);
  return {
    primary: localized || original,
    original: localized && localized !== original ? original : undefined,
    searchText: original,
  };
}
