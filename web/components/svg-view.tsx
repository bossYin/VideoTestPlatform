"use client";

import { useCallback, useEffect, useState } from "react";
import { errorLabel, rateSvg, SVG_ERROR_LABELS, SvgEntry, SvgGalleryItem, SvgRating, svgAspect, svgDataUrl } from "../lib/text";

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

// 点图打开的详情：label 是整句说明（通道 画的 题目），其余字段有就显示
export type SvgZoomTarget = {
  src: string;
  label: string;
  // 这道画图题的提示词
  prompt?: string;
  // 题目名和通道名，分开显示在详情的标题区
  title?: string;
  channel?: string;
  // 这张图的输出 token、耗时、动画、评分
  entry?: SvgEntry;
};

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
  title,
  channel,
}: {
  entry: SvgEntry;
  label: string;
  onZoom?: (target: SvgZoomTarget) => void;
  aspect?: number;
  prompt?: string;
  title?: string;
  channel?: string;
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
          onClick={
            onZoom
              ? () => onZoom({ src: svgDataUrl(entry.svg as string), label, prompt, title, channel, entry })
              : undefined
          }
        />
      ) : (
        <span className="muted" style={{ padding: 16, textAlign: "center", fontSize: 13 }}>
          {!finished
            ? "生成中…"
            : entry.status === "failed"
              ? `调用失败${entry.error ? `（${errorLabel(entry.error)}）` : ""}`
              : entry.status === "cancelled"
                ? "已取消"
                : SVG_ERROR_LABELS[entry.error || ""] || "没有画出图"}
        </span>
      )}
    </div>
  );
}

/** 点图后的详情框：左边是大图，右边是题目、通道、输出 token、耗时和完整提示词。点遮罩、右上角 × 或按 Esc 关闭。 */
export function SvgZoom({ target, onClose }: { target: SvgZoomTarget | null; onClose: () => void }) {
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!target) return;
    setCopied(false);
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [target, onClose]);
  if (!target) return null;
  const entry = target.entry;
  const copy = () => {
    if (!target.prompt) return;
    navigator.clipboard?.writeText(target.prompt).then(
      () => setCopied(true),
      () => setCopied(false),
    );
  };
  return (
    <div className="svg-detail-mask" onClick={onClose}>
      <div
        className="svg-detail"
        role="dialog"
        aria-modal="true"
        aria-label={target.label}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="svg-detail-figure">
          <SvgImage src={target.src} alt={target.label} />
        </div>
        <div className="svg-detail-side">
          <div className="svg-detail-head">
            <div style={{ minWidth: 0 }}>
              <div className="svg-detail-title">
                {target.title || target.label}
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
              {target.channel ? <div className="muted svg-detail-channel">{target.channel}</div> : null}
            </div>
            <button type="button" className="svg-detail-close" onClick={onClose} aria-label="关闭" title="关闭（Esc）">
              ×
            </button>
          </div>
          {entry ? (
            <div className="svg-detail-stats">
              <div>
                <div className="muted">输出 token</div>
                <div className="svg-detail-stat">
                  {entry.completion_tokens != null ? entry.completion_tokens.toLocaleString() : "-"}
                </div>
              </div>
              <div>
                <div className="muted">耗时</div>
                <div className="svg-detail-stat">
                  {entry.latency_ms != null ? `${(entry.latency_ms / 1000).toFixed(1)} 秒` : "-"}
                </div>
              </div>
              <div>
                <div className="muted">评分</div>
                <div className="svg-detail-stat">
                  {entry.rating != null ? `${entry.rating.toFixed(1)}` : "-"}
                  {entry.rating != null ? (
                    <span className="muted" style={{ fontSize: 12, fontWeight: 400 }}>
                      {" "}
                      / 5 · {entry.rating_count || 0} 人
                    </span>
                  ) : null}
                </div>
              </div>
            </div>
          ) : null}
          {target.prompt ? (
            <div className="svg-detail-prompt">
              <div className="svg-detail-prompt-head">
                <span>提示词</span>
                <button type="button" className="btn btn-sm" onClick={copy}>
                  {copied ? "已复制" : "复制"}
                </button>
              </div>
              <div className="svg-detail-prompt-body">{target.prompt}</div>
            </div>
          ) : null}
        </div>
      </div>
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
                title={item.title}
                channel={label}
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
            <figcaption
              style={{ padding: "6px 10px", fontSize: 12, cursor: entry?.svg && onZoom ? "pointer" : undefined }}
              title={entry?.svg && onZoom ? "点击查看大图和提示词" : undefined}
              onClick={
                entry?.svg && onZoom
                  ? (e) => {
                      // 点星打分不打开详情
                      if ((e.target as HTMLElement).closest("button")) return;
                      onZoom({
                        src: svgDataUrl(entry.svg as string),
                        label: `${label} 画的${item.title}`,
                        prompt: item.prompt,
                        title: item.title,
                        channel: label,
                        entry,
                      });
                    }
                  : undefined
              }
            >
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
