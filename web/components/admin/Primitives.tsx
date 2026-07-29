"use client";

// 管理面板的可视化基元。全部是纯 SVG / CSS，不引入图表库：内网部署没有外网，
// 且明暗两套主题都必须成立，用设计令牌比配置第三方主题更可靠。
//
// 颜色决策（已用 dataviz 的 validate_palette.js 在 light #ffffff 与 dark #0a1020
// 两个 surface 上验证，五项检查全部通过）：分类色固定为 600 级色阶
//   sky #0284c7 → amber #d97706 → violet #7c3aed → teal #0d9488 → rose #e11d48
// 顺序即相邻对，重排会改变 CVD 分离度，改动前请重跑 validator。分类色按实体
// 固定分配，不随排序/筛选变化。
//
// 单系列图一律用品牌单色（sequential），不配图例——标题已说明画的是什么。
// 由此推出的两条本文件的硬约束：
//   * 漏斗（FunnelBars）是「一个系列走过若干阶段」，所以每级同色。有序色阶会把
//     条长再编码一遍，而且 5 级品牌色阶在 light 主题下最浅一档只有 1.8:1，
//     过不了 validator 的 --ordinal 亮端对比检查。
//   * 逐日状态色带（HeatStrip）用的是保留的状态色（success/gold/danger），
//     不是分类色；且「缺日」画成空心格，身份不只压在颜色上。
//
// 小图组（small multiples）内所有格子共用品牌单色：每格自己就是一个单系列图，
// 各给一个颜色会让读者以为颜色在编码某种分组，而分组已经由标题承担了。

import { motion, useReducedMotion } from "framer-motion";
import type { ReactNode } from "react";

/** 个人版入选桶的固定配色，顺序与验证过的分类色序一致。 */
export const ORIGIN_COLORS = {
  core: "#0284c7",
  profile: "#d97706",
  source: "#7c3aed",
  interest: "#0d9488",
  explore: "#e11d48",
} as const;

export const ORIGIN_LABELS = {
  core: "全员核心",
  profile: "画像匹配",
  source: "订阅源",
  interest: "保存检索",
  explore: "探索位",
} as const;

export type OriginKey = keyof typeof ORIGIN_COLORS;
export const ORIGIN_KEYS = Object.keys(ORIGIN_COLORS) as OriginKey[];

/** 大数字紧凑化：1284 → 1,284；12900 → 12.9K。 */
export function compactNumber(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  if (Math.abs(value) < 10_000) return value.toLocaleString("zh-CN");
  if (Math.abs(value) < 1_000_000) return `${(value / 1000).toFixed(1)}K`;
  return `${(value / 1_000_000).toFixed(1)}M`;
}

export function formatBytes(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(0)} KB`;
  return `${(value / 1024 / 1024).toFixed(1)} MB`;
}

export function formatPercent(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined) return "—";
  return `${(value * 100).toFixed(digits)}%`;
}

// ---------------------------------------------------------------------------
// 区块标题
// ---------------------------------------------------------------------------

export function SectionTitle({
  kicker,
  title,
  aside,
}: {
  kicker: string;
  title: string;
  aside?: ReactNode;
}) {
  return (
    <div className="flex items-baseline justify-between gap-4">
      <div>
        <p className="font-data text-[10px] uppercase tracking-[0.18em] text-ink-3">
          {kicker}
        </p>
        <h2 className="mt-1 font-display text-[15px] font-semibold text-ink">{title}</h2>
      </div>
      {aside ? <div className="shrink-0 text-right">{aside}</div> : null}
    </div>
  );
}

/** 面板统一的卡片外壳，沿用 /profile 的卡片语言。 */
export function Panel({
  children,
  className = "",
}: {
  children: ReactNode;
  className?: string;
}) {
  return (
    <section
      className={`rounded-card border border-line bg-surface/80 p-5 shadow-card backdrop-blur-sm ${className}`}
    >
      {children}
    </section>
  );
}

/**
 * 侧栏卡壳：比 Panel 少一档内距。300px 宽的栏里 Panel 的 20px 内距会把
 * 内容挤到只剩 260px，所以侧栏单独一套。
 */
export function RailCard({
  children,
  className = "",
}: {
  children: ReactNode;
  className?: string;
}) {
  return (
    <section
      className={`rounded-card border border-line bg-surface/80 px-3.5 py-3 shadow-card backdrop-blur-sm ${className}`}
    >
      {children}
    </section>
  );
}

/** 侧栏小标题：只有一行，kicker 与标题并排而不是上下叠，省一行高度。 */
export function RailTitle({
  title,
  aside,
}: {
  title: string;
  aside?: ReactNode;
}) {
  return (
    <div className="flex items-baseline justify-between gap-2">
      <h3 className="font-display text-[13px] font-semibold text-ink">{title}</h3>
      {aside ? <span className="shrink-0">{aside}</span> : null}
    </div>
  );
}

// ---------------------------------------------------------------------------
// 统计卡（KPI）
// ---------------------------------------------------------------------------

/**
 * 单个指标：标签 + 大数字 + 可选脚注 / 迷你趋势 / 环比。值用比例数字
 * （非 tabular-nums），因为这是独立展示的大字号数字，等宽会显得松散。
 *
 * 传 onClick 时整块变成按钮（用于从 KPI 跳到对应 tab）；不传就是静态块，
 * 不会给读屏软件多出一个无意义的可聚焦元素。
 */
export function StatTile({
  label,
  value,
  hint,
  tone = "neutral",
  sparkline,
  delta,
  onClick,
}: {
  label: string;
  value: string;
  hint?: string;
  tone?: "neutral" | "brand" | "success" | "warning" | "danger";
  /** 迷你趋势序列（左→右为时间正序），少于 2 点则不画。 */
  sparkline?: number[];
  /** 环比：与上一期的差值，正负号与语气由 goodWhen 决定。 */
  delta?: StatDelta;
  onClick?: () => void;
}) {
  const toneClass = {
    neutral: "text-ink",
    brand: "text-brand-ink",
    success: "text-success",
    warning: "text-gold",
    danger: "text-danger",
  }[tone];
  const shell =
    "block w-full rounded-lg border border-line-2/60 bg-surface-2/40 px-4 py-3 text-left";

  const body = (
    <>
      <p className="truncate text-[11px] text-ink-3" title={label}>
        {label}
      </p>
      <div className="mt-1.5 flex items-end justify-between gap-2">
        <p className={`font-display text-2xl font-semibold leading-none ${toneClass}`}>
          {value}
        </p>
        {sparkline && sparkline.length > 1 ? <Sparkline data={sparkline} /> : null}
      </div>
      {delta || hint ? (
        <p className="mt-1.5 flex items-baseline gap-1.5 text-[11px] text-ink-3">
          {delta ? <DeltaChip delta={delta} /> : null}
          {hint ? (
            <span className="min-w-0 truncate" title={hint}>
              {hint}
            </span>
          ) : null}
        </p>
      ) : null}
    </>
  );

  if (!onClick) return <div className={shell}>{body}</div>;
  return (
    <button
      type="button"
      onClick={onClick}
      className={`${shell} transition-colors duration-150 hover:border-brand/50 hover:bg-surface-2/70 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand`}
    >
      {body}
    </button>
  );
}

/** 环比：`goodWhen` 决定「涨」是好事还是坏事，颜色只跟好坏走，不跟正负走。 */
export type StatDelta = {
  value: number;
  /** 差值的口径，例如「较上一期」。 */
  label: string;
  goodWhen?: "up" | "down" | "neutral";
  /** 差值本身的格式化（默认整数带符号）。 */
  format?: (value: number) => string;
};

function DeltaChip({ delta }: { delta: StatDelta }) {
  const { value, label, goodWhen = "up", format } = delta;
  const glyph = value > 0 ? "↑" : value < 0 ? "↓" : "±";
  const magnitude = format
    ? format(Math.abs(value))
    : Math.abs(value).toLocaleString("zh-CN");
  const good =
    goodWhen === "neutral" || value === 0
      ? null
      : (goodWhen === "up") === value > 0;
  const toneClass =
    good === null ? "text-ink-3" : good ? "text-success" : "text-danger";
  return (
    <span className={`shrink-0 font-data ${toneClass}`} title={label}>
      <span aria-hidden="true">{glyph}</span>
      {magnitude}
    </span>
  );
}

// ---------------------------------------------------------------------------
// 状态徽标
// ---------------------------------------------------------------------------

/**
 * 状态语义色永远配图标与文字，不靠颜色单独承载信息
 * （颜色缺失时仍可读）。
 */
export function StatusBadge({
  tone,
  children,
}: {
  tone: "success" | "warning" | "danger" | "neutral";
  children: ReactNode;
}) {
  const style = {
    success: "border-success/40 bg-success/10 text-success",
    warning: "border-gold/40 bg-gold/10 text-gold",
    danger: "border-danger/40 bg-danger/10 text-danger",
    neutral: "border-line-2/60 bg-surface-2/60 text-ink-3",
  }[tone];
  const glyph = { success: "●", warning: "▲", danger: "■", neutral: "○" }[tone];
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-chip border px-2 py-0.5 text-[11px] ${style}`}
    >
      <span aria-hidden="true" className="text-[9px] leading-none">
        {glyph}
      </span>
      {children}
    </span>
  );
}

// ---------------------------------------------------------------------------
// 迷你柱状图（单系列，small multiples 的一格）
// ---------------------------------------------------------------------------

export type ColumnDatum = {
  label: string;
  value: number;
  /** 该日无数据（缺日）：柱高为 0，并在基线下标记。 */
  missing?: boolean;
  tooltip?: string;
};

/**
 * 单系列迷你柱状图。刻意不做双轴：量级不同的指标各画一格
 * （small multiples），共享日期轴但各自独立 y 尺度，尺度写在标题旁。
 * 柱顶 4px 圆角、基线方角，柱间留 2px surface 间隙。
 */
export function MiniColumns({
  data,
  color = "var(--brand)",
  height = 56,
  maxOverride,
}: {
  data: ColumnDatum[];
  color?: string;
  height?: number;
  maxOverride?: number;
}) {
  const reduce = useReducedMotion();
  const max = Math.max(maxOverride ?? 0, ...data.map((d) => d.value), 1);
  return (
    <div className="mt-3">
      <div
        className="flex items-end gap-[2px]"
        style={{ height }}
        role="img"
        aria-label={data.map((d) => `${d.label}: ${d.value}`).join("，")}
      >
        {data.map((datum, index) => {
          const ratio = datum.value / max;
          // 有值但极小的柱保留 2px 可见高度，0 值不画柱。
          const barHeight = datum.value > 0 ? Math.max(2, ratio * height) : 0;
          return (
            <div
              key={datum.label}
              className="group relative flex flex-1 flex-col justify-end"
              style={{ height }}
              title={datum.tooltip ?? `${datum.label}：${datum.value}`}
            >
              {barHeight > 0 ? (
                <motion.div
                  className="w-full rounded-t-[4px]"
                  style={{ background: color }}
                  initial={reduce ? false : { height: 0 }}
                  animate={{ height: barHeight }}
                  transition={{
                    duration: 0.5,
                    ease: [0.16, 1, 0.3, 1],
                    delay: 0.1 + index * 0.02,
                  }}
                />
              ) : (
                <div
                  className={`w-full rounded-t-[2px] ${
                    datum.missing ? "bg-danger/25" : "bg-line-2/40"
                  }`}
                  style={{ height: 2 }}
                />
              )}
            </div>
          );
        })}
      </div>
      {/* 基线：实线 hairline，一档灰，不用虚线 */}
      <div className="mt-1 h-px w-full bg-line-2/70" />
    </div>
  );
}

/** 日期轴：只标首/中/末，避免 14 个标签互相挤压。 */
export function DateAxis({ labels }: { labels: string[] }) {
  if (labels.length === 0) return null;
  const middle = Math.floor(labels.length / 2);
  const short = (value: string) => value.slice(5);
  return (
    <div className="mt-1 flex justify-between font-data text-[10px] tabular-nums text-ink-3">
      <span>{short(labels[0])}</span>
      <span className="hidden sm:inline">{short(labels[middle])}</span>
      <span>{short(labels[labels.length - 1])}</span>
    </div>
  );
}

// ---------------------------------------------------------------------------
// 迷你趋势线（KPI 卡内嵌）
// ---------------------------------------------------------------------------

/**
 * 统计卡里的迷你趋势：线走 de-emphasis 的 ink-3，只有末点（当期）用品牌色，
 * 并带 2px surface 描环——这样在线条上方也读得清。
 *
 * 宽度自适应容器（KPI 卡在 1024px 两栏布局下只剩一百多像素，固定宽度会溢出到
 * 卡片外面）：viewBox 横向拉伸 + non-scaling-stroke 保住 2px 线宽，末点是
 * 叠在上层的 HTML 圆点，所以不会被拉成椭圆。x 方向留 3 单位内缩，末点才不会
 * 有一半露在容器外。
 *
 * 不带坐标轴、不带数值：sparkline 的职责只是「趋势形状」，具体数字由卡面上的
 * 大数字与下方的表格承担。
 */
export function Sparkline({
  data,
  height = 26,
  maxWidth = 88,
}: {
  data: number[];
  height?: number;
  maxWidth?: number;
}) {
  const reduce = useReducedMotion();
  // 全零的序列没有任何趋势可读，画出来只是一条平线加一个点，看着像渲染出错。
  // 「一直稳定在 N」（N≠0）是有信息的，所以只挡全零，不挡全平。
  if (data.length < 2 || data.every((value) => value === 0)) return null;

  const W = 100;
  const inset = 3;
  const max = Math.max(...data);
  const min = Math.min(...data);
  const span = max - min;
  const pad = 4;
  const usable = height - pad * 2;
  const x = (index: number) => inset + (index / (data.length - 1)) * (W - inset * 2);
  // 全平的序列画在正中间，而不是贴着底或顶。
  const y = (value: number) =>
    span === 0 ? height / 2 : pad + (1 - (value - min) / span) * usable;

  const line = data.map((value, index) => `${x(index)},${y(value)}`).join(" ");
  const lastIndex = data.length - 1;

  return (
    <span
      className="relative block min-w-0 flex-1"
      style={{ maxWidth, height }}
      role="img"
      aria-label={`趋势：${data.join("、")}`}
    >
      <svg
        width="100%"
        height={height}
        viewBox={`0 0 ${W} ${height}`}
        preserveAspectRatio="none"
      >
        <motion.polyline
          points={line}
          fill="none"
          stroke="var(--ink-3)"
          strokeWidth={2}
          strokeLinecap="round"
          strokeLinejoin="round"
          vectorEffect="non-scaling-stroke"
          opacity={0.55}
          initial={reduce ? false : { pathLength: 0 }}
          animate={{ pathLength: 1 }}
          transition={{ duration: 0.6, ease: [0.16, 1, 0.3, 1] }}
        />
      </svg>
      <span
        aria-hidden="true"
        className="absolute -translate-x-1/2 -translate-y-1/2 rounded-full"
        style={{
          left: `${x(lastIndex)}%`,
          top: y(data[lastIndex]),
          width: 6,
          height: 6,
          background: "var(--brand)",
          boxShadow: "0 0 0 2px var(--surface)",
        }}
      />
    </span>
  );
}

// ---------------------------------------------------------------------------
// 环形计量（径向 Meter）
// ---------------------------------------------------------------------------

/**
 * 单一比例对上限的环形读数。这是 Meter 的径向写法，不是双段饼图：轨道是填充色
 * 同色系更浅一档，填充色承载严重程度，且中心永远直接标出数值——所以数值不依赖
 * 颜色也读得出来。用在侧栏这种「一个比例要占住视觉锚点」的位置。
 */
export function Dial({
  ratio,
  tone = "brand",
  caption,
  detail,
  size = 84,
  stroke = 8,
}: {
  /** 0–1，超出会被钳住。传 null 表示无数据，画成空轨道 + 破折号。 */
  ratio: number | null;
  tone?: "brand" | "success" | "warning" | "danger";
  caption: string;
  detail?: string;
  size?: number;
  stroke?: number;
}) {
  const reduce = useReducedMotion();
  const fill = {
    brand: "var(--brand)",
    success: "var(--success)",
    warning: "var(--gold)",
    danger: "var(--danger)",
  }[tone];
  const clamped = ratio === null ? 0 : Math.max(0, Math.min(1, ratio));
  const radius = (size - stroke) / 2;
  const circumference = 2 * Math.PI * radius;

  return (
    <div className="flex items-center gap-3">
      <div className="relative shrink-0" style={{ width: size, height: size }}>
        <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} aria-hidden="true">
          <circle
            cx={size / 2}
            cy={size / 2}
            r={radius}
            fill="none"
            strokeWidth={stroke}
            style={{ stroke: `color-mix(in srgb, ${fill} 22%, var(--surface-2))` }}
          />
          {ratio === null ? null : (
            <motion.circle
              cx={size / 2}
              cy={size / 2}
              r={radius}
              fill="none"
              strokeWidth={stroke}
              strokeLinecap="round"
              strokeDasharray={circumference}
              style={{ stroke: fill }}
              transform={`rotate(-90 ${size / 2} ${size / 2})`}
              initial={reduce ? false : { strokeDashoffset: circumference }}
              animate={{ strokeDashoffset: circumference * (1 - clamped) }}
              transition={{ duration: 0.7, ease: [0.16, 1, 0.3, 1] }}
            />
          )}
        </svg>
        <span className="absolute inset-0 flex items-center justify-center font-display text-[15px] font-semibold text-ink">
          {ratio === null ? "—" : formatPercent(ratio)}
        </span>
      </div>
      <div className="min-w-0">
        <p className="text-[12px] font-medium text-ink-2">{caption}</p>
        {detail ? (
          <p className="mt-0.5 text-[11px] leading-relaxed text-ink-3">{detail}</p>
        ) : null}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// 折线趋势（带可选阈值线）
// ---------------------------------------------------------------------------

export type TrendPoint = {
  label: string;
  /** null 表示当期无数据：折线在此断开，不会假装掉到零。 */
  value: number | null;
  tooltip?: string;
};

/**
 * 单系列折线，用于「比率随时间变化」这类连续量（比率画柱子会暗示它是可累加的计数）。
 *
 * 阈值线用虚线，是本文件里唯一允许虚线的地方：网格线一律实线，虚线专门留给
 * 「这是一条目标/阈值，不是刻度」的语义。
 *
 * SVG 用 viewBox + preserveAspectRatio="none" 横向拉满容器，配合
 * vector-effect="non-scaling-stroke" 让线宽与虚线节奏不被拉伸；末点与阈值标签
 * 是叠在上面的 HTML，因此不会被同一个变换压扁。
 */
export function TrendLine({
  points,
  threshold = null,
  max: maxOverride,
  height = 56,
  color = "var(--brand)",
  formatValue = (value: number) => value.toFixed(2),
}: {
  points: TrendPoint[];
  threshold?: { value: number; label: string } | null;
  max?: number;
  height?: number;
  color?: string;
  formatValue?: (value: number) => string;
}) {
  const reduce = useReducedMotion();
  const values = points
    .map((point) => point.value)
    .filter((value): value is number => value !== null);

  if (values.length === 0) {
    return (
      <div className="mt-3" style={{ height }}>
        <div className="flex h-full items-center justify-center text-[11px] text-ink-3">
          暂无数据
        </div>
        <div className="mt-1 h-px w-full bg-line-2/70" />
      </div>
    );
  }

  const W = 100;
  const pad = 5;
  const usable = height - pad * 2;
  // 顶部留 12% 余量，免得峰值或阈值线正好贴在容器上沿。
  const max = Math.max(
    maxOverride ?? 0,
    Math.max(...values, threshold?.value ?? 0) * 1.12,
    Number.EPSILON,
  );
  const x = (index: number) =>
    points.length > 1 ? (index / (points.length - 1)) * W : W / 2;
  const y = (value: number) => pad + (1 - value / max) * usable;

  // 缺口把折线切成若干段，每段独立成一条子路径。
  const segments: { index: number; value: number }[][] = [];
  points.forEach((point, index) => {
    if (point.value === null) {
      if (segments.length && segments[segments.length - 1].length) segments.push([]);
      return;
    }
    if (!segments.length) segments.push([]);
    segments[segments.length - 1].push({ index, value: point.value });
  });
  const drawn = segments.filter((segment) => segment.length > 0);

  const lastIndex = points.reduce(
    (found, point, index) => (point.value !== null ? index : found),
    -1,
  );
  const lastValue = points[lastIndex]?.value ?? 0;
  const thresholdY = threshold ? y(threshold.value) : null;

  return (
    <div className="relative mt-3" style={{ height }}>
      <svg
        width="100%"
        height={height}
        viewBox={`0 0 ${W} ${height}`}
        preserveAspectRatio="none"
        role="img"
        aria-label={points
          .map((point) => `${point.label}: ${point.value === null ? "无数据" : formatValue(point.value)}`)
          .join("，")}
      >
        {thresholdY !== null ? (
          <line
            x1={0}
            x2={W}
            y1={thresholdY}
            y2={thresholdY}
            stroke="var(--gold)"
            strokeWidth={1}
            strokeDasharray="4 3"
            vectorEffect="non-scaling-stroke"
            opacity={0.8}
          />
        ) : null}
        {drawn.map((segment) => {
          const line = segment
            .map((entry) => `${x(entry.index)},${y(entry.value)}`)
            .join(" ");
          const areaPath =
            segment.length > 1
              ? `M ${segment
                  .map((entry) => `${x(entry.index)} ${y(entry.value)}`)
                  .join(" L ")} L ${x(segment[segment.length - 1].index)} ${height} L ${x(
                  segment[0].index,
                )} ${height} Z`
              : null;
          return (
            <g key={`segment-${segment[0].index}`}>
              {areaPath ? (
                <path d={areaPath} fill={color} opacity={0.1} />
              ) : null}
              {segment.length > 1 ? (
                <motion.polyline
                  points={line}
                  fill="none"
                  stroke={color}
                  strokeWidth={2}
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  vectorEffect="non-scaling-stroke"
                  initial={reduce ? false : { pathLength: 0 }}
                  animate={{ pathLength: 1 }}
                  transition={{ duration: 0.7, ease: [0.16, 1, 0.3, 1] }}
                />
              ) : null}
            </g>
          );
        })}
      </svg>

      {/* 逐点 hover 区：透明覆盖条，宽度远大于线本身，方便命中 */}
      <div className="absolute inset-0 flex">
        {points.map((point) => (
          <span
            key={point.label}
            className="flex-1"
            title={
              point.tooltip ??
              `${point.label}：${point.value === null ? "无数据" : formatValue(point.value)}`
            }
          />
        ))}
      </div>

      {/* 末点直接标值：折线唯一的直接标注就在这里（不给每个点标数字） */}
      {lastIndex >= 0 ? (
        <>
          <span
            aria-hidden="true"
            className="absolute -translate-x-1/2 -translate-y-1/2 rounded-full"
            style={{
              left: `${x(lastIndex)}%`,
              top: y(lastValue),
              width: 8,
              height: 8,
              background: color,
              boxShadow: "0 0 0 2px var(--surface)",
            }}
          />
          <span
            className="absolute right-0 -translate-y-1/2 rounded-chip bg-surface/85 px-1.5 font-data text-[10px] tabular-nums text-ink-2"
            style={{ top: Math.max(8, y(lastValue) - 12) }}
          >
            {formatValue(lastValue)}
          </span>
        </>
      ) : null}

      {threshold && thresholdY !== null ? (
        <span
          className="absolute left-0 font-data text-[10px] text-gold"
          style={{ top: Math.max(0, thresholdY - 13) }}
        >
          {threshold.label}
        </span>
      ) : null}
    </div>
  );
}

// ---------------------------------------------------------------------------
// 管线漏斗
// ---------------------------------------------------------------------------

export type FunnelStage = {
  key: string;
  label: string;
  /** null = 该阶段没有记录（而不是记录为 0），画成「—」并且不画条。 */
  value: number | null;
  hint?: string;
};

/**
 * 横向漏斗：每级一条，条长按最大级归一，级间标相邻转化率。
 *
 * 所有级同一个品牌色——这是一个系列走过若干阶段，不是若干个实体，用色阶会把
 * 条长再编码一遍。条高 14px（≤24px 上限），数据端 4px 圆角、基线端方角。
 */
export function FunnelBars({ stages }: { stages: FunnelStage[] }) {
  const reduce = useReducedMotion();
  const known = stages.filter((stage) => stage.value !== null);
  const max = Math.max(...known.map((stage) => stage.value ?? 0), 1);

  return (
    <ul className="mt-4 space-y-1.5">
      {stages.map((stage, index) => {
        const previous = stages
          .slice(0, index)
          .reverse()
          .find((entry) => entry.value !== null);
        const rate =
          stage.value !== null && previous?.value
            ? stage.value / previous.value
            : null;
        return (
          <li key={stage.key}>
            <div className="flex items-center gap-2.5">
              <span className="w-16 shrink-0 text-[12px] text-ink-2 sm:w-20">
                {stage.label}
              </span>
              <span className="relative flex min-w-0 flex-1 items-center">
                <span className="h-3.5 w-full overflow-hidden rounded-r-[4px] bg-surface-2/70">
                  {stage.value === null ? null : (
                    <motion.span
                      className="block h-full rounded-r-[4px]"
                      style={{ background: "var(--brand)", opacity: 0.9 }}
                      initial={reduce ? false : { width: 0 }}
                      animate={{ width: `${((stage.value ?? 0) / max) * 100}%` }}
                      transition={{
                        duration: 0.6,
                        ease: [0.16, 1, 0.3, 1],
                        delay: 0.06 * index,
                      }}
                    />
                  )}
                </span>
              </span>
              <span className="w-14 shrink-0 text-right font-data text-[12px] tabular-nums text-ink">
                {stage.value === null ? "—" : compactNumber(stage.value)}
              </span>
              <span className="w-12 shrink-0 text-right font-data text-[10px] tabular-nums text-ink-3">
                {rate === null ? "" : formatPercent(rate, rate < 0.1 ? 1 : 0)}
              </span>
            </div>
            {stage.hint ? (
              <p className="ml-[4.5rem] mt-0.5 text-[10px] text-ink-3 sm:ml-[5.5rem]">
                {stage.hint}
              </p>
            ) : null}
          </li>
        );
      })}
    </ul>
  );
}

// ---------------------------------------------------------------------------
// 逐日状态色带
// ---------------------------------------------------------------------------

export type HeatCell = {
  key: string;
  tone: "success" | "warning" | "danger" | "neutral";
  /** false 时画成空心格：让「缺日」不只靠颜色区分。 */
  filled: boolean;
  tooltip: string;
};

/**
 * 逐日状态色带：一天一格，格间 2px surface 间隙分隔（不描边）。
 * 用的是保留的状态色，配 Legend 与逐格 tooltip；缺日格是空心，
 * 所以在灰度打印或强制配色下依然分得开。
 */
export function HeatStrip({ cells, height = 14 }: { cells: HeatCell[]; height?: number }) {
  const fill = {
    success: "var(--success)",
    warning: "var(--gold)",
    danger: "var(--danger)",
    neutral: "var(--ink-3)",
  };
  return (
    <div className="mt-3 flex gap-[2px]" role="img" aria-label="逐日日报状态">
      {cells.map((cell) => (
        <span
          key={cell.key}
          className="flex-1 rounded-[3px]"
          style={{
            height,
            background: cell.filled
              ? `color-mix(in srgb, ${fill[cell.tone]} 78%, transparent)`
              : "transparent",
            border: cell.filled
              ? "none"
              : `1px solid color-mix(in srgb, ${fill[cell.tone]} 70%, transparent)`,
          }}
          title={cell.tooltip}
        />
      ))}
    </div>
  );
}

// ---------------------------------------------------------------------------
// 计量条 / 横向条形
// ---------------------------------------------------------------------------

/**
 * 单一比例对上限的计量条：填充色承载严重程度，轨道是同色系更浅一档，
 * 这样整条都能读出状态。
 *
 * 默认是固定像素宽（表格内要跟数字列对齐）；传 grow 则改成撑满剩余的 flex
 * 空间（分桶/排行这类一行一项的场景，条越长信息越多）。
 */
export function Meter({
  ratio,
  tone = "brand",
  width = 72,
  grow = false,
}: {
  ratio: number;
  tone?: "brand" | "success" | "warning" | "danger";
  width?: number;
  grow?: boolean;
}) {
  const reduce = useReducedMotion();
  const clamped = Math.max(0, Math.min(1, ratio));
  const fill = {
    brand: "var(--brand)",
    success: "var(--success)",
    warning: "var(--gold)",
    danger: "var(--danger)",
  }[tone];
  return (
    <span
      className={`overflow-hidden rounded-full bg-surface-2 ${
        grow ? "block min-w-0 flex-1" : "inline-block"
      }`}
      style={{ width: grow ? undefined : width, height: 6 }}
      aria-hidden="true"
    >
      <motion.span
        className="block h-full rounded-full"
        style={{ background: fill, opacity: 0.85 }}
        initial={reduce ? false : { width: 0 }}
        animate={{ width: `${clamped * 100}%` }}
        transition={{ duration: 0.6, ease: [0.16, 1, 0.3, 1] }}
      />
    </span>
  );
}

/**
 * 有正负的横向条形（diverging）：正向品牌色、负向警示色，中线为零点。
 * 用于主题权重。
 */
export function DivergingBar({ value, max }: { value: number; max: number }) {
  const reduce = useReducedMotion();
  const ratio = max > 0 ? Math.min(1, Math.abs(value) / max) : 0;
  const positive = value >= 0;
  return (
    <span className="relative flex h-2 flex-1 items-center" aria-hidden="true">
      <span className="absolute inset-0 flex">
        <span className="flex-1 border-r border-line-2/70" />
        <span className="flex-1" />
      </span>
      <span className="relative flex w-full">
        <span className="flex flex-1 justify-end">
          {!positive ? (
            <motion.span
              className="h-2 rounded-l-full bg-danger/80"
              initial={reduce ? false : { width: 0 }}
              animate={{ width: `${ratio * 100}%` }}
              transition={{ duration: 0.6, ease: [0.16, 1, 0.3, 1] }}
            />
          ) : null}
        </span>
        <span className="flex-1">
          {positive ? (
            <motion.span
              className="block h-2 rounded-r-full bg-gradient-brand"
              initial={reduce ? false : { width: 0 }}
              animate={{ width: `${ratio * 100}%` }}
              transition={{ duration: 0.6, ease: [0.16, 1, 0.3, 1] }}
            />
          ) : null}
        </span>
      </span>
    </span>
  );
}

// ---------------------------------------------------------------------------
// 堆叠条（部分-整体）
// ---------------------------------------------------------------------------

export type StackSegment = { key: string; label: string; value: number; color: string };

/**
 * 水平堆叠条：段之间留 2px surface 间隙来分隔（不画描边），
 * 只在宽度足够时把数值标在段内，否则交给 title 与图例，绝不裁切文字。
 */
export function StackedBar({
  segments,
  height = 10,
}: {
  segments: StackSegment[];
  height?: number;
}) {
  const total = segments.reduce((sum, segment) => sum + segment.value, 0);
  if (total <= 0) {
    return (
      <span
        className="block w-full rounded-full bg-surface-2"
        style={{ height }}
        aria-hidden="true"
      />
    );
  }
  const visible = segments.filter((segment) => segment.value > 0);
  return (
    <span
      className="flex w-full gap-[2px] overflow-hidden rounded-full"
      style={{ height }}
      role="img"
      aria-label={visible.map((s) => `${s.label} ${s.value}`).join("，")}
    >
      {visible.map((segment) => (
        <span
          key={segment.key}
          className="h-full first:rounded-l-full last:rounded-r-full"
          style={{
            width: `${(segment.value / total) * 100}%`,
            background: segment.color,
          }}
          title={`${segment.label}：${segment.value}`}
        />
      ))}
    </span>
  );
}

/** 图例：两个以上系列必须有图例，身份不能只靠颜色。 */
export function Legend({
  entries,
}: {
  entries: { key: string; label: string; color: string; value?: number }[];
}) {
  return (
    <ul className="flex flex-wrap items-center gap-x-4 gap-y-1.5">
      {entries.map((entry) => (
        <li key={entry.key} className="flex items-center gap-1.5 text-[11px] text-ink-3">
          <span
            aria-hidden="true"
            className="h-2 w-2 shrink-0 rounded-full"
            style={{ background: entry.color }}
          />
          <span>{entry.label}</span>
          {entry.value !== undefined ? (
            <span className="font-data tabular-nums text-ink-2">{entry.value}</span>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

// ---------------------------------------------------------------------------
// 带标签的横向条形（分桶 / 排行）
// ---------------------------------------------------------------------------

export type BucketItem = {
  key: string;
  label: string;
  value: number;
  hint?: string;
};

/**
 * 每一项都要读到名字的横向条形：分桶（活跃度、订阅量、Wilson 区间）与排行
 * （provider 抓取量、反复失败的信源）都用它。
 *
 * 之所以不用柱状图：这些类目名是中文短语，横排会挤成斜标签；横条一行一项，
 * 名字、条长、数值三者天然对齐。全部同色——类目已有名字，颜色不必再编码身份。
 *
 * 名字放不下时切 stacked：名字独占一行、条与数值在下一行。「Semantic Scholar ·
 * scientific_discovery」这类长名在 inline 下会被截成一排一模一样的
 * 「Semantic Scholar…」——恰好把区分身份的后缀截掉了，那就不是排行而是噪声。
 */
export function BucketBars({
  items,
  tone = "brand",
  labelClassName = "w-20",
  orientation = "inline",
  emptyText = "暂无数据",
}: {
  items: BucketItem[];
  tone?: "brand" | "success" | "warning" | "danger";
  /** inline 下左侧标签列宽（用 Tailwind 宽度类，让不同场景自己定）。 */
  labelClassName?: string;
  orientation?: "inline" | "stacked";
  emptyText?: string;
}) {
  if (items.length === 0) {
    return <p className="mt-3 text-[12px] text-ink-3">{emptyText}</p>;
  }
  const peak = Math.max(...items.map((item) => item.value), 1);

  if (orientation === "stacked") {
    return (
      <ul className="mt-3.5 space-y-2">
        {items.map((item) => (
          <li key={item.key}>
            <div className="flex items-baseline justify-between gap-2">
              <span className="min-w-0 truncate text-[12px] text-ink-2" title={item.label}>
                {item.label}
              </span>
              <span className="shrink-0 font-data text-[12px] tabular-nums text-ink-2">
                {compactNumber(item.value)}
                {item.hint ? (
                  <span className="ml-1.5 text-[10px] text-ink-3">{item.hint}</span>
                ) : null}
              </span>
            </div>
            <div className="mt-1 flex">
              <Meter ratio={item.value / peak} tone={tone} grow />
            </div>
          </li>
        ))}
      </ul>
    );
  }

  return (
    <ul className="mt-3.5 space-y-1.5">
      {items.map((item) => (
        <li key={item.key} className="flex items-center gap-2.5">
          <span
            className={`${labelClassName} shrink-0 truncate text-[12px] text-ink-2`}
            title={item.label}
          >
            {item.label}
          </span>
          <Meter ratio={item.value / peak} tone={tone} grow />
          <span className="w-12 shrink-0 text-right font-data text-[12px] tabular-nums text-ink-2">
            {compactNumber(item.value)}
          </span>
          {item.hint ? (
            <span className="w-16 shrink-0 truncate text-right font-data text-[10px] text-ink-3">
              {item.hint}
            </span>
          ) : null}
        </li>
      ))}
    </ul>
  );
}

// ---------------------------------------------------------------------------
// 表格
// ---------------------------------------------------------------------------

/** 表头单元：数字列右对齐并用等宽数字，保证纵向对齐。children 可省略（操作列表头留空）。 */
export function Th({
  children,
  numeric = false,
  className = "",
}: {
  children?: ReactNode;
  numeric?: boolean;
  className?: string;
}) {
  return (
    <th
      scope="col"
      className={`whitespace-nowrap border-b border-line-2/70 px-2.5 py-2 text-[11px] font-medium text-ink-3 ${
        numeric ? "text-right" : "text-left"
      } ${className}`}
    >
      {children}
    </th>
  );
}

export function Td({
  children,
  numeric = false,
  className = "",
}: {
  children: ReactNode;
  numeric?: boolean;
  className?: string;
}) {
  return (
    <td
      className={`border-b border-line-2/40 px-2.5 py-2 text-[12px] text-ink-2 ${
        numeric ? "text-right font-data tabular-nums" : ""
      } ${className}`}
    >
      {children}
    </td>
  );
}

/** 横向可滚动的表格容器：宽表在窄屏下滚动，而不是压缩列。 */
export function TableScroll({ children }: { children: ReactNode }) {
  return (
    <div className="signal-list-scroll mt-4 overflow-x-auto">
      <table className="w-full min-w-full border-collapse">{children}</table>
    </div>
  );
}
