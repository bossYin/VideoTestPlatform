"use client";

import { SVG_ERROR_LABELS, SvgEntry, SvgGalleryItem, svgAspect, svgDataUrl } from "../lib/text";

// 报告页和榜单页共用的 SVG 显示：一律用 <img> 加 data URL，图里的脚本不会执行

export type SvgZoomTarget = { src: string; label: string };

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
}: {
  entry: SvgEntry;
  label: string;
  onZoom?: (target: SvgZoomTarget) => void;
  aspect?: number;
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
          onClick={onZoom ? () => onZoom({ src: svgDataUrl(entry.svg as string), label }) : undefined}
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
          width: "min(80vw, 80vh)",
          height: "min(80vw, 80vh)",
          objectFit: "contain",
        }}
      />
      <div style={{ color: "#fff", fontWeight: 600 }}>{target.label}</div>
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
}: {
  items: SvgGalleryItem[];
  channel: string;
  label: string;
  onZoom?: (target: SvgZoomTarget) => void;
}) {
  const entries = items.map(
    (item) => item.entries.filter((e) => e.channel === channel).sort((a, b) => a.sample_idx - b.sample_idx)[0],
  );
  // 一行用同一个比例，图下的题目才能对齐：取画出来的图里出现最多的比例（多半是 4:3）
  const counts = new Map<number, number>();
  for (const e of entries) if (e?.svg) counts.set(svgAspect(e.svg), (counts.get(svgAspect(e.svg)) || 0) + 1);
  const aspect = [...counts.entries()].sort((x, y) => y[1] - x[1])[0]?.[0] ?? 4 / 3;
  return (
    <div style={{ display: "grid", gridTemplateColumns: `repeat(${items.length}, minmax(0, 1fr))`, gap: 24 }}>
      {items.map((item, i) => {
        const entry = entries[i];
        return (
          <figure
            key={item.probe_id}
            style={{ margin: 0, border: "1px solid var(--border)", borderRadius: 10, overflow: "hidden" }}
          >
            {entry ? (
              <SvgPicture entry={entry} label={`${label} 画的${item.title}`} onZoom={onZoom} aspect={aspect} />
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
            </figcaption>
          </figure>
        );
      })}
    </div>
  );
}
