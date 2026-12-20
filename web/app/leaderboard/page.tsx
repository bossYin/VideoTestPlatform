"use client";

import { Fragment, useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { api, ApiError, User } from "../../lib/api";
import {
  Board,
  BoardRow,
  CATEGORY_LABELS,
  daysAgo,
  fmt,
  HistoryRow,
  Paired,
  SCORE_CATEGORIES,
  Suite,
  VERDICT_STYLE,
  DrawingChannel,
  referenceBadge,
  Drawings,
  weightsText,
} from "../../lib/text";
import { OriginalsCard } from "./originals";
import { RatedGallery } from "./rated-gallery";
import { useSvgRatings } from "../../components/svg-view";
import { IconPlus, IconTrophy } from "../../components/icons";

type SortKey = "overall" | "code" | "tools" | "long_context" | "ttft" | "speed" | "cost";

const SORTS: { key: SortKey; label: string }[] = [
  { key: "overall", label: "综合" },
  { key: "code", label: "代码" },
  { key: "tools", label: "工具调用" },
  { key: "long_context", label: "长上下文" },
  { key: "ttft", label: "首字延迟" },
  { key: "speed", label: "速度" },
  { key: "cost", label: "每题成本" },
];

function sortValue(row: BoardRow, key: SortKey): number | null {
  if (key === "ttft") return row.perf.ttft_p50_ms ?? null;
  if (key === "speed") return row.perf.speed_p50_tps ?? null;
  if (key === "cost") return row.perf.cost_per_item ?? null;
  if (key === "overall") return row.composite.score;
  return row.categories[key]?.score ?? null;
}

// 首字延迟和成本越小越好，其余越大越好
const ASCENDING: SortKey[] = ["ttft", "cost"];

// 前三名的奖杯颜色：金、银、铜
const TROPHY_COLORS = ["#d4a017", "#9ea3ab", "#c07a3a"];

function Rank({ n }: { n: number | null }) {
  if (n === null) return <span className="muted">—</span>;
  if (n <= 3) {
    return (
      <span title={`第 ${n} 名`} aria-label={`第 ${n} 名`} style={{ display: "inline-flex" }}>
        <IconTrophy size={20} style={{ color: TROPHY_COLORS[n - 1] }} />
      </span>
    );
  }
  return <span style={{ fontWeight: 600 }}>{n}</span>;
}

function Diff({ p }: { p: Paired | null | undefined }) {
  if (!p) return <span className="muted">-</span>;
  if (p.direction === "unknown" || p.diff === null) return <span className="muted">题太少</span>;
  if (p.diff === 0 && !p.significant) return <span className="muted">无差异</span>;
  const style: React.CSSProperties = !p.significant
    ? { color: "var(--muted)" }
    : p.direction === "lower"
      ? { color: "var(--danger-text)", fontWeight: 600 }
      : { color: "var(--success-text)", fontWeight: 600 };
  const title = p.ci ? `平均差 ${p.diff} 分，95% 区间 ${p.ci[0]} 到 ${p.ci[1]}，共 ${p.items} 道题` : undefined;
  return (
    <span style={style} title={title}>
      {p.diff > 0 ? "+" : p.diff < 0 ? "−" : ""}
      {Math.abs(p.diff)}
      {p.significant ? "" : "（不显著）"}
    </span>
  );
}

function Score({ c }: { c: { score: number | null; ci: [number, number] | null } | null | undefined }) {
  if (!c || c.score === null) return <span className="muted">-</span>;
  return (
    <>
      <span style={{ fontWeight: 600 }}>{fmt(c.score, 1)}</span>
      {c.ci ? (
        <div className="muted" style={{ fontSize: 11 }} title="95% 置信区间，按题重抽样">
          {c.ci[0]}–{c.ci[1]}
        </div>
      ) : null}
    </>
  );
}

function when(iso: string | null): string {
  const days = daysAgo(iso);
  if (days === null) return "-";
  return days === 0 ? "今天" : `${days} 天前`;
}

export default function LeaderboardPage() {
  const router = useRouter();
  const [suites, setSuites] = useState<Suite[]>([]);
  // 题库列表加载完再定：有私有正式题库时默认看它，内置 default 只用于演示
  const [suiteId, setSuiteId] = useState("");
  const [version, setVersion] = useState<string>("");
  const [tier, setTier] = useState("full");
  const [board, setBoard] = useState<Board | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [sort, setSort] = useState<SortKey>("overall");
  const [rawDrawings, setDrawings] = useState<Drawings | null>(null);
  // 打分后本地立刻更新，原厂基准区和下方画廊共用一份
  const { items: ratedItems, rate, error: rateError } = useSvgRatings(rawDrawings?.items);
  const drawings = rawDrawings ? { ...rawDrawings, items: ratedItems } : null;
  const [modelFilter, setModelFilter] = useState("");
  const [providerFilter, setProviderFilter] = useState("");
  const [expanded, setExpanded] = useState<string | null>(null);
  const [history, setHistory] = useState<Record<string, HistoryRow[]>>({});
  const [isAdmin, setIsAdmin] = useState(false);
  // 删除记录后加一，重新拉榜单和画廊
  const [refresh, setRefresh] = useState(0);

  const handle = useCallback(
    (err: unknown) => {
      if (err instanceof ApiError && err.status === 401) {
        router.replace("/login");
        return;
      }
      setError(err instanceof ApiError ? err.message : "加载失败");
    },
    [router],
  );

  useEffect(() => {
    api<{ user: User }>("/api/auth/me")
      .then((data) => setIsAdmin(data.user.role === "admin"))
      .catch(() => setIsAdmin(false));
  }, []);

  useEffect(() => {
    api<Suite[]>("/api/text/suites")
      .then((s) => {
        const ok = s.filter((x) => !x.error);
        setSuites(ok);
        setSuiteId((cur) => cur || (ok.find((x) => x.id !== "default") ?? ok[0])?.id || "default");
      })
      .catch((err) => {
        setSuiteId((cur) => cur || "default");
        handle(err);
      });
  }, [handle]);

  useEffect(() => {
    if (!suiteId) return;
    setLoading(true);
    const params = new URLSearchParams({ suite_id: suiteId, tier });
    if (version) params.set("version", version);
    api<Board>(`/api/text/leaderboard?${params}`)
      .then((b) => {
        setBoard(b);
        setError("");
      })
      .catch(handle)
      .finally(() => setLoading(false));
    setExpanded(null);
  }, [suiteId, version, tier, handle, refresh]);

  // 画廊和成绩一样按题库版本分开：取当前选中的版本，没有成绩时后端用题库当前版本
  const drawVersion = version || board?.version || "";
  useEffect(() => {
    if (!suiteId) return;
    setDrawings(null);
    const params = new URLSearchParams({ suite_id: suiteId });
    if (drawVersion) params.set("version", drawVersion);
    api<Drawings>(`/api/text/leaderboard/drawings?${params}`)
      .then(setDrawings)
      .catch(handle);
  }, [suiteId, drawVersion, handle, refresh]);

  const rows = useMemo(() => board?.rows || [], [board]);
  const models = useMemo(() => [...new Set(rows.map((r) => r.canonical_model))].sort(), [rows]);
  const providers = useMemo(() => {
    const seen = new Map<number, string>();
    rows.forEach((r) => seen.set(r.provider_id, r.provider_name));
    return [...seen.entries()].sort((a, b) => a[1].localeCompare(b[1]));
  }, [rows]);

  const scoreSort = sort === "overall" || (SCORE_CATEGORIES as readonly string[]).includes(sort);
  const tierOf = useMemo(() => {
    const map = new Map<string, number | null>();
    if (scoreSort) (board?.rankings[sort] || []).forEach((r) => map.set(r.key, r.tier));
    return map;
  }, [board, sort, scoreSort]);

  const shown = rows
    .filter((r) => !modelFilter || r.canonical_model === modelFilter)
    .filter((r) => !providerFilter || String(r.provider_id) === providerFilter)
    .slice()
    .sort((a, b) => {
      const va = sortValue(a, sort);
      const vb = sortValue(b, sort);
      if (va === null && vb === null) return a.key.localeCompare(b.key);
      if (va === null) return 1;
      if (vb === null) return -1;
      return ASCENDING.includes(sort) ? va - vb : vb - va;
    });

  const label = (r: BoardRow | undefined) => (r ? `${r.provider_name} / ${r.alias}` : "");

  async function removeRow(row: BoardRow) {
    if (!board?.version) return;
    if (
      !window.confirm(
        `从这张榜（${board.version} 版、当前档位）删除「${label(row)}」的全部 ${row.runs} 条成绩？不能恢复；测评记录和报告保留。`,
      )
    )
      return;
    const params = new URLSearchParams({
      suite_id: suiteId,
      version: board.version,
      tier,
      provider_model_id: String(row.provider_model_id),
    });
    try {
      await api(`/api/text/leaderboard/scores?${params}`, { method: "DELETE" });
      setRefresh((n) => n + 1);
    } catch (err) {
      handle(err);
    }
  }

  async function removeDrawings(c: DrawingChannel) {
    if (!window.confirm(`从画廊删除「${c.provider_name} / ${c.alias}」在这个题库版本画过的全部图和评分？不能恢复。`)) return;
    const params = new URLSearchParams({ suite_id: suiteId, provider_model_id: String(c.provider_model_id) });
    if (drawVersion) params.set("version", drawVersion);
    try {
      await api(`/api/text/leaderboard/drawings?${params}`, { method: "DELETE" });
      setRefresh((n) => n + 1);
    } catch (err) {
      handle(err);
    }
  }

  async function toggleHistory(row: BoardRow) {
    const key = row.score_id + ":h";
    if (expanded === key) {
      setExpanded(null);
      return;
    }
    setExpanded(key);
    if (!history[row.score_id] && board?.version) {
      const params = new URLSearchParams({
        provider_model_id: String(row.provider_model_id),
        suite_id: board.suite_id,
        version: board.version,
        tier: board.tier,
      });
      api<HistoryRow[]>(`/api/text/leaderboard/history?${params}`)
        .then((h) => setHistory((prev) => ({ ...prev, [row.score_id]: h })))
        .catch(handle);
    }
  }

  const COLS = 13;
  let lastTier: number | null | undefined = undefined;

  return (
    <div className="shell">
      <div className="topbar">
        <div>
          <div className="eyebrow">代码生成 / 榜单</div>
          <h1 className="title">代码生成模型榜单</h1>
          <div className="subtitle">
            同一题库版本下每个通道最近一次的成绩。看梯队比看名次可靠：同一梯队里差距不显著，可以按速度和价格挑
          </div>
        </div>
        <Link href="/text/new" className="btn btn-primary">
          <IconPlus size={15} />
          新建测评
        </Link>
      </div>

      {error ? <div className="alert alert-error">{error}</div> : null}

      <div className="card" style={{ marginBottom: 16 }}>
        <div className="form-grid" style={{ gridTemplateColumns: "repeat(3, minmax(0, 1fr))" }}>
          <div className="field" style={{ marginBottom: 0 }}>
            <label htmlFor="lb-suite">题库</label>
            <select
              id="lb-suite"
              value={suiteId}
              onChange={(e) => {
                setSuiteId(e.target.value);
                setVersion("");
              }}
            >
              {(suites.length ? suites : [{ id: "default", name: "默认题库" } as Suite]).map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
          </div>
          <div className="field" style={{ marginBottom: 0 }}>
            <label htmlFor="lb-version">题库版本</label>
            <select
              id="lb-version"
              value={version || board?.version || ""}
              onChange={(e) => setVersion(e.target.value)}
            >
              {(board?.versions || []).length === 0 ? <option value="">暂无</option> : null}
              {(board?.versions || []).map((v, i) => (
                <option key={v.version} value={v.version}>
                  {v.version}
                  {i === 0 ? "（当前）" : "（旧榜）"} · {v.channels} 个通道
                </option>
              ))}
            </select>
          </div>
          <div className="field" style={{ marginBottom: 0 }}>
            <label htmlFor="lb-tier">档位</label>
            <select
              id="lb-tier"
              value={tier}
              onChange={(e) => {
                setTier(e.target.value);
                setVersion("");
              }}
            >
              <option value="full">完整档（正式榜单）</option>
              <option value="quick">快速档（仅供参考）</option>
            </select>
          </div>
        </div>
        {tier !== "full" ? (
          <div className="hint" style={{ color: "var(--warning-text)", marginTop: 10 }}>
            快速档题少，置信区间很宽，排名只供参考；正式榜单只看完整档
          </div>
        ) : null}
      </div>

      <OriginalsCard board={board} drawings={drawings} />

      <div className="card flush">
        {board?.rows?.length ? (
          <div
            style={{
              padding: "16px 20px",
              borderBottom: "1px solid var(--border)",
              display: "flex",
              gap: 16,
              alignItems: "flex-end",
              flexWrap: "wrap",
            }}
          >
            <h2 className="section-title" style={{ margin: "0 8px 6px 0" }}>
              综合榜单
            </h2>
            <div className="field" style={{ marginBottom: 0, minWidth: 180 }}>
              <label htmlFor="lb-model">按模型</label>
              <select id="lb-model" value={modelFilter} onChange={(e) => setModelFilter(e.target.value)}>
                <option value="">全部模型</option>
                {models.map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
              </select>
            </div>
            <div className="field" style={{ marginBottom: 0, minWidth: 180 }}>
              <label htmlFor="lb-provider">按中转</label>
              <select id="lb-provider" value={providerFilter} onChange={(e) => setProviderFilter(e.target.value)}>
                <option value="">全部中转</option>
                {providers.map(([id, name]) => (
                  <option key={id} value={String(id)}>
                    {name}
                  </option>
                ))}
              </select>
            </div>
            <div className="chip-row" style={{ alignItems: "center", marginLeft: "auto" }}>
              <span className="muted" style={{ fontSize: 13 }}>
                排序：
              </span>
              {SORTS.map((s) => (
                <button
                  key={s.key}
                  type="button"
                  className={`chip${sort === s.key ? " active" : ""}`}
                  onClick={() => setSort(s.key)}
                >
                  {s.label}
                </button>
              ))}
            </div>
          </div>
        ) : null}
        {loading ? (
          <div className="loading" style={{ padding: 40, justifyContent: "center" }}>
            <span className="spinner" />
            加载中…
          </div>
        ) : rows.length === 0 ? (
          <div className="empty">
            <div className="empty-icon">
              <IconTrophy size={22} />
            </div>
            <div className="empty-title">这张榜还没有成绩</div>
            <div style={{ marginBottom: 16 }}>
              先勾选各模型的参照通道跑一次完整档，得到原厂基准；再跑各家中转，成绩会自动出现在这里
            </div>
            <Link href="/text/new" className="btn btn-primary">
              <IconPlus size={15} />
              新建测评
            </Link>
          </div>
        ) : (
          <div className="table-wrap">
            <table className="list-table" style={{ whiteSpace: "nowrap" }}>
              <thead>
                <tr>
                  <th className="num" style={{ width: 48 }}>
                    排名
                  </th>
                  <th>通道</th>
                  <th className="num" title={board?.weights ? weightsText(board.weights) : undefined}>
                    综合
                  </th>
                  <th className="num">代码</th>
                  <th className="num">工具调用</th>
                  <th className="num">长上下文</th>
                  <th className="num">首字延迟</th>
                  <th className="num">速度</th>
                  <th className="num">每题成本</th>
                  <th>与原厂（综合）</th>
                  <th>真伪</th>
                  <th>测评时间</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {shown.map((row, index) => {
                  const rowTier = scoreSort ? (tierOf.get(row.key) ?? null) : undefined;
                  const separator =
                    scoreSort && rowTier !== lastTier ? (
                      <tr key={"t" + row.key}>
                        <td colSpan={COLS} style={{ background: "var(--surface-2)", fontSize: 12, fontWeight: 600 }}>
                          {rowTier
                            ? `第 ${rowTier} 梯队（按${CATEGORY_LABELS[sort]}）`
                            : `没有${CATEGORY_LABELS[sort]}成绩`}
                        </td>
                      </tr>
                    ) : null;
                  lastTier = rowTier;
                  const style = row.verdict ? VERDICT_STYLE[row.verdict] : null;
                  const long = row.categories.long_context;
                  return (
                    <Fragment key={row.score_id}>
                      {separator}
                      <tr style={row.stale ? { opacity: 0.55 } : undefined}>
                        <td className="num">
                          <Rank n={sortValue(row, sort) === null ? null : index + 1} />
                        </td>
                        <td>
                          <div style={{ fontWeight: 600, display: "flex", gap: 6, alignItems: "center" }}>
                            {label(row)}
                            {referenceBadge(row.is_reference, row.reference_tier) ? (
                              <span className="badge badge-ok plain">
                                {referenceBadge(row.is_reference, row.reference_tier)}
                              </span>
                            ) : null}
                          </div>
                          <div className="muted" style={{ fontSize: 12 }}>
                            {row.canonical_model}
                          </div>
                        </td>
                        <td className="num">
                          {row.composite.score !== null ? (
                            <Score c={row.composite} />
                          ) : (
                            <span className="muted" title="缺少这些类别的成绩，不算综合分">
                              缺{row.composite.missing.map((c) => CATEGORY_LABELS[c] || c).join("、")}
                            </span>
                          )}
                        </td>
                        <td className="num">
                          <Score c={row.categories.code} />
                        </td>
                        <td className="num">
                          <Score c={row.categories.tools} />
                        </td>
                        <td className="num">
                          <Score c={long} />
                          {long?.effective ? (
                            <div className="muted" style={{ fontSize: 11 }}>
                              有效 {long.effective.length}
                            </div>
                          ) : null}
                        </td>
                        <td className="num">{fmt(row.perf.ttft_p50_ms, 0, " ms")}</td>
                        <td className="num">{fmt(row.perf.speed_p50_tps, 1, " t/s")}</td>
                        <td className="num">{fmt(row.perf.cost_per_item, 4)}</td>
                        <td style={{ fontSize: 13 }}>
                          {row.is_reference ? (
                            <span className="muted">基准本身</span>
                          ) : (
                            <Diff p={row.vs_reference?.overall ?? row.vs_reference?.code} />
                          )}
                        </td>
                        <td>
                          {row.verdict && style ? (
                            <button
                              type="button"
                              className={`badge ${style.badge} plain`}
                              style={{ border: 0, cursor: "pointer" }}
                              title="点击查看证据"
                              onClick={() => setExpanded(expanded === row.score_id ? null : row.score_id)}
                            >
                              {row.verdict_label}
                              {row.verdict_level === "D" ? "（交叉）" : ""}
                            </button>
                          ) : (
                            <span className="muted">—</span>
                          )}
                        </td>
                        <td style={{ fontSize: 13, whiteSpace: "nowrap" }}>
                          <Link href={`/text/${row.batch_id}`}>{when(row.created_at)}</Link>
                          {row.stale ? (
                            <div className="muted" style={{ fontSize: 11 }}>
                              可能已过时
                            </div>
                          ) : null}
                        </td>
                        <td>
                          <div style={{ display: "flex", gap: 6 }}>
                            {row.runs > 1 ? (
                              <button type="button" className="btn btn-sm" onClick={() => toggleHistory(row)}>
                                历史 {row.runs} 次
                              </button>
                            ) : null}
                            {isAdmin ? (
                              <button type="button" className="btn btn-sm btn-danger" onClick={() => removeRow(row)}>
                                删除
                              </button>
                            ) : null}
                          </div>
                        </td>
                      </tr>
                      {expanded === row.score_id ? (
                        <tr>
                          <td />
                          <td colSpan={COLS - 1} style={{ fontSize: 13, whiteSpace: "normal" }}>
                            {row.verdict_evidence.map((line) => (
                              <div key={line}>· {line}</div>
                            ))}
                          </td>
                        </tr>
                      ) : null}
                      {expanded === row.score_id + ":h" ? (
                        <tr>
                          <td />
                          <td colSpan={COLS - 1}>
                            {!history[row.score_id] ? (
                              <span className="muted">加载中…</span>
                            ) : (
                              <table className="list-table" style={{ fontSize: 13 }}>
                                <thead>
                                  <tr>
                                    <th>时间</th>
                                    <th className="num">代码</th>
                                    <th className="num">工具调用</th>
                                    <th className="num">长上下文</th>
                                    <th>真伪</th>
                                  </tr>
                                </thead>
                                <tbody>
                                  {history[row.score_id].map((h) => (
                                    <tr key={h.score_id}>
                                      <td>
                                        <Link href={`/text/${h.batch_id}`}>{when(h.created_at)}</Link>
                                      </td>
                                      <td className="num">{fmt(h.categories.code?.score, 1)}</td>
                                      <td className="num">{fmt(h.categories.tools?.score, 1)}</td>
                                      <td className="num">{fmt(h.categories.long_context?.score, 1)}</td>
                                      <td>{h.verdict_label || "—"}</td>
                                    </tr>
                                  ))}
                                </tbody>
                              </table>
                            )}
                          </td>
                        </tr>
                      ) : null}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
      {rows.length ? (
        <div className="hint" style={{ marginTop: 10 }}>
          分数是各题通过率的平均（0 到 100），下方小字是 95% 置信区间；综合分 ={" "}
          {board?.weights ? weightsText(board.weights) : ""}；排名按当前排序方式，前三名用金、银、铜奖杯标出；成绩超过 30 天标灰。
        </div>
      ) : null}

      {rateError ? (
        <div className="alert alert-error" style={{ marginTop: 16 }}>
          {rateError}
        </div>
      ) : null}
      <RatedGallery drawings={drawings} onRate={rate} onRemove={isAdmin ? removeDrawings : undefined} />
    </div>
  );
}
