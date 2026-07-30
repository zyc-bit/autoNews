"use client";

// 配置分区：这台机器现在按什么参数在跑，以及磁盘上的东西还在不在。
//
// 隐私/安全口径（与后端 admin._config_payload 一致）：凭据类只下发「是否已配置」
// 的布尔值，任何 key/token/URL/密码的值都不会出现在这里。所以这一栏可以放心
// 摊开展示，不需要像旧版那样默认折叠。

import type { AdminConfig, AdminSite } from "@/lib/adminApi";
import { formatDateTime, relativeTime } from "@/lib/format";
import {
  Panel,
  SectionTitle,
  StatTile,
  StatusBadge,
  TableScroll,
  Td,
  Th,
  compactNumber,
  formatBytes,
  formatPercent,
} from "./Primitives";

/** 凭据键 → 中文标签。没列到的键回落到原键名，这样后端加了新键也不会消失。 */
const CONFIGURED_LABELS: Record<string, string> = {
  openaiKey: "OpenAI Key",
  openaiBaseUrl: "OpenAI Base URL",
  braveKey: "Brave 检索",
  openaiWebSearchKey: "OpenAI 检索",
  semanticScholarKey: "Semantic Scholar",
  httpProxy: "HTTP 代理",
  contactEmail: "联系邮箱",
  larkBase: "飞书 Base",
  larkWiki: "飞书 Wiki",
};

/** 个人版配额键 → 中文标签。 */
const PERSONAL_LABELS: Record<string, string> = {
  dailyLimit: "每日条数上限",
  candidateLookbackHours: "候选回溯小时",
  coreSlots: "全员核心位",
  explicitSlots: "显式订阅位",
  exploreSlots: "探索位",
  sourcesPerUser: "每人订阅源上限",
  queriesPerUser: "每人检索上限",
  queryLimit: "单次检索条数",
  queryConcurrency: "检索并发",
  globalSourceLimit: "全局源抓取上限",
  globalQueryLimit: "全局检索上限",
  globalAnalysisLimit: "全局分析上限",
};

export default function ConfigTab({
  config,
  site,
}: {
  config: AdminConfig;
  site: AdminSite;
}) {
  const files = [
    { key: "database", label: "业务库", state: site.database, required: true },
    { key: "wal", label: "SQLite WAL", state: site.databaseWal, required: false },
    { key: "static", label: "前端产物", state: site.staticBuild, required: true },
  ];

  return (
    <div className="space-y-4">
      <Panel className="card-holo">
        <SectionTitle
          kicker="Model & Pipeline"
          title="模型与管线参数"
          aside={
            <span className="font-data text-[11px] text-ink-3">
              来自 .env，重启 web 服务后生效
            </span>
          }
        />
        <div className="mt-4 grid grid-cols-2 gap-2.5 sm:grid-cols-3 xl:grid-cols-6">
          <StatTile label="模型" value={config.openaiModel} tone="brand" />
          <StatTile label="推理强度" value={config.agentReasoningEffort ?? "默认"} />
          <StatTile
            label="并发 / 初筛上限"
            value={`${config.agentConcurrency} / ${config.triageCap}`}
          />
          <StatTile label="单次最大 token" value={compactNumber(config.agentMaxTokens)} />
          <StatTile label="arXiv 比例上限" value={formatPercent(config.maxArxivRatio)} />
          <StatTile label="全站探索位" value={String(config.webExploreSlots)} />
        </div>
        <p className="mt-4 font-data text-[10px] leading-relaxed text-ink-3">
          general_search_provider = {config.generalSearchProvider} ·
          env_permission_policy = {config.envPermissionPolicy} · lark_timezone ={" "}
          {config.larkTimezone}
        </p>
      </Panel>

      <div className="grid gap-4 xl:grid-cols-2">
        <Panel>
          <SectionTitle
            kicker="Personal Quotas"
            title="个人版配额"
            aside={
              <span className="font-data text-[11px] text-ink-3">
                {Object.keys(config.personal).length} 项
              </span>
            }
          />
          <dl className="mt-4 grid gap-x-6 gap-y-1 sm:grid-cols-2">
            {Object.entries(config.personal).map(([key, value]) => (
              <div key={key} className="flex items-baseline justify-between gap-2">
                <dt className="truncate text-[11px] text-ink-3" title={key}>
                  {PERSONAL_LABELS[key] ?? key}
                </dt>
                <dd className="shrink-0 font-data text-[12px] tabular-nums text-ink-2">
                  {value}
                </dd>
              </div>
            ))}
          </dl>
        </Panel>

        <Panel>
          <SectionTitle
            kicker="Credentials"
            title="凭据与集成"
            aside={
              <span className="font-data text-[11px] text-ink-3">
                只显示是否已配置
              </span>
            }
          />
          <ul className="mt-4 flex flex-wrap gap-1.5">
            {Object.entries(config.configured).map(([key, value]) => (
              <li key={key}>
                <StatusBadge tone={value ? "success" : "neutral"}>
                  {CONFIGURED_LABELS[key] ?? key}
                </StatusBadge>
              </li>
            ))}
          </ul>
          <p className="mt-4 text-[11px] leading-relaxed text-ink-3">
            面板不下发任何 key / token / URL / 密码的值——上面每一项只是一个布尔量。
            未配置（灰色）不一定是问题：飞书同步、代理、第三方检索都是可选的。
          </p>
        </Panel>
      </div>

      <Panel>
        <SectionTitle
          kicker="Artifacts"
          title="磁盘产物"
          aside={
            <span className="font-data text-[11px] text-ink-3">
              服务器时间 {formatDateTime(site.serverTime)}
            </span>
          }
        />
        <TableScroll>
          <thead>
            <tr>
              <Th>产物</Th>
              <Th>状态</Th>
              <Th numeric>体积</Th>
              <Th>最后修改</Th>
              <Th>路径</Th>
            </tr>
          </thead>
          <tbody>
            {files.map((file) => (
              <tr key={file.key}>
                <Td>{file.label}</Td>
                <Td>
                  {file.state.present ? (
                    <StatusBadge tone="success">存在</StatusBadge>
                  ) : (
                    <StatusBadge tone={file.required ? "danger" : "neutral"}>
                      {file.required ? "缺失" : "无"}
                    </StatusBadge>
                  )}
                </Td>
                <Td numeric>{formatBytes(file.state.sizeBytes)}</Td>
                <Td>
                  <span className="whitespace-nowrap font-data text-[11px] tabular-nums text-ink-3">
                    {file.state.modifiedAt
                      ? `${formatDateTime(file.state.modifiedAt)} · ${relativeTime(
                          file.state.modifiedAt,
                        )}`
                      : "—"}
                  </span>
                </Td>
                <Td className="max-w-[420px]">
                  <span
                    className="block truncate font-data text-[11px] text-ink-3"
                    title={file.state.path}
                  >
                    {file.state.path}
                  </span>
                </Td>
              </tr>
            ))}
          </tbody>
        </TableScroll>
        <p className="mt-3 text-[11px] leading-relaxed text-ink-3">
          没有 WAL 文件是正常的（连接干净关闭后会被合并回主库）；前端产物缺失则说明
          <code className="font-data"> web/out </code>没构建，访客拿不到页面。
        </p>
      </Panel>
    </div>
  );
}
