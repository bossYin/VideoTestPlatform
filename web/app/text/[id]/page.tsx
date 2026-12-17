"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { api, ApiError } from "../../../lib/api";
import {
  batchStatusBadge,
  batchStatusLabel,
  Calibration,
  Channel,
  CATEGORY_LABELS,
  CODE_TYPE_LABELS,
  describePaired,
  flipPaired,
  Paired,
  SCORE_CATEGORIES,
  SVG_ERROR_LABELS,
  VERDICT_STYLE,
  DRAW_TIER,
  daysAgo,
  SvgGalleryItem,
  svgDataUrl,
  DIFFICULTY_LABELS,
  fmt,
  LEVEL_LABELS,
  lengthLabel,
  levelBadge,
  partBadge,
  pct,
  POSITION_LABELS,
  TOOL_CHECK_LABELS,
  TOOL_TYPE_LABELS,
  tokens,
  TextReport,
  tierLabel,
  TOKENIZER_LABELS,
  VERDICT_LABELS,
} from "../../../lib/text";
import { IconArrowLeft, IconStop } from "../../../components/icons";

// 进度页用轮询而不是 SSE：模型调用很快，3 秒刷新一次足够，实现也更简单
const POLL_MS = 3000;

function probeName(probeId: string): string {
  return probeId.split("/").pop() || probeId;
}

function FingerprintCell({ channel }: { channel: Channel }) {
  const fp = channel.fingerprint;
  if (!fp) return <span className="muted">-</span>;
  const parts: [string, { status: string; note: string }][] = [
    ["分词", fp.tokenizer],
    ["思考", fp.reasoning],
    ["缓存", fp.cache],
    ["模型名", fp.model_name],
  ];
  return (
    <div style={{ display: "grid", gap: 6 }}>
      {parts.map(([label, part]) => (
        <div key={label} style={{ display: "flex", gap: 8, alignItems: "baseline" }}>
          <span className="tag" style={{ flex: "none" }}>
            {label}
          </span>
          <span className={partBadge(part.status)} style={{ flex: "none" }}>
            {label === "分词" ? TOKENIZER_LABELS[part.status] || part.status : statusWord(part.status)}
          </span>
          <span className="muted" style={{ fontSize: 12 }}>
            {part.note}
          </span>
        </div>
      ))}
    </div>
  );
}

function statusWord(status: string): string {
  const map: Record<string, string> = {
    ok: "正常",
    stripped: "缺失",
    suspect: "可疑",
    different: "不同",
    skipped: "跳过",
    unknown: "无数据",
    warn: "偏高",
  };
  return map[status] || status;
}

function TokenizerTable({ channels }: { channels: Channel[] }) {
  const withData = channels.filter((c) => c.fingerprint?.tokenizer.items.length);
  if (withData.length === 0) return null;
  const probes = Array.from(
    new Set(withData.flatMap((c) => c.fingerprint!.tokenizer.items.map((i) => i.probe_id))),
  ).sort();
  return (
    <div className="card flush">
      <div style={{ padding: "18px 20px 6px" }}>
        <h2 className="section-title">分词明细</h2>
        <div className="card-desc" style={{ margin: 0 }}>
          每段固定输入上游报告的 prompt_tokens；括号里是和参照的差值
        </div>
      </div>
      <div className="table-wrap">
        <table className="list-table">
          <thead>
            <tr>
              <th>通道</th>
              {probes.map((p) => (
                <th key={p} className="num">
                  {probeName(p)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {withData.map((c) => {
              const byProbe = new Map(c.fingerprint!.tokenizer.items.map((i) => [i.probe_id, i]));
              return (
                <tr key={c.provider_model_id}>
                  <td>
                    {c.provider_name} / {c.alias}
                    {c.is_reference ? (
                      <span className="tag" style={{ marginLeft: 6 }}>
                        参照
                      </span>
                    ) : null}
                  </td>
                  {probes.map((p) => {
                    const row = byProbe.get(p);
                    if (!row)
                      return (
                        <td key={p} className="num muted">
                          -
                        </td>
                      );
                    const diff = row.diff;
                    return (
                      <td key={p} className="num">
                        {row.target ?? "-"}
                        {diff ? (
                          <span
                            style={{
                              color: "var(--danger-text)",
                              marginLeft: 4,
                            }}
                          >
                            ({diff > 0 ? "+" : ""}
                            {diff})
                          </span>
                        ) : null}
                      </td>
                    );
                  })}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function channelName(c: Channel) {
  return (
    <>
      {c.provider_name} / {c.alias}
      {c.is_reference ? (
        <span className="tag" style={{ marginLeft: 6 }}>
          参照
        </span>
      ) : null}
    </>
  );
}

// 通过率着色：越高越绿，越低越红，便于一眼看出差异
function rateStyle(rate: number | null | undefined): React.CSSProperties {
  if (rate === null || rate === undefined) return {};
  if (rate >= 0.8) return { color: "var(--success-text)", fontWeight: 600 };
  if (rate <= 0.2) return { color: "var(--danger-text)", fontWeight: 600 };
  return {};
}

const ISSUE_LABELS: [string, string][] = [
  ["error", "无法运行"],
  ["timeout", "超时"],
  ["crash", "崩溃"],
  ["no_code", "没有代码"],
];

function ScoreWithCi({ score, ci }: { score: number | null; ci?: [number, number] | null }) {
  return (
    <>
      {fmt(score, 1)}
      {ci ? (
        <div className="muted" style={{ fontSize: 11, fontWeight: 400 }} title="95% 置信区间，按题重抽样">
          {ci[0]}–{ci[1]}
        </div>
      ) : null}
    </>
  );
}

// 一格放得下的配对比较：+12 分（显著）/ −3 分（不显著）
function PairedShort({ p }: { p: Paired | null | undefined }) {
  if (!p) return <span className="muted">-</span>;
  if (p.direction === "unknown" || p.diff === null) return <span className="muted">题太少</span>;
  if (p.diff === 0 && !p.significant) return <span className="muted">无差异</span>;
  const sign = p.diff > 0 ? "+" : p.diff < 0 ? "−" : "";
  const title = p.ci ? `平均差 ${p.diff} 分，95% 区间 ${p.ci[0]} 到 ${p.ci[1]}，共 ${p.items} 道题` : undefined;
  const style: React.CSSProperties = !p.significant
    ? { color: "var(--muted)" }
    : p.direction === "lower"
      ? { color: "var(--danger-text)", fontWeight: 600 }
      : { color: "var(--success-text)", fontWeight: 600 };
  return (
    <span style={style} title={title}>
      {sign}
      {Math.abs(p.diff)} 分{p.significant ? "（显著）" : "（不显著）"}
    </span>
  );
}

function VerdictCard({ report }: { report: TextReport }) {
  const done = report.status === "done" || report.status === "partial";
  const targets = report.channels.filter((c) => !c.is_reference);
  if (!done || report.calibration || report.tier === DRAW_TIER || targets.length === 0) return null;
  return (
    <div className="card flush" style={{ marginBottom: 16 }}>
      <div style={{ padding: "18px 20px 6px" }}>
        <h2 className="section-title">真伪校验</h2>
        <div className="card-desc" style={{ margin: 0 }}>
          和同一模型的原厂基准比较：本批次带了参照就用它，否则用榜单上最新的原厂基准；都没有时和同模型其他通道交叉对比（D
          级，结论最多到「可疑」）。单类显著偏低要同时满足区间整体低于 0、平均差超过 15 分
        </div>
      </div>
      <div style={{ padding: "6px 20px 18px", display: "grid", gap: 12 }}>
        {targets.map((c) => {
          const v = c.verdict;
          const style = v ? VERDICT_STYLE[v.verdict] : null;
          const base = c.compared_with;
          const age = base?.source === "stored" ? daysAgo(base.created_at) : null;
          return (
            <div
              key={c.provider_model_id}
              style={{ border: "1px solid var(--border)", borderRadius: 10, padding: "12px 14px" }}
            >
              <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                <span style={{ fontWeight: 600 }}>{channelName(c)}</span>
                {v && style ? (
                  <span className={`badge ${style.badge} plain`}>
                    {style.icon} {v.label}
                  </span>
                ) : (
                  <span className="badge badge-pending plain">—</span>
                )}
                <span className="muted" style={{ fontSize: 13 }}>
                  {v
                    ? `参照：${v.baseline}（${v.level} 级${v.level === "D" ? "，交叉对比" : ""}）`
                    : "没有原厂基准，同模型的其他通道也不足 2 个，无从比较；不影响上榜"}
                </span>
                {base?.source === "stored" && base.batch_id ? (
                  <Link href={`/text/${base.batch_id}`} className="muted" style={{ fontSize: 13 }}>
                    基准来自{age === null ? "" : age === 0 ? "今天" : ` ${age} 天前`}的测评
                    {age !== null && age > 30 ? "（基准较旧）" : ""}
                  </Link>
                ) : null}
              </div>
              {v ? (
                <ul style={{ margin: "8px 0 0", paddingLeft: 18, fontSize: 13, lineHeight: 1.7 }}>
                  {v.evidence.map((line) => (
                    <li key={line}>{line}</li>
                  ))}
                </ul>
              ) : null}
            </div>
          );
        })}
      </div>
    </div>
  );
}

function ComparisonCard({ report }: { report: TextReport }) {
  const present = SCORE_CATEGORIES.filter((cat) => report.channels.some((c) => c[cat]));
  const [category, setCategory] = useState<string>("");
  const [pairA, setPairA] = useState<string>("");
  const [pairB, setPairB] = useState<string>("");
  if (report.calibration || present.length === 0) return null;
  const active = present.includes(category as (typeof present)[number]) ? category : present[0];
  const byKey = new Map(report.channels.map((c) => [String(c.provider_model_id), c]));
  const label = (key: string) => {
    const c = byKey.get(key);
    return c ? `${c.provider_name} / ${c.alias}` : key;
  };
  const data = report.comparison?.[active];
  const keys = data ? data.ranking.map((r) => r.key) : [];
  const a = pairA || keys[0] || "";
  const b = pairB || keys[1] || "";
  let pairText = "";
  if (data && a && b && a !== b) {
    const direct = data.pairs.find((p) => p.a === a && p.b === b);
    const reverse = data.pairs.find((p) => p.a === b && p.b === a);
    const result = direct || (reverse ? flipPaired(reverse) : null);
    pairText = result ? describePaired(result, label(a), label(b)) : "";
  }
  return (
    <div className="card flush" style={{ marginBottom: 16 }}>
      <div style={{ padding: "18px 20px 6px" }}>
        <h2 className="section-title">能力对比</h2>
        <div className="card-desc" style={{ margin: 0 }}>
          得分下方是 95% 置信区间（按题重抽样）。两个通道逐题配对比较，区间不含 0
          才算显著；和第一名差异不显著的都算第一梯队，以此类推。快速档题少，区间很宽，结论以完整档为准
        </div>
        <div className="chip-row" style={{ marginTop: 10 }}>
          {present.map((cat) => (
            <button
              key={cat}
              type="button"
              className={`chip${cat === active ? " active" : ""}`}
              onClick={() => setCategory(cat)}
            >
              {CATEGORY_LABELS[cat]}
            </button>
          ))}
        </div>
      </div>
      {!data ? (
        <div className="muted" style={{ padding: "8px 20px 18px" }}>
          批次完成后计算排名、梯队和显著性
        </div>
      ) : (
        <>
          <div className="table-wrap">
            <table className="list-table">
              <thead>
                <tr>
                  <th className="num">名次</th>
                  <th>梯队</th>
                  <th>通道</th>
                  <th className="num">得分</th>
                  <th className="num">题数</th>
                  <th>与第一名</th>
                  <th>与原厂</th>
                </tr>
              </thead>
              <tbody>
                {data.ranking.map((row) => {
                  const c = byKey.get(row.key);
                  return (
                    <tr key={row.key}>
                      <td className="num">{row.rank ?? "-"}</td>
                      <td>
                        {row.tier ? (
                          <span className={row.tier === 1 ? "badge badge-ok" : "badge badge-pending"}>
                            第 {row.tier} 梯队
                          </span>
                        ) : (
                          <span className="muted">-</span>
                        )}
                      </td>
                      <td>{c ? channelName(c) : row.key}</td>
                      <td className="num" style={{ fontSize: 16, fontWeight: 600 }}>
                        <ScoreWithCi score={row.score} ci={row.ci} />
                      </td>
                      <td className="num">{row.items}</td>
                      <td style={{ fontSize: 13 }}>
                        {row.vs_leader ? <PairedShort p={row.vs_leader} /> : <span className="muted">第一名</span>}
                      </td>
                      <td style={{ fontSize: 13 }}>
                        {c?.is_reference ? (
                          <span className="muted">参照本身</span>
                        ) : (
                          <PairedShort p={c?.vs_reference?.[active]} />
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {keys.length >= 2 ? (
            <div style={{ padding: "12px 20px 18px", display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
              <span className="muted">任选两个通道比较：</span>
              <select style={{ width: "auto" }} value={a} onChange={(e) => setPairA(e.target.value)}>
                {keys.map((k) => (
                  <option key={k} value={k}>
                    {label(k)}
                  </option>
                ))}
              </select>
              <span className="muted">对比</span>
              <select style={{ width: "auto" }} value={b} onChange={(e) => setPairB(e.target.value)}>
                {keys.map((k) => (
                  <option key={k} value={k}>
                    {label(k)}
                  </option>
                ))}
              </select>
              <span style={{ fontWeight: 500 }}>{a === b ? "请选两个不同的通道" : pairText}</span>
            </div>
          ) : null}
        </>
      )}
    </div>
  );
}

// 用 data: URL 的 <img> 显示 SVG：浏览器不会执行里面的脚本，也不加载外部资源
function SvgImage({ alt, ...props }: React.ImgHTMLAttributes<HTMLImageElement>) {
  // eslint-disable-next-line @next/next/no-img-element -- data: URL 不需要也不能走 next/image 优化
  return <img alt={alt ?? ""} {...props} />;
}

function SvgGallery({ items, channels }: { items: SvgGalleryItem[]; channels: Channel[] }) {
  const [active, setActive] = useState(0);
  const [zoom, setZoom] = useState<{ src: string; label: string } | null>(null);
  if (items.length === 0) return null;
  const item = items[Math.min(active, items.length - 1)];
  const byKey = new Map(channels.map((c) => [String(c.provider_model_id), c]));
  const multiSample = item.entries.some((e) => e.sample_idx > 0);
  return (
    <div className="card flush" style={{ marginBottom: 16 }}>
      <div style={{ padding: "18px 20px 6px" }}>
        <h2 className="section-title">SVG 画廊（鹈鹕测试）</h2>
        <div className="card-desc" style={{ margin: 0 }}>
          同一道题各通道画的图并排放在一起，直观看出模型差距；只给人看，不计入能力分。点图可以放大
        </div>
        {items.length > 1 ? (
          <div className="chip-row" style={{ marginTop: 10 }}>
            {items.map((g, i) => (
              <button
                key={g.probe_id}
                type="button"
                className={`chip${g.probe_id === item.probe_id ? " active" : ""}`}
                onClick={() => setActive(i)}
              >
                {g.title}
              </button>
            ))}
          </div>
        ) : null}
        {item.prompt ? (
          <div className="muted" style={{ marginTop: 10, fontSize: 13, whiteSpace: "pre-wrap" }}>
            题目：{item.prompt}
          </div>
        ) : null}
      </div>
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fill, minmax(240px, 1fr))",
          gap: 14,
          padding: "12px 20px 20px",
        }}
      >
        {item.entries.map((e) => {
          const c = byKey.get(e.channel);
          const label = c ? `${c.provider_name} / ${c.alias}` : e.channel;
          const finished = e.status === "succeeded" || e.status === "failed" || e.status === "cancelled";
          return (
            <figure
              key={`${e.channel}-${e.sample_idx}`}
              style={{ margin: 0, border: "1px solid var(--border)", borderRadius: 10, overflow: "hidden" }}
            >
              <div
                style={{
                  aspectRatio: "1 / 1",
                  background: "#fff",
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  borderBottom: "1px solid var(--border)",
                }}
              >
                {e.svg ? (
                  <SvgImage
                    src={svgDataUrl(e.svg)}
                    alt={`${label} 画的${item.title}`}
                    style={{ width: "100%", height: "100%", objectFit: "contain", cursor: "zoom-in" }}
                    onClick={() => setZoom({ src: svgDataUrl(e.svg as string), label })}
                  />
                ) : (
                  <span className="muted" style={{ padding: 16, textAlign: "center", fontSize: 13 }}>
                    {!finished
                      ? "生成中…"
                      : e.status === "failed"
                        ? `调用失败${e.error ? `（${e.error}）` : ""}`
                        : e.status === "cancelled"
                          ? "已取消"
                          : SVG_ERROR_LABELS[e.error || ""] || "没有画出图"}
                  </span>
                )}
              </div>
              <figcaption style={{ padding: "8px 10px", fontSize: 13 }}>
                <div style={{ fontWeight: 600, display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
                  {label}
                  {c?.is_reference ? <span className="badge badge-ok">参照</span> : null}
                  {multiSample ? <span className="muted">第 {e.sample_idx + 1} 次</span> : null}
                </div>
                <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>
                  {e.completion_tokens != null ? `${e.completion_tokens} 个输出 token` : ""}
                  {e.completion_tokens != null && e.latency_ms != null ? " · " : ""}
                  {e.latency_ms != null ? `${(e.latency_ms / 1000).toFixed(1)} 秒` : ""}
                </div>
              </figcaption>
            </figure>
          );
        })}
      </div>
      {zoom ? (
        <div
          role="dialog"
          aria-label={zoom.label}
          onClick={() => setZoom(null)}
          style={{
            position: "fixed",
            inset: 0,
            background: "rgba(0,0,0,.6)",
            zIndex: 100,
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            justifyContent: "center",
            gap: 10,
            cursor: "zoom-out",
          }}
        >
          <SvgImage
            src={zoom.src}
            alt={zoom.label}
            style={{
              background: "#fff",
              borderRadius: 10,
              width: "min(80vw, 80vh)",
              height: "min(80vw, 80vh)",
              objectFit: "contain",
            }}
          />
          <div style={{ color: "#fff", fontWeight: 600 }}>{zoom.label}</div>
        </div>
      ) : null}
    </div>
  );
}

function CodeScoreTable({ channels }: { channels: Channel[] }) {
  const withCode = channels.filter((c) => c.code);
  if (withCode.length === 0) return null;
  const types = Object.keys(CODE_TYPE_LABELS).filter((t) => withCode.some((c) => c.code!.by_type[t] !== undefined));
  const levels = Object.keys(DIFFICULTY_LABELS).filter((d) =>
    withCode.some((c) => c.code!.by_difficulty[d] !== undefined),
  );
  return (
    <div className="card flush" style={{ marginBottom: 16 }}>
      <div style={{ padding: "18px 20px 6px" }}>
        <h2 className="section-title">代码题得分</h2>
        <div className="card-desc" style={{ margin: 0 }}>
          得分 = 各题通过率的平均（0 到 100），下方小字是 95%
          置信区间；在沙箱里跑隐藏测试，全部通过才算这次做对。排名和显著性见「能力对比」
        </div>
      </div>
      <div className="table-wrap">
        <table className="list-table">
          <thead>
            <tr>
              <th>通道</th>
              <th className="num">得分</th>
              <th className="num">题数</th>
              {types.map((t) => (
                <th key={t} className="num">
                  {CODE_TYPE_LABELS[t]}
                </th>
              ))}
              {levels.map((d) => (
                <th key={d} className="num">
                  {DIFFICULTY_LABELS[d]}
                </th>
              ))}
              <th>异常</th>
            </tr>
          </thead>
          <tbody>
            {withCode.map((c) => {
              const code = c.code!;
              const issues = ISSUE_LABELS.filter(([k]) => code.statuses[k]).map(
                ([k, label]) => `${label} ${code.statuses[k]}`,
              );
              if (code.truncated) issues.push(`被截断 ${code.truncated}`);
              return (
                <tr key={c.provider_model_id}>
                  <td>{channelName(c)}</td>
                  <td className="num" style={{ fontSize: 16, fontWeight: 600 }}>
                    <ScoreWithCi score={code.score} ci={code.ci} />
                  </td>
                  <td className="num">
                    {code.items_graded} / {code.items_total}
                  </td>
                  {types.map((t) => (
                    <td key={t} className="num">
                      {fmt(code.by_type[t], 0)}
                    </td>
                  ))}
                  {levels.map((d) => (
                    <td key={d} className="num">
                      {fmt(code.by_difficulty[d], 0)}
                    </td>
                  ))}
                  <td className="muted" style={{ fontSize: 12 }}>
                    {issues.length ? issues.join("，") : "-"}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function ToolsScoreTable({ channels }: { channels: Channel[] }) {
  const withTools = channels.filter((c) => c.tools);
  if (withTools.length === 0) return null;
  const types = Object.keys(TOOL_TYPE_LABELS).filter((t) => withTools.some((c) => c.tools!.by_type[t] !== undefined));
  return (
    <div className="card flush" style={{ marginBottom: 16 }}>
      <div style={{ padding: "18px 20px 6px" }}>
        <h2 className="section-title">工具调用得分</h2>
        <div className="card-desc" style={{ margin: 0 }}>
          检查是否调用、工具选得对不对、参数是否符合定义和预期；多轮题会把工具结果回填，再检查最终回答。不支持工具的模型不跑这一类
        </div>
      </div>
      <div className="table-wrap">
        <table className="list-table">
          <thead>
            <tr>
              <th>通道</th>
              <th className="num">得分</th>
              <th className="num">题数</th>
              {types.map((t) => (
                <th key={t} className="num" style={{ whiteSpace: "nowrap" }}>
                  {TOOL_TYPE_LABELS[t]}
                </th>
              ))}
              <th>主要问题（次数）</th>
            </tr>
          </thead>
          <tbody>
            {withTools.map((c) => {
              const tools = c.tools!;
              const issues = Object.entries(tools.failed_checks)
                .sort((a, b) => b[1] - a[1])
                .map(([k, n]) => `${TOOL_CHECK_LABELS[k] || k} ${n}`);
              return (
                <tr key={c.provider_model_id}>
                  <td>{channelName(c)}</td>
                  <td className="num" style={{ fontSize: 16, fontWeight: 600 }}>
                    <ScoreWithCi score={tools.score} ci={tools.ci} />
                  </td>
                  <td className="num" style={{ whiteSpace: "nowrap" }}>
                    {tools.items_graded} / {tools.items_total}
                  </td>
                  {types.map((t) => (
                    <td key={t} className="num" style={rateStyle(tools.by_type[t] / 100)}>
                      {fmt(tools.by_type[t], 0)}
                    </td>
                  ))}
                  <td className="muted" style={{ fontSize: 12 }}>
                    {issues.length ? issues.join("，") : "-"}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function LongContextTable({ channels }: { channels: Channel[] }) {
  const withLong = channels.filter((c) => c.long_context);
  if (withLong.length === 0) return null;
  const order: string[] = [];
  for (const c of withLong) {
    for (const g of c.long_context!.lengths) if (!order.includes(g.length)) order.push(g.length);
  }
  const rank = (label: string) => (label === "max" ? Infinity : parseInt(label, 10));
  order.sort((a, b) => rank(a) - rank(b));
  return (
    <div className="card flush" style={{ marginBottom: 16 }}>
      <div style={{ padding: "18px 20px 6px" }}>
        <h2 className="section-title">长上下文</h2>
        <div className="card-desc" style={{ margin: 0 }}>
          在长文本的开头 / 中间 / 结尾埋一条信息让模型找出来，格子里依次是三个位置的找到率。有效长度 =
          每个位置都能找到的最大档位；上游报告的输入 token 在长档位明显变少时，判为输入被截断
        </div>
      </div>
      <div className="table-wrap">
        <table className="list-table">
          <thead>
            <tr>
              <th>通道</th>
              <th className="num">得分</th>
              <th>有效长度</th>
              {order.map((label) => (
                <th key={label}>{lengthLabel(label)}</th>
              ))}
              <th>截断</th>
            </tr>
          </thead>
          <tbody>
            {withLong.map((c) => {
              const long = c.long_context!;
              const byLength = new Map(long.lengths.map((g) => [g.length, g]));
              const cut = long.truncation;
              return (
                <tr key={c.provider_model_id}>
                  <td>{channelName(c)}</td>
                  <td className="num" style={{ fontSize: 16, fontWeight: 600 }}>
                    <ScoreWithCi score={long.score} ci={long.ci} />
                  </td>
                  <td>
                    {long.effective ? `${lengthLabel(long.effective.length)}（${tokens(long.effective.tokens)}）` : "-"}
                  </td>
                  {order.map((label) => {
                    const g = byLength.get(label);
                    if (!g) {
                      return (
                        <td key={label} className="muted">
                          跳过
                        </td>
                      );
                    }
                    const errors = Object.entries(g.errors);
                    return (
                      <td
                        key={label}
                        style={{ fontSize: 12, whiteSpace: "nowrap" }}
                        title={`目标 ${tokens(g.target_tokens)} token，上游报告输入 ${tokens(g.prompt_tokens)}`}
                      >
                        {Object.entries(g.positions).map(([pos, rate], i) => (
                          <span key={pos} style={rateStyle(rate)} title={POSITION_LABELS[pos]}>
                            {i ? " / " : ""}
                            {pct(rate)}
                          </span>
                        ))}
                        <div className="muted">输入 {tokens(g.prompt_tokens)}</div>
                        {errors.length ? (
                          <div style={{ color: "var(--danger-text)" }}>
                            失败 {errors.map(([code, n]) => `${code} ×${n}`).join("，")}
                          </div>
                        ) : null}
                      </td>
                    );
                  })}
                  <td style={{ fontSize: 12 }}>
                    {cut ? (
                      <>
                        <span className="badge badge-bad">输入被截断</span>
                        <div className="muted" style={{ marginTop: 4 }}>
                          {lengthLabel(cut.length)} 档应约 {tokens(cut.expected_tokens)}，上游只报{" "}
                          {tokens(cut.prompt_tokens)}
                        </div>
                      </>
                    ) : long.lengths.some((g) => g.prompt_tokens) ? (
                      <span className="badge badge-ok">未发现</span>
                    ) : (
                      <span className="muted">上游没报用量</span>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function CodeItemTable({ channels }: { channels: Channel[] }) {
  const withCode = channels.filter((c) => c.code);
  if (withCode.length === 0) return null;
  const meta = new Map<string, { type: string | null; difficulty: string | null }>();
  for (const c of withCode) {
    for (const item of c.code!.items) {
      if (!meta.has(item.probe_id) || !meta.get(item.probe_id)!.type) meta.set(item.probe_id, item);
    }
  }
  const probes = Array.from(meta.keys()).sort();
  return (
    <div className="card flush" style={{ marginBottom: 16 }}>
      <div style={{ padding: "18px 20px 6px" }}>
        <h2 className="section-title">代码题逐题通过率</h2>
        <div className="card-desc" style={{ margin: 0 }}>
          每格是该通道在这道题上多次采样的通过率
        </div>
      </div>
      <div className="table-wrap">
        <table className="list-table">
          <thead>
            <tr>
              <th>题目</th>
              <th>题型</th>
              <th>难度</th>
              {withCode.map((c) => (
                <th key={c.provider_model_id} className="num">
                  {c.provider_name} / {c.alias}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {probes.map((p) => {
              const info = meta.get(p)!;
              return (
                <tr key={p}>
                  <td>{probeName(p)}</td>
                  <td className="muted">{info.type ? CODE_TYPE_LABELS[info.type] || info.type : "-"}</td>
                  <td className="muted">
                    {info.difficulty ? DIFFICULTY_LABELS[info.difficulty] || info.difficulty : "-"}
                  </td>
                  {withCode.map((c) => {
                    const item = c.code!.items.find((i) => i.probe_id === p);
                    return (
                      <td key={c.provider_model_id} className="num" style={rateStyle(item?.rate)}>
                        {pct(item?.rate)}
                      </td>
                    );
                  })}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function CalibrationTable({ calibration }: { calibration: Calibration }) {
  const { channels, items, counts, thresholds } = calibration;
  return (
    <div className="card flush" style={{ marginBottom: 16 }}>
      <div style={{ padding: "18px 20px 6px" }}>
        <h2 className="section-title">校准结果</h2>
        <div className="card-desc" style={{ margin: 0 }}>
          按区分度给出每道题的建议：所有通道都 ≥ {pct(thresholds.easy)} 算太简单，都 ≤ {pct(thresholds.hard)}{" "}
          算太难，通道之间差异小于 {pct(thresholds.min_spread)} 算区分度低。按建议修改题库后，题库版本会变，
          需要重新跑原厂基准。
        </div>
        <div className="chip-row" style={{ margin: "10px 0 4px" }}>
          {Object.entries(VERDICT_LABELS).map(([key, v]) => (
            <span key={key} className={v.badge} title={v.note}>
              {v.label} {counts[key] ?? 0}
            </span>
          ))}
        </div>
      </div>
      <div className="table-wrap">
        <table className="list-table">
          <thead>
            <tr>
              <th>题目</th>
              <th>题型</th>
              <th>难度</th>
              {channels.map((c) => (
                <th key={c.key} className="num">
                  {c.label}
                  <div className="muted" style={{ fontWeight: 400 }}>
                    平均 {pct(c.mean)}
                  </div>
                </th>
              ))}
              <th className="num">差距</th>
              <th>建议</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item) => {
              const verdict = VERDICT_LABELS[item.verdict];
              return (
                <tr key={item.probe_id}>
                  <td>{probeName(item.probe_id)}</td>
                  <td className="muted">{item.type ? CODE_TYPE_LABELS[item.type] || item.type : "-"}</td>
                  <td className="muted">
                    {item.difficulty ? DIFFICULTY_LABELS[item.difficulty] || item.difficulty : "-"}
                  </td>
                  {channels.map((c) => (
                    <td key={c.key} className="num" style={rateStyle(item.rates[c.key])}>
                      {pct(item.rates[c.key])}
                    </td>
                  ))}
                  <td className="num">{pct(item.spread)}</td>
                  <td>
                    <span className={verdict?.badge || "badge"} title={verdict?.note}>
                      {verdict?.label || item.verdict}
                    </span>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export default function TextReportPage() {
  const router = useRouter();
  const params = useParams<{ id: string }>();
  const [report, setReport] = useState<TextReport | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      setReport(await api<TextReport>("/api/text/batches/" + params.id));
      setError("");
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        router.replace("/login");
        return;
      }
      setError(err instanceof ApiError ? err.message : "加载失败");
    }
  }, [params.id, router]);

  const running = report?.status === "running";

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => {
    if (!running) return;
    const timer = setInterval(load, POLL_MS);
    return () => clearInterval(timer);
  }, [running, load]);

  async function cancel() {
    if (!confirm("取消后还没发出的调用不再发送，确定取消？")) return;
    try {
      await api("/api/text/batches/" + params.id + "/cancel", {
        method: "POST",
      });
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "取消失败");
    }
  }

  const percent = report && report.total_jobs ? Math.round((report.finished_jobs / report.total_jobs) * 100) : 0;
  const totalCost = report ? report.channels.reduce((sum, c) => sum + c.perf.cost, 0) : 0;

  return (
    <div className="shell">
      <div className="topbar">
        <div>
          <div className="eyebrow">
            <Link href="/text">模型测评</Link> / 报告
          </div>
          <h1 className="title">{report?.name || "测评报告"}</h1>
          {report ? (
            <div className="subtitle">
              题库 {report.suite_id}（版本 {report.suite_version}）· {tierLabel(report.tier)} ·{" "}
              {(report.created_at || "").replace("T", " ").slice(0, 16)}
            </div>
          ) : null}
        </div>
        <div className="row-actions">
          {running ? (
            <button className="btn" onClick={cancel}>
              <IconStop size={15} />
              取消
            </button>
          ) : null}
          <Link href="/text" className="btn">
            <IconArrowLeft size={15} />
            返回
          </Link>
        </div>
      </div>

      {error ? <div className="alert alert-error">{error}</div> : null}

      {!report ? (
        <div className="loading">
          <span className="spinner" />
          加载中…
        </div>
      ) : (
        <>
          <div className="stat-grid" style={{ marginBottom: 16 }}>
            <div className="stat">
              <div className="stat-label">状态</div>
              <div className="stat-value" style={{ fontSize: 20 }}>
                <span className={batchStatusBadge(report.status)}>{batchStatusLabel(report.status)}</span>
              </div>
            </div>
            <div className="stat">
              <div className="stat-label">进度</div>
              <div className="stat-value">{percent}%</div>
              <div className="muted">
                {report.finished_jobs} / {report.total_jobs} 次调用
              </div>
            </div>
            <div className="stat">
              <div className="stat-label">通道</div>
              <div className="stat-value">{report.channels.length}</div>
              <div className="muted">含 {report.channels.filter((c) => c.is_reference).length} 个参照</div>
            </div>
            <div className="stat">
              <div className="stat-label">费用</div>
              <div className="stat-value">{totalCost.toFixed(4)}</div>
              <div className="muted">按模型单价计算，建批次时预估 {fmt(report.estimated_cost, 4)}</div>
            </div>
          </div>

          {report.calibration ? <CalibrationTable calibration={report.calibration} /> : null}
          <VerdictCard report={report} />
          <ComparisonCard report={report} />
          {report.calibration ? null : <CodeScoreTable channels={report.channels} />}
          {report.calibration ? null : <ToolsScoreTable channels={report.channels} />}
          {report.calibration ? null : <LongContextTable channels={report.channels} />}
          <SvgGallery items={report.svg_gallery || []} channels={report.channels} />

          {report.channels.some((c) => c.fingerprint) ? (
            <div className="card flush" style={{ marginBottom: 16 }}>
              <div style={{ padding: "18px 20px 6px" }}>
                <h2 className="section-title">指纹对比</h2>
                <div className="card-desc" style={{ margin: 0 }}>
                  同一个标准模型内，每个通道和参照比较；参照自身只记录不比较
                </div>
              </div>
              <div className="table-wrap">
                <table className="list-table">
                  <thead>
                    <tr>
                      <th>通道</th>
                      <th>结论</th>
                      <th>明细</th>
                    </tr>
                  </thead>
                  <tbody>
                    {report.channels.map((c) => (
                      <tr key={c.provider_model_id}>
                        <td style={{ verticalAlign: "top", minWidth: 200 }}>
                          <div className="cell-title">
                            {c.provider_name} / {c.alias}
                          </div>
                          <div className="muted" style={{ fontSize: 12 }}>
                            {c.canonical_model} · {c.protocol_label}
                          </div>
                          <div className="muted" style={{ fontSize: 12 }}>
                            {c.is_reference
                              ? `参照（${c.reference_tier} 级）`
                              : c.compared_with
                                ? `对比：${c.compared_with.label}`
                                : "没有参照"}
                          </div>
                        </td>
                        <td style={{ verticalAlign: "top" }}>
                          {c.progress.total >
                          (c.progress.succeeded || 0) + (c.progress.failed || 0) + (c.progress.cancelled || 0) ? (
                            <span className="badge badge-running">进行中</span>
                          ) : c.fingerprint ? (
                            <span className={levelBadge(c.fingerprint.level)}>{LEVEL_LABELS[c.fingerprint.level]}</span>
                          ) : (
                            "-"
                          )}
                        </td>
                        <td>
                          <FingerprintCell channel={c} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ) : null}

          <div className="card flush" style={{ marginBottom: 16 }}>
            <div style={{ padding: "18px 20px 6px" }}>
              <h2 className="section-title">性能与计费</h2>
              <div className="card-desc" style={{ margin: 0 }}>
                只做提示，不参与判定。用量倍率 = 同样长度的回答计了多少输出 token，与参照相比
              </div>
            </div>
            <div className="table-wrap">
              <table className="list-table">
                <thead>
                  <tr>
                    <th>通道</th>
                    <th className="num">成功 / 调用</th>
                    <th className="num">错误率</th>
                    <th className="num">首字 P50</th>
                    <th className="num">首字 P90</th>
                    <th className="num">输出速度</th>
                    <th>用量倍率</th>
                    <th className="num">费用</th>
                  </tr>
                </thead>
                <tbody>
                  {report.channels.map((c) => (
                    <tr key={c.provider_model_id}>
                      <td>
                        {c.provider_name} / {c.alias}
                        {Object.keys(c.perf.errors).length ? (
                          <div className="muted" style={{ fontSize: 12 }}>
                            {Object.entries(c.perf.errors)
                              .map(([code, n]) => `${code} × ${n}`)
                              .join("，")}
                          </div>
                        ) : null}
                      </td>
                      <td className="num">
                        {c.perf.succeeded} / {c.perf.calls}
                      </td>
                      <td className="num">
                        {c.perf.error_rate === null ? "-" : (c.perf.error_rate * 100).toFixed(1) + "%"}
                      </td>
                      <td className="num">{fmt(c.perf.ttft_p50_ms, 0, " ms")}</td>
                      <td className="num">{fmt(c.perf.ttft_p90_ms, 0, " ms")}</td>
                      <td className="num">{fmt(c.perf.speed_p50_tps, 1, " tok/s")}</td>
                      <td>
                        {c.usage_check ? (
                          <span className={partBadge(c.usage_check.status)} title={c.usage_check.note}>
                            {c.usage_check.ratio === null ? "无数据" : c.usage_check.ratio + "×"}
                          </span>
                        ) : (
                          <span className="muted">-</span>
                        )}
                      </td>
                      <td className="num">{c.perf.cost.toFixed(4)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {report.calibration ? null : <CodeItemTable channels={report.channels} />}
          <TokenizerTable channels={report.channels} />
        </>
      )}
    </div>
  );
}
