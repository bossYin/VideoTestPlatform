"use client";

import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useSearchParams, useRouter } from "next/navigation";
import { api, ApiError, BatchDetail, BILLING_LABELS, formatMs, summarizeChecks } from "../../lib/api";
import {
  IconArrowLeft,
  IconColumns,
  IconDownload,
  IconMute,
  IconPause,
  IconPlay,
  IconStepBack,
  IconStepForward,
  IconVolume,
  IconZoom,
} from "../../components/icons";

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
  // 放大后的平移量（占画面自身尺寸的百分比），所有画面同步
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [dragging, setDragging] = useState(false);
  const dragRef = useRef<{ startX: number; startY: number; panX: number; panY: number; w: number; h: number } | null>(
    null
  );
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

  const ZOOM = 2;
  const PAN_LIMIT = ((1 - 1 / ZOOM) / 2) * 100;
  const clampPan = (v: number) => Math.max(-PAN_LIMIT, Math.min(PAN_LIMIT, v));

  function toggleZoom() {
    setZoom((prev) => !prev);
    setPan({ x: 0, y: 0 });
  }

  function onPanStart(event: React.PointerEvent<HTMLDivElement>) {
    if (!zoom || event.button !== 0) return;
    const rect = event.currentTarget.getBoundingClientRect();
    dragRef.current = {
      startX: event.clientX,
      startY: event.clientY,
      panX: pan.x,
      panY: pan.y,
      w: rect.width,
      h: rect.height,
    };
    event.currentTarget.setPointerCapture(event.pointerId);
    setDragging(true);
  }

  function onPanMove(event: React.PointerEvent<HTMLDivElement>) {
    const d = dragRef.current;
    if (!d) return;
    // 画面放大 ZOOM 倍后，鼠标移动 1px 对应平移 1/(ZOOM*尺寸) 的比例
    setPan({
      x: clampPan(d.panX + ((event.clientX - d.startX) / (ZOOM * d.w)) * 100),
      y: clampPan(d.panY + ((event.clientY - d.startY) / (ZOOM * d.h)) * 100),
    });
  }

  function onPanEnd(event: React.PointerEvent<HTMLDivElement>) {
    if (!dragRef.current) return;
    dragRef.current = null;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
    setDragging(false);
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
        <div className="loading">
          <span className="spinner" />
          加载中…
        </div>
      </div>
    );
  }

  const progress = duration ? Math.min(100, (time / duration) * 100) : 0;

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
            <Link href={"/runs/" + batchId}>任务墙</Link>
            <span>/</span>
            <span>对比</span>
          </div>
          <h1 className="title">{detail.batch.name}</h1>
          <div className="subtitle">已选 {chosen.length} / 4 条，所有画面同步播放、同步拖动</div>
        </div>
        <div className="topbar-actions">
          <a className="btn" href={"/api/batches/" + batchId + "/export.xlsx"}>
            <IconDownload size={15} />
            导出 Excel
          </a>
          <button className="btn" onClick={() => router.push("/runs/" + batchId)}>
            返回任务墙
          </button>
        </div>
      </div>

      <div className="card">
        <div className="card-head">
          <h2 className="section-title">
            选择视频<span className="count">{readyJobs.length} 条可播放</span>
          </h2>
          <span className="muted">最多同时对比 4 条</span>
        </div>
        <div className="chip-row">
          {readyJobs.map((job) => {
            const idx = chosen.findIndex((c) => c.id === job.id);
            return (
              <span
                key={job.id}
                className={"chip pick-chip" + (idx >= 0 ? " active" : "")}
                onClick={() => toggleJob(job.id)}
              >
                {idx >= 0 ? <span className="pick-idx">{idx + 1}</span> : null}
                {job.provider} · {job.model}
                {job.question ? " · " + job.question : ""}
              </span>
            );
          })}
          {readyJobs.length === 0 ? <span className="muted">本批次还没有可播放的视频</span> : null}
        </div>
        {detail.prompt?.trim() ? (
          <div className="batch-prompt" style={{ marginTop: 16, fontSize: 14 }} title={detail.prompt.trim()}>
            {detail.prompt.trim()}
          </div>
        ) : null}
      </div>

      <div className="theater" style={{ marginTop: 16 }}>
        {chosen.length > 0 ? (
          <>
            <div className="compare-grid" data-count={chosen.length}>
              {chosen.map((job, index) => (
                <div
                  className={"compare-cell" + (zoom ? " zoomed" : "") + (dragging ? " dragging" : "")}
                  key={job.id}
                  onPointerDown={onPanStart}
                  onPointerMove={onPanMove}
                  onPointerUp={onPanEnd}
                  onPointerCancel={onPanEnd}
                  onDoubleClick={() => zoom && setPan({ x: 0, y: 0 })}
                >
                  <span className="compare-label">
                    <b>{index + 1}</b>
                    {job.provider} · {job.model}
                {job.question ? " · " + job.question : ""}
                  </span>
                  <video
                    ref={(element) => {
                      refs.current[index] = element;
                    }}
                    src={job.video_url || undefined}
                    muted={muted}
                    playsInline
                    preload="metadata"
                    draggable={false}
                    style={{
                      transform: zoom ? `scale(${ZOOM}) translate(${pan.x}%, ${pan.y}%)` : "none",
                    }}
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

            <input
              type="range"
              min={0}
              max={duration || 0}
              step={0.01}
              value={time}
              onChange={(event) => seekAll(Number(event.target.value))}
              className="seek"
              style={{ ["--p" as string]: progress + "%" }}
            />

            <div className="player-bar">
              <button className="player-btn" onClick={() => step(-1)} title="后退 1 帧">
                <IconStepBack size={14} />
              </button>
              <button
                className="player-btn primary"
                onClick={playing ? pauseAll : playAll}
                title={playing ? "暂停" : "播放"}
              >
                {playing ? <IconPause size={16} /> : <IconPlay size={16} />}
              </button>
              <button className="player-btn" onClick={() => step(1)} title="前进 1 帧">
                <IconStepForward size={14} />
              </button>
              <span className="player-time">
                <b>{time.toFixed(2)}s</b> / {duration ? duration.toFixed(2) : "-"}s
              </span>
              <span className="player-spacer" />
              {zoom ? <span className="player-hint">拖动画面查看局部 · 双击复位</span> : null}
              <span className="player-seg">
                {[0.25, 0.5, 1].map((value) => (
                  <button
                    key={value}
                    className={"player-btn" + (speed === value ? " active" : "")}
                    onClick={() => changeSpeed(value)}
                  >
                    {value}x
                  </button>
                ))}
              </span>
              <button
                className={"player-btn" + (zoom ? " active" : "")}
                onClick={toggleZoom}
                title={zoom ? "取消放大" : "局部放大，放大后可拖动画面"}
              >
                <IconZoom size={15} />
                放大
              </button>
              <button
                className="player-btn"
                onClick={() => setMuted((prev) => !prev)}
                title={muted ? "取消静音" : "静音"}
              >
                {muted ? <IconMute size={15} /> : <IconVolume size={15} />}
              </button>
            </div>
          </>
        ) : (
          <div className="theater-empty">
            <IconColumns size={28} />
            <div style={{ marginTop: 10 }}>在上方选择 1–4 条视频开始对比</div>
          </div>
        )}
      </div>

      {chosen.length > 0 ? (
        <div className="card" style={{ marginTop: 16 }}>
          <div className="section-title">检测总结</div>
          <div
            className="summary-grid"
            style={{ gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))" }}
          >
            {chosen.map((job, index) => {
              const sum = summarizeChecks(job.checks);
              return (
                <div className="check-summary" key={job.id}>
                  <div className="check-summary-head">
                    <span>
                      <span className="pick-idx" style={{ marginRight: 8, marginLeft: 0, verticalAlign: 1 }}>
                        {index + 1}
                      </span>
                      {job.provider} · {job.model}
                {job.question ? " · " + job.question : ""}
                    </span>
                    {job.score != null ? (
                      <span className="score-big">
                        {job.score}
                        <small>分</small>
                      </span>
                    ) : null}
                  </div>
                  <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                    {job.verdict ? <span className={"level-dot dot-" + job.verdict} /> : null}
                    <span className="muted">
                      {job.verdict ? "结论 " + (VERDICT_LABELS[job.verdict] || job.verdict) : "未检测"}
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
                      <div className="muted" style={{ marginBottom: 4 }}>已通过</div>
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

      <div className="card" style={{ marginTop: 16 }}>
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
                  <td style={{ fontWeight: 600 }}>{job.model}</td>
                  <td className="num">{job.ratio}</td>
                  <td className="num">{job.duration}s</td>
                  <td className="num">{job.resolution || "-"}</td>
                  <td className="num">{formatMs(job.latency_ms)}</td>
                  <td>{job.billing ? BILLING_LABELS[job.billing] : "-"}</td>
                </tr>
              ))}
              {chosen.length === 0 ? (
                <tr>
                  <td colSpan={7} className="muted" style={{ textAlign: "center", padding: 20 }}>
                    还没有选择视频
                  </td>
                </tr>
              ) : null}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

export default function ComparePage() {
  return (
    <Suspense
      fallback={
        <div className="shell">
          <div className="loading">
            <span className="spinner" />
            加载中…
          </div>
        </div>
      }
    >
      <CompareInner />
    </Suspense>
  );
}
