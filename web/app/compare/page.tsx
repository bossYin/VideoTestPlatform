"use client";

import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams, useRouter } from "next/navigation";
import { api, ApiError, BatchDetail, BILLING_LABELS, formatMs, summarizeChecks } from "../../lib/api";

const VERDICT_LABELS: Record<string, string> = { green: "绿", yellow: "黄", red: "红" };

function CompareInner() {
  const search = useSearchParams();
  const batchId = search.get("batch") || "";
  const router = useRouter();

  const [detail, setDetail] = useState<BatchDetail | null>(null);
  const [error, setError] = useState("");
  const [selected, setSelected] = useState<string[]>([]);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1);
  const [muted, setMuted] = useState(true);
  const [zoom, setZoom] = useState(false);
  const [time, setTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const refs = useRef<Array<HTMLVideoElement | null>>([]);

  useEffect(() => {
    if (!batchId) {
      setError("缺少批次参数");
      return;
    }
    api<BatchDetail>("/api/batches/" + batchId)
      .then((data) => {
        setDetail(data);
        const ready = data.jobs.filter((job) => job.status === "succeeded" && job.video_url);
        setSelected(ready.slice(0, 2).map((job) => job.id));
      })
      .catch((err) => {
        if (err instanceof ApiError && err.status === 401) {
          router.replace("/login");
          return;
        }
        setError(err instanceof ApiError ? err.message : "加载失败");
      });
  }, [batchId, router]);

  const readyJobs = useMemo(
    () => (detail ? detail.jobs.filter((job) => job.status === "succeeded" && job.video_url) : []),
    [detail]
  );

  const chosen = useMemo(
    () => readyJobs.filter((job) => selected.includes(job.id)),
    [readyJobs, selected]
  );

  useEffect(() => {
    setTime(0);
    setDuration(0);
    setPlaying(false);
  }, [selected.join(",")]);

  function toggleJob(id: string) {
    setSelected((prev) => {
      if (prev.includes(id)) return prev.filter((value) => value !== id);
      if (prev.length >= 4) return prev;
      return [...prev, id];
    });
  }

  function seekAll(value: number) {
    refs.current.forEach((video) => {
      if (video) video.currentTime = value;
    });
    setTime(value);
  }

  async function playAll() {
    const players = refs.current.filter(Boolean) as HTMLVideoElement[];
    if (players.length === 0) return;
    players.forEach((video) => video.play().catch(() => undefined));
    setPlaying(true);
  }

  function pauseAll() {
    refs.current.forEach((video) => video && video.pause());
    setPlaying(false);
  }

  function step(direction: number) {
    const master = refs.current[0];
    if (!master) return;
    seekAll(Math.max(0, Math.min(master.currentTime + direction / 24, master.duration || 0)));
  }

  function changeSpeed(value: number) {
    refs.current.forEach((video) => {
      if (video) video.playbackRate = value;
    });
    setSpeed(value);
  }

  function onMasterTime(index: number) {
    const master = refs.current[0];
    if (!master || index !== 0) return;
    setTime(master.currentTime);
    refs.current.forEach((video, i) => {
      if (video && i > 0 && Math.abs(video.currentTime - master.currentTime) > 0.12) {
        video.currentTime = master.currentTime;
      }
    });
  }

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
          <h1 className="title">对比 · {detail.batch.name}</h1>
          <div className="muted">已选 {chosen.length} / 4，最多同时对比 4 条</div>
        </div>
        <div className="topbar-actions">
          <a className="btn" href={"/api/batches/" + batchId + "/export.xlsx"}>
            导出 Excel
          </a>
          <button className="btn" onClick={() => router.push("/runs/" + batchId)}>
            返回任务墙
          </button>
        </div>
      </div>

      {detail.prompt?.trim() ? (
        <>
          <div className="card">
            <div className="section-title">本批提示词</div>
            <div className="batch-prompt" title={detail.prompt.trim()}>
              {detail.prompt.trim()}
            </div>
          </div>
          <div style={{ height: 16 }} />
        </>
      ) : null}

      <div className="card">
        <div className="section-title">选择视频</div>
        <div className="chip-row">
          {readyJobs.map((job) => (
            <span
              key={job.id}
              className={"chip" + (selected.includes(job.id) ? " active" : "")}
              onClick={() => toggleJob(job.id)}
            >
              {job.provider} · {job.model}
            </span>
          ))}
          {readyJobs.length === 0 ? <span className="muted">本批次还没有可播放的视频</span> : null}
        </div>
      </div>

      <div style={{ height: 16 }} />

      {chosen.length > 0 ? (
        <div className="card">
          <div className="compare-controls" style={{ marginBottom: 12 }}>
            <button className="btn btn-primary" onClick={playing ? pauseAll : playAll}>
              {playing ? "暂停" : "播放"}
            </button>
            <button className="btn" onClick={() => step(-1)}>
              -1 帧
            </button>
            <button className="btn" onClick={() => step(1)}>
              +1 帧
            </button>
            <button className="btn" onClick={() => changeSpeed(0.25)}>
              0.25x
            </button>
            <button className="btn" onClick={() => changeSpeed(0.5)}>
              0.5x
            </button>
            <button className="btn" onClick={() => changeSpeed(1)}>
              1x
            </button>
            <button className="btn" onClick={() => setMuted((prev) => !prev)}>
              {muted ? "取消静音" : "静音"}
            </button>
            <button className="btn" onClick={() => setZoom((prev) => !prev)}>
              {zoom ? "取消放大" : "局部放大"}
            </button>
            <span className="muted">
              {time.toFixed(2)}s / {duration ? duration.toFixed(2) : "-"}s · {speed}x
            </span>
          </div>

          <input
            type="range"
            min={0}
            max={duration || 0}
            step={0.01}
            value={time}
            onChange={(event) => seekAll(Number(event.target.value))}
            className="seek"
          />

          <div className="compare-grid" data-count={chosen.length}>
            {chosen.map((job, index) => (
              <div className="compare-cell" key={job.id}>
                <span className="compare-label">
                  {job.provider} · {job.model}
                </span>
                <video
                  ref={(element) => {
                    refs.current[index] = element;
                  }}
                  src={job.video_url || undefined}
                  muted={muted}
                  playsInline
                  preload="metadata"
                  style={{ transform: zoom ? "scale(2)" : "scale(1)" }}
                  onTimeUpdate={() => onMasterTime(index)}
                  onLoadedMetadata={(event) => {
                    if (index === 0) setDuration(event.currentTarget.duration);
                  }}
                  onEnded={() => {
                    if (index === 0) setPlaying(false);
                  }}
                />
              </div>
            ))}
          </div>
        </div>
      ) : null}

      <div style={{ height: 16 }} />

      {chosen.length > 0 ? (
        <div className="card">
          <div className="section-title">检测总结</div>
          <div
            className="summary-grid"
            style={{ gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))" }}
          >
            {chosen.map((job) => {
              const sum = summarizeChecks(job.checks);
              return (
                <div className="check-summary" key={job.id}>
                  <div className="check-summary-head">
                    {job.provider} · {job.model}
                  </div>
                  <div style={{ display: "flex", alignItems: "center", gap: 6, marginBottom: 6 }}>
                    {job.verdict ? <span className={"level-dot dot-" + job.verdict} /> : null}
                    <span>
                      {job.verdict ? "结论 " + (VERDICT_LABELS[job.verdict] || job.verdict) : "未检测"}
                      {job.score != null ? " · " + job.score + " 分" : ""}
                    </span>
                  </div>
                  <div className={"check-summary-text" + (sum.fail.length ? " bad" : sum.warn.length ? " warn" : "")}>
                    {sum.text}
                  </div>
                  {[...sum.fail, ...sum.warn].map((c) => (
                    <div className="check-line" key={c.key}>
                      <span className={"level-dot dot-" + c.level} />
                      <span>
                        <strong>{c.title}</strong>：{c.detail}
                      </span>
                    </div>
                  ))}
                  {sum.passed.length ? (
                    <div className="check-group">
                      <div className="muted">已通过</div>
                      {sum.passed.map((c) => (
                        <div className="check-line" key={c.key}>
                          <span className="level-dot dot-pass" />
                          <span>
                            {c.title}：{c.detail}
                          </span>
                        </div>
                      ))}
                    </div>
                  ) : null}
                  {sum.skipped.length ? (
                    <div className="check-group muted">
                      未检测：{sum.skipped.map((c) => c.title).join("、")}
                    </div>
                  ) : null}
                </div>
              );
            })}
          </div>
        </div>
      ) : null}

      <div style={{ height: 16 }} />

      <div className="card">
        <div className="section-title">元数据对比</div>
        <div className="table-wrap">
        <table className="meta-table">
          <thead>
            <tr>
              <th>平台</th>
              <th>模型</th>
              <th>比例</th>
              <th>时长</th>
              <th>分辨率</th>
              <th>耗时</th>
              <th>计费方式</th>
            </tr>
          </thead>
          <tbody>
            {chosen.map((job) => (
              <tr key={job.id}>
                <td>{job.provider}</td>
                <td>{job.model}</td>
                <td>{job.ratio}</td>
                <td>{job.duration}s</td>
                <td>{job.resolution || "-"}</td>
                <td>{formatMs(job.latency_ms)}</td>
                <td>{job.billing ? BILLING_LABELS[job.billing] : "-"}</td>
              </tr>
            ))}
          </tbody>
        </table>
        </div>
      </div>
    </div>
  );
}

export default function ComparePage() {
  return (
    <Suspense fallback={<div className="shell"><p className="muted">加载中…</p></div>}>
      <CompareInner />
    </Suspense>
  );
}