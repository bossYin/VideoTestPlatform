"use client";

import { useEffect, useRef, useState } from "react";

export type ChartPoint = {
  id: string;
  t: number;
  value: number | null;
  ci?: [number, number] | null;
  revision: number;
  lines: string[];
};
export type ChartSeries = { key: string; label: string; color: string; shape: number; points: ChartPoint[] };
export type ChartMark = { no: number; t: number };

const H = 340;
const PAD = { top: 30, right: 20, bottom: 32, left: 58 };

function Marker({ shape, x, y, color }: { shape: number; x: number; y: number; color: string }) {
  const s = 5;
  const common = { fill: color, stroke: "var(--surface)", strokeWidth: 1.5 };
  if (shape === 1) return <rect x={x - s} y={y - s} width={2 * s} height={2 * s} {...common} />;
  if (shape === 2) return <path d={`M${x} ${y - 6}L${x + 6} ${y + 5}H${x - 6}Z`} {...common} />;
  if (shape === 3) return <path d={`M${x} ${y - 7}L${x + 7} ${y}L${x} ${y + 7}L${x - 7} ${y}Z`} {...common} />;
  if (shape === 4) return <path d={`M${x} ${y + 6}L${x + 6} ${y - 5}H${x - 6}Z`} {...common} />;
  return <circle cx={x} cy={y} r={s} {...common} />;
}

function ticks(max: number): number[] {
  const raw = max / 4;
  const power = 10 ** Math.floor(Math.log10(raw || 1));
  const step = [1, 2, 2.5, 5, 10].map((n) => n * power).find((n) => n >= raw) || raw || 1;
  return Array.from({ length: Math.floor(max / step + 1e-9) + 1 }, (_, i) => i * step);
}

function dateText(t: number, step: number): string {
  const d = new Date(t);
  const two = (n: number) => String(n).padStart(2, "0");
  const day = `${two(d.getMonth() + 1)}-${two(d.getDate())}`;
  return step < 86400000 ? `${day} ${two(d.getHours())}:${two(d.getMinutes())}` : day;
}

/** 折线图：横轴是测评时间。改题处画竖线，前后的分数不连线；竖杠是误差范围。 */
export function TrendChart({
  series,
  marks,
  format,
  max,
  showCi,
  onOpen,
}: {
  series: ChartSeries[];
  marks: ChartMark[];
  format: (v: number) => string;
  /** 纵轴固定到这个值（分数是 100）；不传按数据定。 */
  max?: number;
  showCi: boolean;
  onOpen: (id: string) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(900);
  const [active, setActive] = useState<{ x: number; y: number; title: string; lines: string[] } | null>(null);

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const observer = new ResizeObserver(() => setWidth(Math.max(320, el.clientWidth)));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const all = series.flatMap((s) => s.points).filter((p) => p.value !== null);
  if (!all.length) return <div className="empty">这些成绩里没有这一项的数据</div>;
  const first = Math.min(...all.map((p) => p.t));
  const shownMarks = marks.filter((m) => m.t > first);
  const last = Math.max(...all.map((p) => p.t), ...shownMarks.map((m) => m.t));
  const pad = Math.max((last - first) * 0.05, 3600000);
  const from = first - pad;
  const to = last + pad;
  const values = all.flatMap((p) => (p.value === null ? [] : [p.value]));
  const top = max ?? (Math.max(...values, 0) * 1.1 || 1);
  const x = (t: number) => PAD.left + ((t - from) / (to - from)) * (width - PAD.left - PAD.right);
  const y = (v: number) => H - PAD.bottom - (Math.min(v, top) / top) * (H - PAD.top - PAD.bottom);
  const count = Math.max(2, Math.floor((width - PAD.left - PAD.right) / 120));
  const times = Array.from({ length: count + 1 }, (_, i) => from + ((to - from) * i) / count);

  // 挨得太近的改题标签合并，免得叠在一起
  let start = shownMarks[0]?.no;
  const labels = shownMarks.map((m, i) => {
    const next = shownMarks[i + 1];
    if (next && x(next.t) - x(m.t) < 60) return "";
    const text = start === m.no ? `改题 ${m.no}` : `改题 ${start}~${m.no}`;
    start = next?.no;
    return text;
  });

  return (
    <div ref={box} style={{ position: "relative" }}>
      <svg width={width} height={H} role="img" aria-label="历史趋势图" onMouseLeave={() => setActive(null)}>
        {ticks(top).map((v) => (
          <g key={v}>
            <line x1={PAD.left} x2={width - PAD.right} y1={y(v)} y2={y(v)} stroke="var(--border)" />
            <text x={PAD.left - 8} y={y(v) + 4} textAnchor="end" fontSize={12} fill="var(--muted)">
              {format(v)}
            </text>
          </g>
        ))}
        {times.slice(0, -1).map((t) => (
          <text key={t} x={x(t)} y={H - 10} fontSize={12} fill="var(--muted)">
            {dateText(t, (to - from) / count)}
          </text>
        ))}
        {shownMarks.map((m, i) => (
          <g
            key={m.no}
            onMouseEnter={() =>
              setActive({
                x: x(m.t),
                y: PAD.top + 20,
                title: `第 ${m.no} 次改题`,
                lines: [new Date(m.t).toLocaleString("zh-CN"), "之后的测评用新题目，和之前的分数不能直接比"],
              })
            }
          >
            <line x1={x(m.t)} x2={x(m.t)} y1={PAD.top - 8} y2={H - PAD.bottom} stroke="var(--faint)" strokeDasharray="4 3" />
            <line x1={x(m.t)} x2={x(m.t)} y1={PAD.top} y2={H - PAD.bottom} stroke="transparent" strokeWidth={12} />
            {labels[i] ? (
              <text x={x(m.t)} y={PAD.top - 13} textAnchor="middle" fontSize={12} fill="var(--text-2)">
                {labels[i]}
              </text>
            ) : null}
          </g>
        ))}
        {series.map((s) => (
          <g key={s.key}>
            {s.points.slice(1).map((p, i) => {
              const before = s.points[i];
              if (p.value === null || before.value === null || before.revision !== p.revision) return null;
              return (
                <line key={p.id} x1={x(before.t)} y1={y(before.value)} x2={x(p.t)} y2={y(p.value)} stroke={s.color} strokeWidth={2} />
              );
            })}
            {showCi
              ? s.points.map((p) =>
                  p.ci && p.value !== null ? (
                    <path
                      key={p.id}
                      d={`M${x(p.t)} ${y(p.ci[0])}V${y(p.ci[1])}M${x(p.t) - 4} ${y(p.ci[0])}h8M${x(p.t) - 4} ${y(p.ci[1])}h8`}
                      stroke={s.color}
                      strokeWidth={1.5}
                      opacity={0.7}
                      fill="none"
                    />
                  ) : null,
                )
              : null}
          </g>
        ))}
        {series.flatMap((s) =>
          s.points.map((p) => {
            if (p.value === null) return null;
            const px = x(p.t);
            const py = y(p.value);
            const show = () => setActive({ x: px, y: py, title: s.label, lines: p.lines });
            return (
              <g
                key={s.key + p.id}
                tabIndex={0}
                role="link"
                aria-label={`${s.label} ${format(p.value)}，打开报告`}
                style={{ cursor: "pointer" }}
                onMouseEnter={show}
                onFocus={show}
                onClick={() => onOpen(p.id)}
                onKeyDown={(e) => e.key === "Enter" && onOpen(p.id)}
              >
                <circle cx={px} cy={py} r={13} fill="transparent" />
                <Marker shape={s.shape} x={px} y={py} color={s.color} />
              </g>
            );
          }),
        )}
      </svg>
      {active ? (
        <div
          role="tooltip"
          style={{
            position: "absolute",
            top: active.y + 12,
            left: Math.min(active.x + 12, Math.max(0, width - 300)),
            width: 280,
            padding: "10px 12px",
            background: "var(--surface)",
            border: "1px solid var(--border)",
            borderRadius: "var(--radius-sm)",
            boxShadow: "var(--shadow)",
            fontSize: 12,
            lineHeight: 1.6,
            pointerEvents: "none",
            zIndex: 5,
          }}
        >
          <strong>{active.title}</strong>
          {active.lines.map((line) => (
            <div key={line}>{line}</div>
          ))}
        </div>
      ) : null}
    </div>
  );
}
