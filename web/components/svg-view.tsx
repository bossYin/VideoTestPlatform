"use client";

import { useCallback, useEffect, useState } from "react";
import { rateSvg, SVG_ERROR_LABELS, SvgEntry, SvgGalleryItem, SvgRating, svgAspect, svgDataUrl } from "../lib/text";

export type RateFn = (jobId: string, score: number | null) => void;

/**
 * 画廊评分的本地状态：打分后立刻更新这张图的平均分和「我的分」，不用重新拉整份数据。
 * 返回合并了最新评分的画廊、打分函数和最近一次出错的提示。
 */
export function useSvgRatings(items: SvgGalleryItem[] | undefined): {
  items: SvgGalleryItem[];
  rate: RateFn;
  error: string;
} {
  const [updates, setUpdates] = useState<Record<string, SvgRating>>({});
  const [error, setError] = useState("");
  // 换了一份画廊（比如切了题库）就清掉本地记录，以服务端为准
  useEffect(() => setUpdates({}), [items]);
  const rate = useCallback<RateFn>((jobId, score) => {
    setError("");
    rateSvg(jobId, score)
      .then((r) => setUpdates((u) => ({ ...u, [jobId]: r })))
      .catch((e) => setError(e instanceof Error ? e.message : "评分失败"));
  }, []);
  const merged = (items || []).map((item) => ({
    ...item,
    entries: item.entries.map((e) => (e.job_id && updates[e.job_id] ? { ...e, ...updates[e.job_id] } : e)),
  }));
  return { items: merged, rate, error };
}

/** 1 到 5 颗星：点星打分，再点同一颗撤销；旁边是所有人的平均分。没传 onRate 时只显示平均分。 */
export function StarRating({ entry, onRate }: { entry: SvgEntry; onRate?: RateFn }) {
  const [hover, setHover] = useState(0);
  const mine = entry.my_score || 0;
  const shown = hover || mine;
  const summary =
    entry.rating != null ? `均分 ${entry.rating.toFixed(1)} · ${entry.rating_count || 0} 人` : onRate ? "还没人评" : "";
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 6, marginTop: 4 }}>
      {onRate && entry.job_id ? (
        <span style={{ display: "inline-flex" }} onMouseLeave={() => setHover(0)} aria-label="给这张图打分">
          {[1, 2, 3, 4, 5].map((n) => (
            <button
              key={n}
              type="button"
              title={mine === n ? "再点一次撤销" : `${n} 分`}
              aria-label={`${n} 分`}
              aria-pressed={mine === n}
              onMouseEnter={() => setHover(n)}
              onClick={() => onRate(entry.job_id as string, mine === n ? null : n)}
              style={{
                border: 0,
                background: "none",
                padding: "0 1px",
                cursor: "pointer",
                fontSize: 16,
                lineHeight: 1,
                color: n <= shown ? "#f5a524" : "var(--border)",
              }}
            >
              ★
            </button>
          ))}
        </span>
      ) : null}
      {summary ? <span className="muted">{summary}</span> : null}
    </div>
  );
}

// 报告页和榜单页共用的 SVG 显示：一律用 <img> 加 data URL，图里的脚本不会执行

// prompt：这道画图题的提示词，放大时显示在图下面
export type SvgZoomTarget = { src: string; label: string; prompt?: string };

export function SvgImage({ alt, ...props }: React.ImgHTMLAttributes<HTMLImageElement>) {
  // eslint-disable-next-line @next/next/no-img-element -- data: URL 不需要也不能走 next/image 优化
  return <img alt={alt ?? ""} {...props} />;
}

/** 白底的一张图，框按图自己的比例（或传入的 aspect）；没画出来时说明原因。点图回调放大。 */
export function SvgPicture({
  entry,
  label,
  onZoom,
  aspect,
  prompt,
}: {
  entry: SvgEntry;
  label: string;
  onZoom?: (target: SvgZoomTarget) => void;
  aspect?: number;
  prompt?: string;
}) {
  const finished = entry.status === "succeeded" || entry.status === "failed" || entry.status === "cancelled";
  return (
    <div
      style={{
        aspectRatio: String(aspect ?? svgAspect(entry.svg)),
        background: "#fff",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        borderBottom: "1px solid var(--border)",
      }}
    >
      {entry.svg ? (
        <SvgImage
          src={svgDataUrl(entry.svg)}
          alt={label}
          style={{ width: "100%", height: "100%", objectFit: "contain", cursor: onZoom ? "zoom-in" : undefined }}
          onClick={onZoom ? () => onZoom({ src: svgDataUrl(entry.svg as string), label, prompt }) : undefined}
        />
      ) : (
        <span className="muted" style={{ padding: 16, textAlign: "center", fontSize: 13 }}>
          {!finished
            ? "生成中…"
            : entry.status === "failed"
              ? `调用失败${entry.error ? `（${entry.error}）` : ""}`
              : entry.status === "cancelled"
                ? "已取消"
                : SVG_ERROR_LABELS[entry.error || ""] || "没有画出图"}
        </span>
      )}
    </div>
  );
}

/** 点图后的全屏放大，点任意处关闭。 */
export function SvgZoom({ target, onClose }: { target: SvgZoomTarget | null; onClose: () => void }) {
  if (!target) return null;
  return (
    <div
      role="dialog"
      aria-label={target.label}
      onClick={onClose}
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
        src={target.src}
        alt={target.label}
        style={{
          background: "#fff",
          borderRadius: 10,
          width: target.prompt ? "min(80vw, 66vh)" : "min(80vw, 80vh)",
          height: target.prompt ? "min(80vw, 66vh)" : "min(80vw, 80vh)",
          objectFit: "contain",
        }}
      />
      <div style={{ color: "#fff", fontWeight: 600 }}>{target.label}</div>
      {target.prompt ? (
        <div
          onClick={(e) => e.stopPropagation()}
          style={{
            color: "#fff",
            fontSize: 13,
            lineHeight: 1.6,
            whiteSpace: "pre-wrap",
            maxWidth: "min(80vw, 760px)",
            maxHeight: "14vh",
            overflowY: "auto",
            background: "rgba(0,0,0,.35)",
            borderRadius: 8,
            padding: "8px 12px",
            cursor: "text",
          }}
        >
          <span style={{ opacity: 0.7 }}>提示词：</span>
          {target.prompt}
        </div>
      ) : null}
    </div>
  );
}

/** 画过图的通道，按画廊里第一次出现的顺序（报告里参照排在最前）。 */
export function galleryChannels(items: SvgGalleryItem[]): string[] {
  const seen: string[] = [];
  for (const item of items) for (const e of item.entries) if (!seen.includes(e.channel)) seen.push(e.channel);
  return seen;
}

/** 一个通道一行：每道题一张图并排，图下写题目、输出 token 和耗时。每题只取第一次采样。 */
export function SvgRow({
  items,
  channel,
  label,
  onZoom,
  onRate,
  maxTileWidth,
}: {
  items: SvgGalleryItem[];
  channel: string;
  label: string;
  onZoom?: (target: SvgZoomTarget) => void;
  // 传了就能在图下打分（只有画出来的图能评）
  onRate?: RateFn;
  // 每张图最宽多少像素；不传则铺满整行
  maxTileWidth?: number;
}) {
  const entries = items.map(
    (item) => item.entries.filter((e) => e.channel === channel).sort((a, b) => a.sample_idx - b.sample_idx)[0],
  );
  // 一行用同一个比例，图下的题目才能对齐：取画出来的图里出现最多的比例（多半是 4:3）
  const counts = new Map<number, number>();
  for (const e of entries) if (e?.svg) counts.set(svgAspect(e.svg), (counts.get(svgAspect(e.svg)) || 0) + 1);
  const aspect = [...counts.entries()].sort((x, y) => y[1] - x[1])[0]?.[0] ?? 4 / 3;
  return (
    <div
      style={{
        display: "grid",
        gridTemplateColumns: `repeat(${items.length}, minmax(0, ${maxTileWidth ? `${maxTileWidth}px` : "1fr"}))`,
        gap: 24,
      }}
    >
      {items.map((item, i) => {
        const entry = entries[i];
        return (
          <figure
            key={item.probe_id}
            style={{ margin: 0, border: "1px solid var(--border)", borderRadius: 10, overflow: "hidden" }}
          >
            {entry ? (
              <SvgPicture
                entry={entry}
                label={`${label} 画的${item.title}`}
                onZoom={onZoom}
                aspect={aspect}
                prompt={item.prompt}
              />
            ) : (
              <div
                className="muted"
                style={{
                  aspectRatio: String(aspect),
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  fontSize: 13,
                  borderBottom: "1px solid var(--border)",
                }}
              >
                没画这道题
              </div>
            )}
            <figcaption style={{ padding: "6px 10px", fontSize: 12 }} title={item.prompt || undefined}>
              <div style={{ fontWeight: 600, display: "flex", gap: 6, alignItems: "center" }}>
                {item.title}
                {entry?.valid ? (
                  entry.animated ? (
                    <span className="badge badge-ok plain" title="图里有 SVG 或 CSS 动画">
                      动画
                    </span>
                  ) : (
                    <span className="badge badge-pending plain" title="题目要求动画，但这张图不会动">
                      静态
                    </span>
                  )
                ) : null}
              </div>
              {entry ? (
                <div className="muted">
                  {entry.completion_tokens != null ? `${entry.completion_tokens} 个输出 token` : ""}
                  {entry.completion_tokens != null && entry.latency_ms != null ? " · " : ""}
                  {entry.latency_ms != null ? `${(entry.latency_ms / 1000).toFixed(1)} 秒` : ""}
                </div>
              ) : null}
              {entry?.valid ? <StarRating entry={entry} onRate={onRate} /> : null}
            </figcaption>
          </figure>
        );
      })}
    </div>
  );
}
