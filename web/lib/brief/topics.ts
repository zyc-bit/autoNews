/** 与 config/topics.yaml 同步；前端静态导出无法在运行时读取服务端 YAML。 */
export const TOPICS = [
  { id: "ai4s", label: "AI for Science" },
  { id: "agi", label: "AGI 与智能体" },
  { id: "scientific_discovery", label: "自动化科学发现" },
  { id: "earth_system_model", label: "地球系统模型（ESM）" },
  { id: "ai_hpc_convergence", label: "AI 与 HPC 融合" },
  { id: "frontier_labs", label: "前沿实验室与产业" },
  { id: "quantum_computing", label: "量子计算" },
  { id: "world_model", label: "世界模型" },
] as const;

export type TopicId = (typeof TOPICS)[number]["id"];

const TOPIC_LABELS: Readonly<Record<string, string>> = Object.fromEntries(
  TOPICS.map(({ id, label }) => [id, label]),
);

/** 只展示当前仍在配置中的领域，避免已下线主题从历史数据回流。 */
export function getTopicLabel(topicId: string): string | undefined {
  return TOPIC_LABELS[topicId];
}
