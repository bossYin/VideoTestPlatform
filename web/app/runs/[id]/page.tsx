"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import {
  api,
  ApiError,
  BatchDetail,
  JobDetail,
  JobRow,
  Review,
  formatMs,
  REF_ROLE_LABELS,
  statusLabel,
} from "../../../lib/api";
import {
  IconArrowLeft,
  IconColumns,
  IconDownload,
  IconRefresh,
  IconStop,
  IconX,
} from "../../../components/icons";

const DIM_LABELS: Array<[string, string]> = [
  ["quality", "画面质量"],
  ["motion", "动作自然"],
  ["consistency", "主体一致"],
  ["usable", "可用性"],
];

type JobEvent = {
  job_id: string;
  status: string;
  latency_ms: number | null;
  submitted_at: string | null;
  error_code: string | null;
};

export default function RunPage() {
  const params = useParams();
  const batchId = String(params.id || "");
  const router = useRouter();
  const [detail, setDetail] = useState<BatchDetail | null>(null);
  const [error, setError] = useState("");
  const [connected, setConnected] = useState(false);
  const [now, setNow] = useState(Date.now());
  const [openId, setOpenId] = useState<string | null>(null);
  const [jobDetail, setJobDetail] = useState<JobDetail | null>(null);
  const [drawerError, setDrawerError] = useState("");
  const [dims, setDims] = useState<Record<string, number>>({
    quality: 3,
    motion: 3,
    consistency: 3,
    usable: 3,
  });
  const [comment, setComment] = useState("");
  const [saving, setSaving] = useState(false);
  const [sseKey, setSseKey] = useState(0);
  const [actionMsg, setActionMsg] = useState("");

  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);

  function phaseText(job: JobRow): string {
    if (job.status === "pending" || job.status === "queued") return "排队中";
    const start = job.submitted_at || job.created_at;
    const elapsed = start ? now - Date.parse(start) : 0;
    if (job.status === "submitted" || job.status === "running") {
      return "生成中 " + formatMs(elapsed);
    }
    if (job.status === "downloading") return "下载中 " + formatMs(elapsed);
    return "耗时 " + formatMs(job.latency_ms);
  }

  const refresh = useCallback(async () => {
    try {
      const data = await api<BatchDetail>("/api/batches/" + batchId);
      setDetail(data);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        router.replace("/login");
        return;
      }
      setError(err instanceof ApiError ? err.message : "加载失败");
    }
  }, [batchId, router]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  useEffect(() => {
    if (!batchId) return;
    const source = new EventSource("/api/events?batch_id=" + batchId);

    source.onopen = () => setConnected(true);
    source.onerror = () => setConnected(false);

    source.addEventListener("job.updated", (event) => {
      const payload = JSON.parse((event as MessageEvent).data) as JobEvent;
      setDetail((prev) => {
        if (!prev) return prev;
        return {
          ...prev,
          jobs: prev.jobs.map((job) =>
            job.id === payload.job_id
              ? {
                  ...job,
                  status: payload.status,
                  latency_ms: payload.latency_ms,
                  submitted_at: payload.submitted_at || job.submitted_at,
                  error_code: payload.error_code,
                }
              : job
          ),
        };
      });
      if (
        payload.status === "succeeded" ||
        payload.status === "failed" ||
        payload.status === "timeout"
      ) {
        refresh();
      }
    });

    source.addEventListener("batch.updated", () => {
      refresh();
      source.close();
    });

    return () => source.close();
  }, [batchId, refresh, sseKey]);

  async function cancelBatch() {
    if (!window.confirm("取消后未完成的任务都不再提交或查询。已经提交到平台的任务，平台那边可能仍会生成并扣费。确定取消？")) {
      return;
    }
    try {
      const result = await api<{ cancelled_jobs: number }>("/api/batches/" + batchId + "/cancel", {
        method: "POST",
      });
      setActionMsg("已取消 " + result.cancelled_jobs + " 个未完成任务");
      await refresh();
    } catch (err) {
      setActionMsg(err instanceof ApiError ? err.message : "取消失败");
    }
  }

  async function retryJob(id: string) {
    if (!window.confirm("重试会重新提交一次，会再次计费。确定重试？")) return;
    try {
      await api("/api/jobs/" + id + "/retry", { method: "POST" });
      setActionMsg("已重新排队");
      await refresh();
      setSseKey((v) => v + 1);
    } catch (err) {
      setActionMsg(err instanceof ApiError ? err.message : "重试失败");
    }
  }

  async function openJob(id: string) {
    setOpenId(id);
    setJobDetail(null);
    setDrawerError("");
    try {
      const data = await api<JobDetail>("/api/jobs/" + id);
      setJobDetail(data);
      setDims(data.review?.dims || { quality: 3, motion: 3, consistency: 3, usable: 3 });
      setComment(data.review?.comment || "");
    } catch (err) {
      setDrawerError(err instanceof ApiError ? err.message : "加载失败");
    }
  }

  async function saveToLibrary() {
    if (!openId) return;
    const title = window.prompt("给这条提示词起个标题（素材和规格会一起存）", "");
    if (!title?.trim()) return;
    setDrawerError("");
    try {
      await api("/api/prompts/from-job", { method: "POST", body: JSON.stringify({ job_id: openId, title: title.trim() }) });
      setActionMsg("已把「" + title.trim() + "」存入提示词库，新建测试时可以直接选");
      closeDrawer();
    } catch (err) {
      setDrawerError(err instanceof ApiError ? err.message : "保存失败");
    }
  }

  function closeDrawer() {
    setOpenId(null);
    setJobDetail(null);
  }

  async function saveReview() {
    if (!openId) return;
    setSaving(true);
    setDrawerError("");
    try {
      const review = await api<Review>("/api/jobs/" + openId + "/review", {
        method: "POST",
        body: JSON.stringify({ dims, comment }),
      });
      setJobDetail((prev) => (prev ? { ...prev, review } : prev));
    } catch (err) {
      setDrawerError(err instanceof ApiError ? err.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }

  const summary = detail?.summary || {};
  const total = Number(summary.total || 0);
  const done =
    Number(summary.succeeded || 0) +
    Number(summary.failed || 0) +
    Number(summary.timeout || 0) +
    Number(summary.cancelled || 0);
  const percent = total ? Math.round((done / total) * 100) : 0;
  const prompt = detail?.prompt?.trim() || "";

  const nQueued = Number(summary.pending || 0) + Number(summary.queued || 0);
  const nRunning =
    Number(summary.submitted || 0) + Number(summary.running || 0) + Number(summary.downloading || 0);
  const nOk = Number(summary.succeeded || 0);
  const nBad = Number(summary.failed || 0) + Number(summary.timeout || 0);
  const pct = (n: number) => (total ? (n / total) * 100 : 0) + "%";

  function jobBadge(status: string): string {
    if (status === "succeeded") return "badge badge-ok";
    if (status === "failed" || status === "timeout") return "badge badge-bad";
    if (status === "pending" || status === "queued" || status === "cancelled") return "badge badge-pending";
    return "badge badge-running";
  }

  const verdictText = (v: string) => (v === "green" ? "绿" : v === "red" ? "红" : "黄");

  if (error) {
    return (
      <div className="shell">
        <div className="alert alert-error">{error}</div>
        <button className="btn" onClick={() => router.push("/workbench")}>
          返回工作台
        </button>
      </div>
    );
  }

  if (!detail) {
    return (
      <div className="shell">
        <div className="loading">
          <span className="spinner" />
          加载中…
        </div>
      </div>
    );
  }

  return (
    <div className="shell">
      <div className="topbar">
        <div>
          <div className="eyebrow">
            <Link href="/runs">
              <IconArrowLeft size={13} />
              历史批次
            </Link>
            <span>/</span>
            <span>任务墙</span>
          </div>
          <h1 className="brand">{detail.batch.name}</h1>
          <div className="muted" style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
            <span className={"badge " + (connected ? "badge-ok" : "badge-pending")}>
              {connected ? "实时更新中" : "未连接"}
            </span>
            <span>
              {detail.batch.created_by || "-"} · {detail.batch.created_at.replace("T", " ").slice(0, 19)}
            </span>
          </div>
        </div>
        <div className="topbar-actions">
          {detail.batch.status === "running" ? (
            <button className="btn btn-danger" onClick={cancelBatch}>
              <IconStop size={14} />
              取消批次
            </button>
          ) : null}
          <a className="btn" href={"/api/batches/" + batchId + "/export.xlsx"}>
            <IconDownload size={15} />
            导出 Excel
          </a>
          <button className="btn btn-primary" onClick={() => router.push("/compare?batch=" + batchId)}>
            <IconColumns size={15} />
            并排对比
          </button>
        </div>
      </div>

      {actionMsg ? <div className="alert alert-info">{actionMsg}</div> : null}

      <div className="stat-grid">
        <div className="stat">
          <div className="stat-label">总进度</div>
          <div className="stat-value">
            {percent}
            <small>%</small>
          </div>
          <div className="muted num" style={{ marginTop: 2 }}>
            {done} / {total} 已结束
          </div>
        </div>
        <div className="stat">
          <div className="stat-label">
            <span className="level-dot" style={{ background: "#8b8dff" }} />
            生成中
          </div>
          <div className="stat-value">{nRunning}</div>
          <div className="muted num" style={{ marginTop: 2 }}>
            排队 {nQueued}
          </div>
        </div>
        <div className="stat">
          <div className="stat-label">
            <span className="level-dot dot-pass" />
            成功
          </div>
          <div className="stat-value" style={{ color: "var(--success-text)" }}>
            {nOk}
          </div>
          <div className="muted num" style={{ marginTop: 2 }}>
            成功率 {done ? Math.round((nOk / done) * 100) : 0}%
          </div>
        </div>
        <div className="stat">
          <div className="stat-label">
            <span className="level-dot dot-fail" />
            失败 / 超时
          </div>
          <div className="stat-value" style={{ color: nBad ? "var(--danger-text)" : undefined }}>
            {nBad}
          </div>
          <div className="muted num" style={{ marginTop: 2 }}>
            {nBad ? "可在卡片上单独重试" : "暂无失败"}
          </div>
        </div>
      </div>

      <div className="card" style={{ marginTop: 12, padding: "16px 20px" }}>
        <div className="progress">
          <div className="seg-ok" style={{ width: pct(nOk) }} />
          <div className="seg-bad" style={{ width: pct(nBad) }} />
          <div className="seg-run" style={{ width: pct(nRunning) }} />
        </div>
        <div className="legend">
          <span>
            <i style={{ background: "var(--success)" }} />
            成功 {nOk}
          </span>
          <span>
            <i style={{ background: "var(--danger)" }} />
            失败 {nBad}
          </span>
          <span>
            <i style={{ background: "#8b8dff" }} />
            生成中 {nRunning}
          </span>
          <span>
            <i style={{ background: "var(--surface-3)", boxShadow: "inset 0 0 0 1px var(--border-strong)" }} />
            排队 {nQueued}
          </span>
        </div>
      </div>

      {prompt || (detail.refs && detail.refs.length > 0) ? (
        <div className="card" style={{ marginTop: 16 }}>
          {prompt ? (
            <>
              <div className="section-title">本批提示词</div>
              <div className="batch-prompt" title={prompt}>
                {prompt}
              </div>
            </>
          ) : null}
          {detail.refs && detail.refs.length > 0 ? (
            <div style={{ marginTop: prompt ? 18 : 0 }}>
              <div className="section-title" style={{ marginBottom: 0 }}>
                参考素材<span className="count">{detail.refs.length}</span>
              </div>
              <div className="ref-list">
                {detail.refs.map((ref, i) => (
                  <a
                    className="ref-item"
                    key={ref.key + ref.role}
                    href={ref.url || undefined}
                    target="_blank"
                    rel="noreferrer"
                  >
                    {ref.kind === "video" ? (
                      <video src={ref.url || undefined} muted playsInline preload="metadata" />
                    ) : (
                      // eslint-disable-next-line @next/next/no-img-element
                      <img src={ref.url || undefined} alt={ref.name || "参考图"} />
                    )}
                    <span className="ref-kind">
                      {(ref.kind === "video" ? "视频" : "图片") +
                        detail.refs!.slice(0, i + 1).filter((r) => r.kind === ref.kind).length}
                    </span>
                    <div className="ref-body">
                      <span className="ref-name">{REF_ROLE_LABELS[ref.role] || ref.role}</span>
                      <span className="muted" style={{ wordBreak: "break-all", fontSize: 12 }}>
                        {ref.name || "-"}
                      </span>
                    </div>
                  </a>
                ))}
              </div>
            </div>
          ) : null}
        </div>
      ) : null}

      {detail.questions?.length ? (
        <div className="card" style={{ marginTop: 16 }}>
          <div className="section-title">
            本批提示词<span className="count">{detail.questions.length}</span>
          </div>
          {detail.questions.map((q, i) => (
            <div className="prompt-item" key={i}>
              <div className="prompt-item-head">
                <strong>{q.title}</strong>
                {q.refs.length ? <span className="badge">{q.refs.length} 份素材</span> : null}
              </div>
              <div className="prompt-body">{q.prompt}</div>
            </div>
          ))}
        </div>
      ) : null}

      <div className="card-head" style={{ marginTop: 28 }}>
        <h2 className="section-title">
          生成结果<span className="count">{detail.jobs.length}</span>
        </h2>
        <span className="muted">点击卡片查看详情、检测结果与人工评分</span>
      </div>

      <div className="job-grid">
        {detail.jobs.map((job) => {
          const failed = job.status === "failed" || job.status === "timeout";
          const busy = ["submitted", "running", "downloading"].includes(job.status);
          return (
            <div className="job-card" key={job.id} onClick={() => openJob(job.id)}>
              <div className="job-media">
                {job.video_url ? (
                  <video src={job.video_url} controls muted loop playsInline preload="metadata" />
                ) : (
                  <div
                    className={"job-placeholder" + (busy ? " is-running" : "") + (failed ? " is-failed" : "")}
                  >
                    {busy ? <span className="spinner" /> : null}
                    {phaseText(job)}
                  </div>
                )}
                <div className="job-overlay">
                  <span className={jobBadge(job.status)}>{statusLabel(job.status)}</span>
                  {job.verdict ? (
                    <span className="verdict-pill">
                      <span className={"level-dot dot-" + job.verdict} />
                      {verdictText(job.verdict)} · {job.score}
                    </span>
                  ) : null}
                </div>
              </div>
              <div className="job-body">
                <div className="job-provider">{job.provider}</div>
                <div className="job-name">{job.model}</div>
                <div className="job-meta">
                  {job.question ? <span className="tag">{job.question}</span> : null}
                  <span className="tag">{job.ratio}</span>
                  <span className="tag">{job.duration}s</span>
                  <span className="tag">{job.resolution || "-"}</span>
                  {job.video_url || failed ? <span className="num">{phaseText(job)}</span> : null}
                </div>
                {job.error_msg ? (
                  <div className="job-error">
                    <strong>{job.error_code}</strong>：{job.error_msg}
                  </div>
                ) : null}
                {failed || job.status === "cancelled" ? (
                  <div className="job-foot">
                    <span />
                    <button
                      className="btn btn-sm"
                      onClick={(e) => {
                        e.stopPropagation();
                        retryJob(job.id);
                      }}
                    >
                      <IconRefresh size={13} />
                      重试
                    </button>
                  </div>
                ) : null}
              </div>
            </div>
          );
        })}
      </div>

      {openId ? (
        <>
          <div className="drawer-mask" onClick={closeDrawer} />
          <div className="drawer">
            <div className="drawer-head">
              <h2 className="section-title">任务详情</h2>
              <button className="btn btn-sm btn-ghost btn-icon" onClick={closeDrawer} aria-label="关闭">
                <IconX size={16} />
              </button>
            </div>

            {drawerError ? <div className="alert alert-error">{drawerError}</div> : null}

            {jobDetail ? (
              <>
                {jobDetail.assets
                  .filter((asset) => asset.kind === "video")
                  .map((asset) => (
                    <video key={asset.id} className="drawer-video" src={asset.url} controls muted loop playsInline />
                  ))}

                <div style={{ marginTop: 14 }}>
                  <div className="job-provider">{jobDetail.provider}</div>
                  <div className="job-name" style={{ fontSize: 16 }}>
                    {jobDetail.model}
                  </div>
                </div>

                <div className="kv">
                  <div>
                    <span>比例 / 时长</span>
                    <strong>
                      {jobDetail.ratio} · {jobDetail.duration}s
                    </strong>
                  </div>
                  <div>
                    <span>分辨率</span>
                    <strong>{jobDetail.resolution || "-"}</strong>
                  </div>
                  {jobDetail.assets
                    .filter((asset) => asset.kind === "video")
                    .slice(0, 1)
                    .map((asset) => [
                      <div key="wh">
                        <span>实际尺寸</span>
                        <strong>
                          {asset.width}×{asset.height}
                        </strong>
                      </div>,
                      <div key="br">
                        <span>码率</span>
                        <strong>{asset.bit_rate ? (asset.bit_rate / 1_000_000).toFixed(2) + " Mbps" : "-"}</strong>
                      </div>,
                      <div key="sz">
                        <span>文件大小</span>
                        <strong>{asset.bytes ? (asset.bytes / 1024 / 1024).toFixed(2) + " MB" : "-"}</strong>
                      </div>,
                    ])}
                </div>

                {jobDetail.references && jobDetail.references.length ? (
                  <div className="muted" style={{ marginTop: 12 }}>
                    参考素材：
                    {jobDetail.references.map((ref, index) => (
                      <a key={index} href={ref.url} target="_blank" rel="noreferrer" style={{ marginRight: 10 }}>
                        {REF_ROLE_LABELS[ref.role] || ref.role} · {ref.name}
                      </a>
                    ))}
                  </div>
                ) : null}

                <div className="drawer-section">
                  <div className="card-head">
                    <h3 className="section-title">提示词</h3>
                    <button className="btn btn-sm" onClick={saveToLibrary}>
                      存入提示词库
                    </button>
                  </div>
                  <div className="batch-prompt" title={jobDetail.prompt}>
                    {jobDetail.prompt}
                  </div>
                </div>

                <div className="drawer-section">
                  <div className="section-title">自动检测</div>
                  {jobDetail.inspection ? (
                    <>
                      <div className={"verdict-banner " + jobDetail.inspection.verdict}>
                        <span className="score-big">
                          {jobDetail.inspection.score}
                          <small>分</small>
                        </span>
                        <span style={{ fontWeight: 600 }}>
                          结论：{verdictText(jobDetail.inspection.verdict)}
                        </span>
                      </div>
                      <div className="check-list">
                        {jobDetail.inspection.checks.map((check) => {
                          const skipped =
                            check.level === "pass" && /跳过|仅记录|不足|未配置/.test(check.detail || "");
                          return (
                            <div className="check-row" key={check.key}>
                              <div className="check-title">
                                <span>
                                  <span className={"level-dot dot-" + (skipped ? "skip" : check.level)} />
                                  {check.title}
                                </span>
                                <span className="muted" style={{ fontWeight: 500 }}>
                                  {check.level === "fail"
                                    ? "异常"
                                    : check.level === "warn"
                                    ? "留意"
                                    : skipped
                                    ? "未检测"
                                    : "通过"}
                                </span>
                              </div>
                              <div className="muted" style={{ marginTop: 3, paddingLeft: 14 }}>
                                {check.detail}
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    </>
                  ) : (
                    <p className="muted">还没有检测结果</p>
                  )}
                </div>

                <div className="drawer-section">
                  <div className="section-title">人工评分</div>
                  {DIM_LABELS.map(([key, label]) => (
                    <div className="rate-row" key={key}>
                      <span>{label}</span>
                      <span className="stars">
                        {[1, 2, 3, 4, 5].map((value) => (
                          <button
                            key={value}
                            className={"star" + (dims[key] === value ? " active" : "")}
                            onClick={() => setDims({ ...dims, [key]: value })}
                          >
                            {value}
                          </button>
                        ))}
                      </span>
                    </div>
                  ))}
                  <textarea
                    value={comment}
                    onChange={(event) => setComment(event.target.value)}
                    placeholder="备注，例如第 2 秒手部轻微形变"
                    style={{ minHeight: 72, marginTop: 12 }}
                  />
                  <button
                    className="btn btn-primary btn-block"
                    style={{ marginTop: 12, height: 40 }}
                    disabled={saving}
                    onClick={saveReview}
                  >
                    {saving ? "保存中…" : "保存评分"}
                  </button>
                </div>
              </>
            ) : (
              <div className="loading">
                <span className="spinner" />
                加载中…
              </div>
            )}
          </div>
        </>
      ) : null}
    </div>
  );
}
