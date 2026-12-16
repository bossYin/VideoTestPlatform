"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { api, ApiError } from "../../../lib/api";
import {
  batchStatusBadge,
  batchStatusLabel,
  Channel,
  fmt,
  LEVEL_LABELS,
  levelBadge,
  partBadge,
  TextReport,
  TOKENIZER_LABELS,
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
                    {c.is_reference ? <span className="tag" style={{ marginLeft: 6 }}>参照</span> : null}
                  </td>
                  {probes.map((p) => {
                    const row = byProbe.get(p);
                    if (!row) return <td key={p} className="num muted">-</td>;
                    const diff = row.diff;
                    return (
                      <td key={p} className="num">
                        {row.target ?? "-"}
                        {diff ? (
                          <span style={{ color: "var(--danger-text)", marginLeft: 4 }}>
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
      await api("/api/text/batches/" + params.id + "/cancel", { method: "POST" });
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
              题库 {report.suite_id}（版本 {report.suite_version}）· {report.tier === "full" ? "完整档" : "快速档"} ·{" "}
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
                        {c.progress.total > (c.progress.succeeded || 0) + (c.progress.failed || 0) + (c.progress.cancelled || 0) ? (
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

          <TokenizerTable channels={report.channels} />
        </>
      )}
    </div>
  );
}
