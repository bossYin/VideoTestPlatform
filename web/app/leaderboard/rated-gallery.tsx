"use client";

import { useState } from "react";
import Link from "next/link";
import { channelRating, DrawingChannel, Drawings, referenceBadge } from "../../lib/text";
import { RateFn, SvgRow, SvgZoom, SvgZoomTarget } from "../../components/svg-view";

/** 榜单下方的画廊（T7b）：每个通道最近画的图一行，按人工评分从高到低，没评过的排在最后。 */
export function RatedGallery({
  drawings,
  onRate,
  onRemove,
}: {
  drawings: Drawings | null;
  onRate: RateFn;
  // 只有管理员传：从画廊删掉这个通道画过的全部图
  onRemove?: (channel: DrawingChannel) => void;
}) {
  const [zoom, setZoom] = useState<SvgZoomTarget | null>(null);
  if (!drawings || drawings.channels.length === 0) return null;
  const items = drawings.items;
  // 评分在本地更新后要立刻重排，所以按当前画廊重新算通道分，不直接用服务端的 by_rating
  const rows = drawings.channels
    .map((c) => ({ channel: c, ...channelRating(items, c.key) }))
    .sort(
      (a, b) =>
        Number(a.rating === null) - Number(b.rating === null) ||
        (b.rating ?? 0) - (a.rating ?? 0) ||
        b.reviews - a.reviews ||
        a.channel.canonical_model.localeCompare(b.channel.canonical_model) ||
        a.channel.provider_name.localeCompare(b.channel.provider_name),
    );

  return (
    <div className="card flush" style={{ marginTop: 16 }}>
      <div style={{ padding: "18px 20px 6px" }}>
        <h2 className="section-title">SVG 绘图测试（鹈鹕测试）</h2>
        <div className="card-desc" style={{ margin: 0 }}>
          各模型画的鹈鹕骑自行车、水豚骑电动滑板车、章鱼弹钢琴（都要求循环动画），每个通道取最近一次画的图，按人工评分从高到低排（每张图取所有人的平均分，通道分是各张图的平均），没评过的排在最后。
          图下点星打 1 到 5 分，再点同一颗撤销；只给人看，不计入能力分
        </div>
      </div>
      <div style={{ padding: "12px 20px 20px", display: "grid", gap: 28 }}>
        {rows.map(({ channel: c, rating, reviews }, i) => {
          const label = `${c.provider_name} / ${c.alias}`;
          return (
            <div key={c.key}>
              <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 8, flexWrap: "wrap" }}>
                <span className="muted" style={{ fontVariantNumeric: "tabular-nums", minWidth: 20 }}>
                  {rating !== null ? i + 1 : "–"}
                </span>
                <span style={{ fontWeight: 600 }}>{label}</span>
                <span className="muted" style={{ fontSize: 13 }}>
                  {c.canonical_model}
                </span>
                {referenceBadge(c.is_reference, c.reference_tier) ? (
                  <span className="badge badge-ok">{referenceBadge(c.is_reference, c.reference_tier)}</span>
                ) : null}
                <span style={{ fontWeight: 700, color: rating !== null ? "#b7791f" : undefined }}>
                  {rating !== null ? `★ ${rating.toFixed(1)}` : <span className="muted">还没评分</span>}
                </span>
                {rating !== null ? (
                  <span className="muted" style={{ fontSize: 12 }}>
                    {reviews} 次评分
                  </span>
                ) : null}
                <Link href={`/text/${c.batch_id}`} className="muted" style={{ fontSize: 12, marginLeft: "auto" }}>
                  看这次测评
                </Link>
                {onRemove ? (
                  <button type="button" className="btn btn-sm btn-danger" onClick={() => onRemove(c)}>
                    删除
                  </button>
                ) : null}
              </div>
              <SvgRow items={items} channel={c.key} label={label} onZoom={setZoom} onRate={onRate} maxTileWidth={300} />
            </div>
          );
        })}
      </div>
      <SvgZoom target={zoom} onClose={() => setZoom(null)} />
    </div>
  );
}
