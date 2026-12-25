"use client";

import { Fragment, useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { api, ApiError, User } from "../../lib/api";
import {
  Board,
  BoardRow,
  cacheRateText,
  CATEGORY_LABELS,
  daysAgo,
  fmt,
  HistoryRow,
  SCORE_CATEGORIES,
  solveTimeText,
  Suite,
  DrawingChannel,
  referenceBadge,
  Drawings,
  weightsText,
} from "../../lib/text";
import { OriginalsCard } from "./originals";
import { TimelineView } from "./timeline";
import { RatedGallery } from "./rated-gallery";
import { useSvgRatings } from "../../components/svg-view";
import { IconPlus, IconTrophy } from "../../components/icons";

type SortKey = "overall" | "code" | "contest" | "tools" | "long_context" | "ttft" | "solve" | "speed" | "cache" | "cost";

const SORTS: { key: SortKey; label: string }[] = [
  { key: "overall", label: "综合" },
  { key: "code", label: "代码" },
  { key: "contest", label: "竞赛题" },
  { key: "tools", label: "工具调用" },
  { key: "long_context", label: "长上下文" },
  { key: "ttft", label: "首字延迟" },
  { key: "solve", label: "每题耗时" },
  { key: "speed", label: "速度" },
  { key: "cache", label: "缓存命中" },
  { key: "cost", label: "每题成本" },
];

function sortValue(row: BoardRow, key: SortKey): number | null {
  if (key === "ttft") return row.perf.ttft_p50_ms ?? null;
  if (key === "solve") return row.perf.solve_p50_ms ?? null;
  if (key === "speed") return row.perf.speed_p50_tps ?? null;
  if (key === "cache") return row.perf.session_cache_rate ?? null;
  if (key === "cost") return row.perf.cost_per_item ?? null;
  if (key === "overall") return row.composite.score;
  return row.categories[key]?.score ?? null;
}

// 首字延迟、每题耗时和成本越小越好，其余越大越好
const ASCENDING: SortKey[] = ["ttft", "solve", "cost"];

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

  // 点榜单的一行进入那次测评的详情页；点到行里的按钮、链接或正在选中文字时不跳；按住 Ctrl / ⌘ 在新标签页打开
  const openReport = (e: React.MouseEvent | React.KeyboardEvent, batchId: string) => {
    const target = e.target as HTMLElement;
    if (target.closest("a, button, input, select, textarea")) return;
    if (window.getSelection()?.toString()) return;
    const href = `/text/${batchId}`;
    if (e.ctrlKey || e.metaKey) window.open(href, "_blank");
    else router.push(href);
  };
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
  const [view, setView] = useState<"board" | "timeline" | "compare">("board");
  // 从榜单某一行点「趋势」时先看这个模型
  const [trendModel, setTrendModel] = useState("");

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
        // 榜单只列正式出榜的题库；全都标了不出榜时退回列出全部，免得下拉框是空的
        const usable = s.filter((x) => !x.error);
        const listed = usable.filter((x) => x.leaderboard !== false);
        const ok = listed.length ? listed : usable;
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

  const COLS = 14;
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
        <Link href="/text/new" className="btn btn-primary btn-gradient">
          <IconPlus size={15} />
          新建测评
        </Link>
      </div>

      <div className="tabs" role="tablist" style={{ marginBottom: 16 }}>
        {(
          [
            ["board", "榜单"],
            ["timeline", "历史趋势"],
            ["compare", "模型对比"],
          ] as const
        ).map(([key, text]) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={view === key}
            className={"tab" + (view === key ? " active" : "")}
            onClick={() => setView(key)}
          >
            {text}
          </button>
        ))}
      </div>

      {error ? <div className="alert alert-error">{error}</div> : null}

      {view !== "board" ? (
        <TimelineView
          key={view}
          suites={suites}
          suiteId={suiteId}
          onSuite={(id) => {
            setSuiteId(id);
            setVersion("");
            setTrendModel("");
          }}
          compare={view === "compare"}
          model={trendModel}
        />
      ) : (
        <>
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
            <Link href="/text/new" className="btn btn-primary btn-gradient">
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
                  <th className="num">竞赛题</th>
                  <th className="num">工具调用</th>
                  <th className="num">长上下文</th>
                  <th className="num">首字延迟</th>
                  <th className="num" title="代码题和竞赛题每次回答从发出请求到回答结束的时间（含思考），取中位数">
                    每题耗时
                  </th>
                  <th className="num">速度</th>
                  <th className="num" title="工具调用多轮对话里，第 2 轮起重发的输入有多少命中了缓存。只做参考，不计分">
                    缓存命中
                  </th>
                  <th className="num">每题成本</th>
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
                  const long = row.categories.long_context;
                  return (
                    <Fragment key={row.score_id}>
                      {separator}
                      <tr
                        className="row-link"
                        style={row.stale ? { opacity: 0.55 } : undefined}
                        title="点击查看这次测评的详情"
                        tabIndex={0}
                        onClick={(e) => openReport(e, row.batch_id)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") openReport(e, row.batch_id);
                        }}
                      >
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
                          <Score c={row.categories.contest} />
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
                        <td className="num">{solveTimeText(row.perf.solve_p50_ms)}</td>
                        <td className="num">{fmt(row.perf.speed_p50_tps, 1, " t/s")}</td>
                        <td className="num">{cacheRateText(row.perf.session_cache_rate)}</td>
                        <td className="num">{fmt(row.perf.cost_per_item, 4)}</td>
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
                            {tier === "full" ? (
                              <button
                                type="button"
                                className="btn btn-sm"
                                onClick={() => {
                                  setTrendModel(row.canonical_model);
                                  setView("timeline");
                                }}
                              >
                                趋势
                              </button>
                            ) : null}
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
                                    <th className="num">竞赛题</th>
                                    <th className="num">工具调用</th>
                                    <th className="num">长上下文</th>
                                  </tr>
                                </thead>
                                <tbody>
                                  {history[row.score_id].map((h) => (
                                    <tr
                                      key={h.score_id}
                                      className="row-link"
                                      title="点击查看这次测评的详情"
                                      onClick={(e) => openReport(e, h.batch_id)}
                                    >
                                      <td>
                                        <Link href={`/text/${h.batch_id}`}>{when(h.created_at)}</Link>
                                      </td>
                                      <td className="num">{fmt(h.categories.code?.score, 1)}</td>
                                      <td className="num">{fmt(h.categories.contest?.score, 1)}</td>
                                      <td className="num">{fmt(h.categories.tools?.score, 1)}</td>
                                      <td className="num">{fmt(h.categories.long_context?.score, 1)}</td>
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
        </>
      )}
    </div>
  );
}
