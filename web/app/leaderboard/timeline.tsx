"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { api, ApiError } from "../../lib/api";
import {
  BoardRow,
  CATEGORY_LABELS,
  fmt,
  parseTime,
  referenceBadge,
  SCORE_CATEGORIES,
  solveTimeText,
  Suite,
} from "../../lib/text";
import { ChartSeries, TrendChart } from "./trend-chart";

const ALL_MODELS = "__all__";
// 相邻两色对色弱也能分开。一张图最多 7 个模型，再多就分不清了
const COLORS = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2"];

type Point = Pick<BoardRow, "score_id" | "batch_id" | "composite" | "categories" | "perf"> & {
  batch_name: string;
  tested_at: string;
  revision: number;
};
type Series = {
  key: string;
  provider_model_id: number;
  provider_name: string;
  alias: string;
  canonical_model: string;
  reference_tier: string | null;
  reasoning_effort: string;
  points: Point[];
};
type Data = {
  models: string[];
  selected: string;
  revisions: { no: number; at: string }[];
  series: Series[];
};

type Metric = { label: string; value: (p: Point) => number | null; format: (v: number) => string; score?: boolean };
const score = (v: number) => fmt(v, 1);
const METRICS: Record<string, Metric> = {
  overall: { label: "综合", value: (p) => p.composite.score, format: score, score: true },
  ...Object.fromEntries(
    SCORE_CATEGORIES.map((c) => [
      c,
      { label: CATEGORY_LABELS[c], value: (p: Point) => p.categories[c]?.score ?? null, format: score, score: true },
    ]),
  ),
  ttft: { label: "首字延迟", value: (p) => p.perf.ttft_p50_ms ?? null, format: (v) => `${fmt(v / 1000, 1)} 秒` },
  solve: { label: "每题耗时", value: (p) => p.perf.solve_p50_ms ?? null, format: (v) => solveTimeText(v) },
  // 没配单价算出来是 0，当作没有数据
  cost: { label: "每题成本", value: (p) => p.perf.cost_per_item || null, format: (v) => fmt(v, 4) },
};

const name = (s: Series) => `${s.provider_name} / ${s.alias}`;
const revisionText = (n: number) => (n ? `改题 ${n}` : "");
const time = (iso: string) => new Date(parseTime(iso)).toLocaleString("zh-CN", { hour12: false }).slice(0, -3);

export function TimelineView({
  suites,
  suiteId,
  onSuite,
  compare,
  model,
}: {
  suites: Suite[];
  suiteId: string;
  onSuite: (id: string) => void;
  /** 不同模型放在一张图里比；否则只看一个模型的各个通道。 */
  compare: boolean;
  /** 从榜单某一行点进来时先看这个模型。 */
  model: string;
}) {
  const router = useRouter();
  const [data, setData] = useState<Data | null>(null);
  const [selected, setSelected] = useState(model);
  const [picked, setPicked] = useState<string[]>([]);
  const [days, setDays] = useState(90);
  const [metric, setMetric] = useState("overall");
  const [showCi, setShowCi] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => setSelected(model), [model]);
  useEffect(() => {
    if (!suiteId) return;
    let live = true;
    const params = new URLSearchParams({ suite_id: suiteId, days: String(days) });
    params.set("canonical_model", compare ? ALL_MODELS : selected);
    api<Data>(`/api/text/leaderboard/timeline?${params}`)
      .then((d) => {
        if (!live) return;
        setData(d);
        setError("");
      })
      .catch((err) => live && setError(err instanceof ApiError ? err.message : "加载失败"));
    return () => {
      live = false;
    };
  }, [suiteId, days, selected, compare]);

  const models = useMemo(() => data?.models || [], [data]);
  const kept = picked.filter((m) => models.includes(m));
  const shownModels = kept.length ? kept : models.slice(0, COLORS.length);
  const series = (data?.series || []).filter((s) => !compare || shownModels.includes(s.canonical_model));
  const mixed = new Set(series.map((s) => s.reasoning_effort)).size > 1;
  const effort = (s: Series) => s.reasoning_effort || (mixed ? "默认强度" : "");
  const label = (s: Series) => name(s) + (effort(s) ? ` [${effort(s)}]` : "");
  const current = METRICS[metric];

  // 每个模型固定一种颜色，筛选后留下的不变色；撞色时才顺延
  const modelColor = new Map<string, string>();
  for (const m of models.filter((x) => shownModels.includes(x))) {
    let i = models.indexOf(m) % COLORS.length;
    while ([...modelColor.values()].includes(COLORS[i])) i = (i + 1) % COLORS.length;
    modelColor.set(m, COLORS[i]);
  }

  // 模型对比：颜色分模型，形状分同一模型的不同通道；单个模型：每条线一种颜色
  const chart: ChartSeries[] = series.map((s, i) => {
    const siblings = series.filter((o) => o.canonical_model === s.canonical_model);
    return {
      key: s.key,
      label: label(s),
      color: (compare && modelColor.get(s.canonical_model)) || COLORS[i % COLORS.length],
      shape: s.reference_tier ? 3 : (compare ? siblings.indexOf(s) : Math.floor(i / COLORS.length)) % 5,
      points: s.points.map((p) => ({
        id: p.batch_id,
        t: parseTime(p.tested_at),
        value: current.value(p),
        ci: metric === "overall" ? p.composite.ci : p.categories[metric]?.ci,
        revision: p.revision,
        lines: [
          `${p.batch_name} · ${time(p.tested_at)}`,
          revisionText(p.revision) && `${revisionText(p.revision)} 之后的题目`,
          `综合 ${fmt(p.composite.score, 1)}` + (p.composite.ci ? `（误差范围 ${p.composite.ci.join(" ~ ")}）` : ""),
          SCORE_CATEGORIES.map((c) => `${CATEGORY_LABELS[c]} ${fmt(p.categories[c]?.score, 1)}`).join(" · "),
          `首字 ${fmt(p.perf.ttft_p50_ms, 0, " ms")} · 每题 ${solveTimeText(p.perf.solve_p50_ms)}`,
          "点击查看报告",
        ].filter(Boolean),
      })),
    };
  });
  const rows = series
    .flatMap((s) => s.points.map((p) => ({ s, p })))
    .sort((a, b) => parseTime(b.p.tested_at) - parseTime(a.p.tested_at));

  return (
    <>
      {error ? <div className="alert alert-error">{error}</div> : null}
      <div className="card" style={{ marginBottom: 16 }}>
        <div className="form-grid" style={{ gridTemplateColumns: "repeat(3, minmax(0, 1fr))" }}>
          <div className="field" style={{ marginBottom: 0 }}>
            <label htmlFor="tl-suite">题库</label>
            <select id="tl-suite" value={suiteId} onChange={(e) => onSuite(e.target.value)}>
              {suites.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
          </div>
          {!compare ? (
            <div className="field" style={{ marginBottom: 0 }}>
              <label htmlFor="tl-model">模型</label>
              <select id="tl-model" value={selected || data?.selected || ""} onChange={(e) => setSelected(e.target.value)}>
                {models.map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
              </select>
            </div>
          ) : null}
          <div className="field" style={{ marginBottom: 0 }}>
            <label htmlFor="tl-days">时间范围</label>
            <select id="tl-days" value={days} onChange={(e) => setDays(Number(e.target.value))}>
              <option value={30}>近 30 天</option>
              <option value={90}>近 90 天</option>
              <option value={180}>近 180 天</option>
              <option value={0}>全部时间</option>
            </select>
          </div>
        </div>
        {compare && models.length ? (
          <div style={{ marginTop: 14 }}>
            <div className="field-label">模型（最多同时看 {COLORS.length} 个，不选就看最近测过的）</div>
            <div className="chip-row">
              {models.map((m) => (
                <button
                  key={m}
                  type="button"
                  aria-pressed={shownModels.includes(m)}
                  className={"chip" + (shownModels.includes(m) ? " active" : "")}
                  disabled={!shownModels.includes(m) && kept.length >= COLORS.length}
                  onClick={() => setPicked(kept.includes(m) ? kept.filter((x) => x !== m) : [...kept, m])}
                >
                  {m}
                </button>
              ))}
            </div>
          </div>
        ) : null}
        <div className="hint" style={{ marginTop: 10 }}>
          只统计完整档。
          {compare ? "一种颜色是一个模型，同一模型的不同通道用不同形状，菱形是参照通道。" : "菱形是参照通道。"}
          {mixed ? "思考强度不同的成绩分开画线。" : ""}
          {data?.revisions.length
            ? `测过之后改了 ${data.revisions.length} 次题，图上用竖线标出，前后的分数不连线。`
            : ""}
        </div>
      </div>

      {rows.length ? (
        <>
          <div className="card" style={{ marginBottom: 16 }}>
            <div className="chip-row" style={{ marginBottom: 12, alignItems: "center" }}>
              {Object.entries(METRICS).map(([key, m]) => (
                <button key={key} type="button" className={"chip" + (metric === key ? " active" : "")} onClick={() => setMetric(key)}>
                  {m.label}
                </button>
              ))}
              {current.score ? (
                <label className="checkbox" style={{ marginLeft: 8 }}>
                  <input type="checkbox" checked={showCi} onChange={(e) => setShowCi(e.target.checked)} />
                  误差范围（竖杠越长，分数越不确定）
                </label>
              ) : null}
            </div>
            <div style={{ display: "flex", flexWrap: "wrap", gap: "4px 16px", fontSize: 13 }}>
              {chart.map((s) => (
                <span key={s.key} style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                  <span style={{ width: 14, height: 3, borderRadius: 2, background: s.color }} />
                  {s.label}
                </span>
              ))}
            </div>
            <TrendChart
              series={chart}
              marks={(data?.revisions || []).map((r) => ({ no: r.no, t: parseTime(r.at) }))}
              format={current.format}
              max={current.score ? 100 : undefined}
              showCi={Boolean(current.score && showCi)}
              onOpen={(id) => router.push(`/text/${id}`)}
            />
          </div>
          <div className="card flush">
            <div className="table-wrap">
              <table className="list-table">
                <thead>
                  <tr>
                    <th>测评时间</th>
                    <th>通道</th>
                    <th className="num">综合</th>
                    {SCORE_CATEGORIES.map((c) => (
                      <th key={c} className="num">
                        {CATEGORY_LABELS[c]}
                      </th>
                    ))}
                    <th className="num">首字延迟</th>
                    <th className="num">每题耗时</th>
                    <th className="num">每题成本</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map(({ s, p }) => (
                    <tr key={p.score_id}>
                      <td>
                        <Link href={`/text/${p.batch_id}`}>{time(p.tested_at)}</Link>
                        <div className="muted" style={{ fontSize: 12 }}>
                          {p.batch_name}
                        </div>
                        {p.revision ? <span className="badge badge-warn plain">{revisionText(p.revision)}</span> : null}
                      </td>
                      <td>
                        <div style={{ fontWeight: 600 }}>{label(s)}</div>
                        <div className="muted" style={{ fontSize: 12 }}>
                          {s.canonical_model}
                          {s.reference_tier ? ` · ${referenceBadge(true, s.reference_tier)}` : ""}
                        </div>
                      </td>
                      <td className="num">{fmt(p.composite.score, 1)}</td>
                      {SCORE_CATEGORIES.map((c) => (
                        <td key={c} className="num">
                          {fmt(p.categories[c]?.score, 1)}
                        </td>
                      ))}
                      <td className="num">{fmt(p.perf.ttft_p50_ms, 0, " ms")}</td>
                      <td className="num">{solveTimeText(p.perf.solve_p50_ms)}</td>
                      <td className="num">{fmt(p.perf.cost_per_item || null, 4)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </>
      ) : data ? (
        <div className="card empty">
          <div className="empty-title">这个范围内还没有完整档成绩</div>
        </div>
      ) : (
        <div className="loading">
          <span className="spinner" />
          加载中…
        </div>
      )}
    </>
  );
}
