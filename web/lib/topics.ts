/** 与 config/topics.yaml 同步；前端静态导出无法在运行时读取服务端 YAML。 */
export const TOPICS = [
  { id: "ai4s", label: "AI for Science" },
  { id: "agi", label: "AGI 与智能体" },
  { id: "scientific_discovery", label: "自动化科学发现" },
  { id: "superintelligent_compute", label: "超智融合计算" },
  { id: "frontier_labs", label: "前沿实验室与产业" },
  { id: "quantum_computing", label: "量子计算" },
] as const;

export type TopicId = (typeof TOPICS)[number]["id"];
