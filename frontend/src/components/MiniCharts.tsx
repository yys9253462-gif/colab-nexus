// 纯轻量零依赖自绘 SVG 算力趋势图与横向对比条形图
import React, { useState } from "react";

export interface TrendPoint {
  label: string;
  value: number;
  subLabel?: string;
}

// 算力消耗折线面积趋势图（支持悬停交互浮层）
export function TrendAreaChart({
  data,
  unit = "计算单元",
  height = 190
}: {
  data: TrendPoint[];
  unit?: string;
  height?: number;
}) {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);

  if (!data || data.length === 0) {
    return (
      <div
        className="flex items-center justify-center rounded-lg border border-dashed border-nexus-border text-xs text-nexus-muted"
        style={{ height }}
      >
        暂无趋势采样数据
      </div>
    );
  }

  const width = 620;
  const padL = 44;
  const padR = 18;
  const padT = 18;
  const padB = 28;
  const chartW = width - padL - padR;
  const chartH = height - padT - padB;

  const maxVal = Math.max(...data.map((d) => d.value), 1);
  const niceMax = Math.ceil(maxVal * 1.15 * 10) / 10;

  const points = data.map((item, idx) => {
    const x =
      data.length === 1
        ? padL + chartW / 2
        : padL + (idx / (data.length - 1)) * chartW;
    const y = padT + chartH - (item.value / niceMax) * chartH;
    return { ...item, x, y };
  });

  const linePath = points
    .map((pt, i) => `${i === 0 ? "M" : "L"} ${pt.x.toFixed(1)} ${pt.y.toFixed(1)}`)
    .join(" ");

  const areaPath = `${linePath} L ${points[points.length - 1].x.toFixed(1)} ${(
    padT + chartH
  ).toFixed(1)} L ${points[0].x.toFixed(1)} ${(padT + chartH).toFixed(1)} Z`;

  const yTicks = [0, 0.25, 0.5, 0.75, 1];
  const activePoint = hoverIdx !== null ? points[hoverIdx] : null;

  return (
    <div className="relative w-full select-none">
      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="w-full overflow-visible"
        role="img"
        aria-label="算力消耗趋势图"
      >
        <defs>
          <linearGradient id="nexusAreaGrad" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#38bdf8" stopOpacity="0.35" />
            <stop offset="100%" stopColor="#6366f1" stopOpacity="0.02" />
          </linearGradient>
          <linearGradient id="nexusStrokeGrad" x1="0" y1="0" x2="1" y2="0">
            <stop offset="0%" stopColor="#38bdf8" />
            <stop offset="100%" stopColor="#818cf8" />
          </linearGradient>
        </defs>

        {/* 水平参考网格线与纵轴刻度 */}
        {yTicks.map((ratio) => {
          const y = padT + chartH * (1 - ratio);
          const val = (niceMax * ratio).toFixed(1);
          return (
            <g key={ratio}>
              <line
                x1={padL}
                y1={y}
                x2={width - padR}
                y2={y}
                stroke="currentColor"
                strokeOpacity="0.09"
                strokeDasharray="3 4"
              />
              <text
                x={padL - 8}
                y={y + 3.5}
                textAnchor="end"
                className="fill-nexus-muted font-mono text-[10px]"
              >
                {val}
              </text>
            </g>
          );
        })}

        {/* 渐变面积填充与主折线 */}
        <path d={areaPath} fill="url(#nexusAreaGrad)" />
        <path
          d={linePath}
          fill="none"
          stroke="url(#nexusStrokeGrad)"
          strokeWidth="2.4"
          strokeLinecap="round"
          strokeLinejoin="round"
        />

        {/* 悬停垂线 */}
        {activePoint && (
          <line
            x1={activePoint.x}
            y1={padT}
            x2={activePoint.x}
            y2={padT + chartH}
            stroke="#38bdf8"
            strokeOpacity="0.45"
            strokeDasharray="3 3"
          />
        )}

        {/* 数据节点与透明交互热区 */}
        {points.map((pt, idx) => {
          const showLabel =
            data.length <= 8 ||
            idx === 0 ||
            idx === data.length - 1 ||
            idx % Math.ceil(data.length / 6) === 0;
          const isHovered = hoverIdx === idx;
          return (
            <g key={`${pt.label}-${idx}`}>
              <circle
                cx={pt.x}
                cy={pt.y}
                r={isHovered ? 5 : 3}
                className="fill-sky-400 stroke-nexus-card transition-all"
                strokeWidth="2"
              />
              <rect
                x={pt.x - 16}
                y={padT}
                width={32}
                height={chartH}
                fill="transparent"
                onMouseEnter={() => setHoverIdx(idx)}
                onMouseLeave={() => setHoverIdx(null)}
              />
              {showLabel && (
                <text
                  x={pt.x}
                  y={height - 7}
                  textAnchor="middle"
                  className="fill-nexus-muted font-mono text-[10px]"
                >
                  {pt.label.slice(-5)}
                </text>
              )}
            </g>
          );
        })}
      </svg>

      {activePoint && (
        <div className="pointer-events-none absolute right-2 top-1 rounded-lg border border-sky-500/35 bg-nexus-surface/95 px-2.5 py-1.5 text-xs shadow-lg backdrop-blur">
          <div className="font-mono text-[11px] text-nexus-muted">
            {activePoint.label}
          </div>
          <div className="font-semibold text-sky-400 num-tabular">
            {activePoint.value.toFixed(2)} {unit}
          </div>
          {activePoint.subLabel && (
            <div className="text-[11px] text-nexus-secondary">
              {activePoint.subLabel}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export interface BarDatum {
  label: string;
  value: number;
  maxValue?: number;
  detail?: string;
  accent?: "sky" | "indigo" | "emerald" | "amber" | "rose";
}

// 精简横向分布条形图（适配显存占用、按账号/显卡档位消耗）
export function HorizontalBarChart({
  items,
  unit = "",
  emptyText = "暂无分布统计数据"
}: {
  items: BarDatum[];
  unit?: string;
  emptyText?: string;
}) {
  if (!items || items.length === 0) {
    return (
      <div className="flex h-36 items-center justify-center rounded-lg border border-dashed border-nexus-border text-xs text-nexus-muted">
        {emptyText}
      </div>
    );
  }

  const globalMax = Math.max(...items.map((i) => i.maxValue ?? i.value), 1);

  const gradMap: Record<string, string> = {
    sky: "from-sky-500 to-cyan-400",
    indigo: "from-indigo-500 to-violet-400",
    emerald: "from-emerald-500 to-teal-400",
    amber: "from-amber-500 to-orange-400",
    rose: "from-rose-500 to-pink-500"
  };

  return (
    <div className="space-y-3">
      {items.map((item, idx) => {
        const denom = item.maxValue ?? globalMax;
        const pct = Math.min(100, Math.max(2, (item.value / (denom || 1)) * 100));
        const gradient = gradMap[item.accent ?? "sky"];
        return (
          <div key={`${item.label}-${idx}`} className="space-y-1">
            <div className="flex items-center justify-between gap-2 text-xs">
              <span className="truncate font-medium text-nexus-text">
                {item.label}
              </span>
              <span className="shrink-0 font-mono text-nexus-secondary num-tabular">
                {item.detail ?? `${item.value.toFixed(1)} ${unit}`}
              </span>
            </div>
            <div className="h-2.5 w-full overflow-hidden rounded-full bg-nexus-elevated">
              <div
                className={`h-full rounded-full bg-gradient-to-r ${gradient} transition-all duration-300`}
                style={{ width: `${pct}%` }}
              />
            </div>
          </div>
        );
      })}
    </div>
  );
}
