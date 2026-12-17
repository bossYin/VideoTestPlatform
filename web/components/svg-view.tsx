"use client";

import { SVG_ERROR_LABELS, SvgEntry, svgDataUrl } from "../lib/text";

// 报告页和榜单页共用的 SVG 显示：一律用 <img> 加 data URL，图里的脚本不会执行

export type SvgZoomTarget = { src: string; label: string };

export function SvgImage({ alt, ...props }: React.ImgHTMLAttributes<HTMLImageElement>) {
  // eslint-disable-next-line @next/next/no-img-element -- data: URL 不需要也不能走 next/image 优化
  return <img alt={alt ?? ""} {...props} />;
}

/** 白底方形的一张图；没画出来时说明原因。点图回调放大。 */
export function SvgPicture({
  entry,
  label,
  onZoom,
}: {
  entry: SvgEntry;
  label: string;
  onZoom?: (target: SvgZoomTarget) => void;
}) {
  const finished = entry.status === "succeeded" || entry.status === "failed" || entry.status === "cancelled";
  return (
    <div
      style={{
        aspectRatio: "1 / 1",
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
