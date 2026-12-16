"use client";

import { useCallback, useEffect, useState } from "react";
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
        <p className="muted">加载中…</p>
      </div>
    );
  }

  return (
    <div className="shell">
      <div className="topbar">
        <div>
          <div className="brand">{detail.batch.name}</div>
          <div className="muted">
            {detail.batch.created_by || "-"} · {detail.batch.created_at.replace("T", " ").slice(0, 19)}
          </div>
        </div>
        <div className="topbar-actions">
          <span className={"badge " + (connected ? "badge-ok" : "badge-pending")}>
            {connected ? "实时更新中" : "未连接"}
          </span>
          {detail.batch.status === "running" ? (
            <button className="btn btn-danger" onClick={cancelBatch}>
              取消批次
            </button>
          ) : null}
          <button
            className="btn"
            onClick={() => router.push("/runs")}
          >
            返回历史批次
          </button>
          <button
            className="btn"
            onClick={() => router.push("/compare?batch=" + batchId)}
          >
            对比
          </button>
          <a className="btn" href={"/api/batches/" + batchId + "/export.xlsx"}>
            导出 Excel
          </a>
          <button
            className="btn"
            onClick={() => router.push("/workbench")}
          >
            新建测试
          </button>
        </div>
      </div>

      {actionMsg ? <div className="alert alert-info">{actionMsg}</div> : null}

      <div className="card">
        <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: 8, marginBottom: 10 }}>
          <strong>
            {done} / {total}
          </strong>
          <span className="muted">
            排队 {Number(summary.pending || 0) + Number(summary.queued || 0)} · 生成中{" "}
            {Number(summary.submitted || 0) + Number(summary.running || 0) + Number(summary.downloading || 0)} · 成功{" "}
            {Number(summary.succeeded || 0)} · 失败{" "}
            {Number(summary.failed || 0) + Number(summary.timeout || 0)}
          </span>
        </div>
        <div className="progress">
          <div style={{ width: percent + "%" }} />
        </div>
      </div>

      {prompt ? (
        <>
          <div style={{ height: 16 }} />
          <div className="card">
            <div className="section-title">本批提示词</div>
            <div className="batch-prompt" title={prompt}>
              {prompt}
            </div>
          </div>
        </>
      ) : null}

      {detail.refs && detail.refs.length > 0 ? (
        <>
          <div style={{ height: 16 }} />
          <div className="card">
            <div className="section-title">本批参考素材（{detail.refs.length}）</div>
            <div className="ref-list">
              {detail.refs.map((ref, i) => (
                <a
                  className="ref-item"
                  key={ref.key + ref.role}
                  href={ref.url || undefined}
                  target="_blank"
                  rel="noreferrer"
                  style={{ textDecoration: "none", color: "inherit" }}
                >
                  {ref.kind === "video" ? (
                    <video src={ref.url || undefined} muted playsInline preload="metadata" />
                  ) : (
                    <img src={ref.url || undefined} alt={ref.name || "参考图"} />
                  )}
                  <div className="ref-body">
                    <strong>
                      {(ref.kind === "video" ? "视频" : "图片") +
                        (detail.refs!.slice(0, i + 1).filter((r) => r.kind === ref.kind).length)} · {REF_ROLE_LABELS[ref.role] || ref.role}
                    </strong>
                    <span className="muted" style={{ wordBreak: "break-all" }}>{ref.name || "-"}</span>
                  </div>
                </a>
              ))}
            </div>
          </div>
        </>
      ) : null}

      <div style={{ height: 16 }} />

      <div className="job-grid">
        {detail.jobs.map((job) => (
          <div
            className="job-card"
            key={job.id}
            style={{ cursor: "pointer" }}
            onClick={() => openJob(job.id)}
          >
            <div className="job-media">
              {job.video_url ? (
                <video src={job.video_url} controls muted loop playsInline preload="metadata" />
              ) : (
                <div className="job-placeholder">{statusLabel(job.status)}</div>
              )}
            </div>
            <div className="job-body">
              <div className="job-head">
                <span className="job-name">
                  {job.provider} · {job.model}
                </span>
                <span
                  className={
                    "badge " +
                    (job.status === "succeeded"
                      ? "badge-ok"
                      : job.status === "failed" || job.status === "timeout"
                      ? "badge-bad"
                      : "badge-running")
                  }
                >
                  {statusLabel(job.status)}
                </span>
              </div>
              <div className="job-meta">
                {job.ratio} · {job.duration}s · {job.resolution || "-"} · {phaseText(job)}
              </div>
              {job.verdict ? (
                <div className="job-meta">
                  <span className={"level-dot dot-" + job.verdict} />
                  检测 {job.verdict === "green" ? "绿" : job.verdict === "red" ? "红" : "黄"} · {job.score} 分
                </div>
              ) : null}
              {job.error_msg ? (
                <div className="job-error">
                  {job.error_code}: {job.error_msg}
                </div>
              ) : null}
              {job.status === "failed" || job.status === "timeout" || job.status === "cancelled" ? (
                <button
                  className="btn btn-sm"
                  style={{ marginTop: 8 }}
                  onClick={(e) => {
                    e.stopPropagation();
                    retryJob(job.id);
                  }}
                >
                  重试
                </button>
              ) : null}
            </div>
          </div>
        ))}
      </div>

      {openId ? (
        <>
          <div className="drawer-mask" onClick={closeDrawer} />
          <div className="drawer">
            <div className="drawer-head">
              <h2 className="section-title">任务详情</h2>
              <button className="btn" onClick={closeDrawer}>
                关闭
              </button>
            </div>

            {drawerError ? <div className="alert alert-error">{drawerError}</div> : null}

            {jobDetail ? (
              <>
                {jobDetail.assets
                  .filter((asset) => asset.kind === "video")
                  .map((asset) => (
                    <video
                      key={asset.id}
                      src={asset.url}
                      controls
                      muted
                      loop
                      playsInline
                      style={{ width: "100%", maxHeight: "52vh", borderRadius: 10, background: "#000", display: "block" }}
                    />
                  ))}

                <div className="muted" style={{ margin: "10px 0 4px" }}>
                  {jobDetail.provider} · {jobDetail.model} · {jobDetail.ratio} ·{" "}
                  {jobDetail.duration}s · {jobDetail.resolution || "-"}
                </div>
                {jobDetail.references && jobDetail.references.length ? (
                  <div className="muted" style={{ marginBottom: 4 }}>
                    参考素材：
                    {jobDetail.references.map((ref, index) => (
                      <a key={index} href={ref.url} target="_blank" rel="noreferrer" style={{ marginRight: 8 }}>
                        {REF_ROLE_LABELS[ref.role] || ref.role} · {ref.name}
                      </a>
                    ))}
                  </div>
                ) : null}
                <div className="muted" style={{ marginBottom: 12 }}>
                  {jobDetail.assets
                    .filter((asset) => asset.kind === "video")
                    .map((asset) => (
                      <span key={asset.id}>
                        {asset.width}x{asset.height} ·{" "}
                        {asset.bit_rate ? (asset.bit_rate / 1_000_000).toFixed(2) + " Mbps" : "-"} ·{" "}
                        {asset.bytes ? (asset.bytes / 1024 / 1024).toFixed(2) + " MB" : "-"}
                      </span>
                    ))}
                </div>

                <div className="section-title" style={{ marginTop: 8 }}>检测结果</div>
                {jobDetail.inspection ? (
                  <div>
                    <span
                      className={
                        "badge " +
                        (jobDetail.inspection.verdict === "green"
                          ? "badge-ok"
                          : jobDetail.inspection.verdict === "red"
                          ? "badge-bad"
                          : "badge-warn")
                      }
                    >
                      {jobDetail.inspection.verdict === "green"
                        ? "绿"
                        : jobDetail.inspection.verdict === "red"
                        ? "红"
                        : "黄"}{" "}
                      · {jobDetail.inspection.score} 分
                    </span>
                    {jobDetail.inspection.checks.map((check) => (
                      <div className="check-row" key={check.key}>
                        <div className="check-title">
                          <span>
                            <span
                              className={
                                "level-dot dot-" +
                                (check.level === "pass" && /跳过|仅记录|不足|未配置/.test(check.detail || "")
                                  ? "skip"
                                  : check.level)
                              }
                            />
                            {check.title}
                          </span>
                          <span className="muted" style={{ fontWeight: 500 }}>
                            {check.level === "fail"
                              ? "异常"
                              : check.level === "warn"
                              ? "留意"
                              : /跳过|仅记录|不足|未配置/.test(check.detail || "")
                              ? "未检测"
                              : "通过"}
                          </span>
                        </div>
                        <div className="muted" style={{ marginTop: 3 }}>
                          {check.detail}
                        </div>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="muted">还没有检测结果</p>
                )}

                <div className="section-title" style={{ marginTop: 18 }}>
                  人工评分
                </div>
                {DIM_LABELS.map(([key, label]) => (
                  <div
                    key={key}
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      flexWrap: "wrap",
                      gap: 8,
                      marginBottom: 10,
                    }}
                  >
                    <span style={{ fontSize: 13 }}>{label}</span>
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
                  style={{ minHeight: 64 }}
                />
                <button
                  className="btn btn-primary"
                  style={{ marginTop: 10, width: "100%" }}
                  disabled={saving}
                  onClick={saveReview}
                >
                  {saving ? "保存中…" : "保存评分"}
                </button>
              </>
            ) : (
              <p className="muted">加载中…</p>
            )}
          </div>
        </>
      ) : null}
    </div>
  );
}
