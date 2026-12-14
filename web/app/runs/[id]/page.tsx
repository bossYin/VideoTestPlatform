"use client";

import { useCallback, useEffect, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import {
  api,
  ApiError,
  BatchDetail,
  JobRow,
  formatMs,
  statusLabel,
} from "../../../lib/api";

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
  }, [batchId, refresh]);

  const summary = detail?.summary || {};
  const total = Number(summary.total || 0);
  const done =
    Number(summary.succeeded || 0) +
    Number(summary.failed || 0) +
    Number(summary.timeout || 0) +
    Number(summary.cancelled || 0);
  const percent = total ? Math.round((done / total) * 100) : 0;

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
        <div>
          <span className={"badge " + (connected ? "badge-ok" : "badge-pending")}>
            {connected ? "实时更新中" : "未连接"}
          </span>
          <button
            className="btn"
            style={{ marginLeft: 12 }}
            onClick={() => router.push("/compare?batch=" + batchId)}
          >
            对比
          </button>
          <button
            className="btn"
            style={{ marginLeft: 8 }}
            onClick={() => router.push("/workbench")}
          >
            新建测试
          </button>
        </div>
      </div>

      <div className="card">
        <div style={{ display: "flex", justifyContent: "space-between", marginBottom: 8 }}>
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

      <div style={{ height: 16 }} />

      <div className="job-grid">
        {detail.jobs.map((job) => (
          <div className="job-card" key={job.id}>
            <div className="job-media">
              {job.video_url ? (
                <video src={job.video_url} controls muted loop playsInline preload="metadata" />
              ) : (
                <div className="job-placeholder">{statusLabel(job.status)}</div>
              )}
            </div>
            <div className="job-body">
              <div style={{ display: "flex", justifyContent: "space-between" }}>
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
              {job.error_msg ? (
                <div className="job-meta" style={{ color: "#b91c1c" }}>
                  {job.error_code}: {job.error_msg}
                </div>
              ) : null}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}