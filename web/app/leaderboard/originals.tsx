"use client";

import { useState } from "react";
import Link from "next/link";
import { Board, BoardRow, CATEGORY_LABELS, daysAgo, Drawings, fmt, SCORE_CATEGORIES } from "../../lib/text";
import { SvgPicture, SvgZoom, SvgZoomTarget } from "../../components/svg-view";

type Original = {
  canonical: string;
  row: BoardRow | null;
  drawingKey: string | null;
  label: string;
  tier: string | null;
};

function when(iso: string | null | undefined): string {
  const days = daysAgo(iso ?? null);
  if (days === null) return "";
  return days === 0 ? "今天" : `${days} 天前`;
}

/** 每个标准模型的原厂：榜单上的参照成绩（A 级优先）和原厂通道最近画的图。 */
function collect(board: Board | null, drawings: Drawings | null): Original[] {
  const byModel = new Map<string, Original>();
  for (const row of board?.rows || []) {
    if (!row.is_reference) continue;
    const current = byModel.get(row.canonical_model);
    if (current?.row && (current.row.reference_tier || "C") <= (row.reference_tier || "C")) continue;
    byModel.set(row.canonical_model, {
      canonical: row.canonical_model,
      row,
      drawingKey: current?.drawingKey ?? null,
      label: `${row.provider_name} / ${row.alias}`,
      tier: row.reference_tier,
    });
  }
  for (const c of drawings?.channels || []) {
    if (!c.original) continue;
    const current = byModel.get(c.canonical_model);
    byModel.set(c.canonical_model, {
      canonical: c.canonical_model,
      row: current?.row ?? null,
      drawingKey: c.key,
      label: current?.label ?? `${c.provider_name} / ${c.alias}`,
      tier: current?.tier ?? c.reference_tier,
    });
  }
  return [...byModel.values()].sort((a, b) => a.canonical.localeCompare(b.canonical));
}

function Stat({ label, value, ci }: { label: string; value: number | null | undefined; ci?: [number, number] | null }) {
  return (
    <div>
      <div className="muted" style={{ fontSize: 12 }}>
        {label}
      </div>
      <div style={{ fontWeight: 700, fontSize: 18 }}>{fmt(value, 1)}</div>
      {ci ? (
        <div className="muted" style={{ fontSize: 11 }} title="95% 置信区间">
          {ci[0]}–{ci[1]}
        </div>
      ) : null}
    </div>
  );
}

export function OriginalsCard({ board, drawings }: { board: Board | null; drawings: Drawings | null }) {
  const [active, setActive] = useState(0);
  const [zoom, setZoom] = useState<SvgZoomTarget | null>(null);
  const originals = collect(board, drawings);
  if (originals.length === 0) return null;
  const items = drawings?.items || [];
  const item = items.length ? items[Math.min(active, items.length - 1)] : null;
  const drawnAt = new Map((drawings?.channels || []).map((c) => [c.key, c]));

  return (
    <div className="card flush" style={{ marginBottom: 16 }}>
      <div style={{ padding: "18px 20px 6px" }}>
        <h2 className="section-title">原厂基准</h2>
        <div className="card-desc" style={{ margin: 0 }}>
          各模型原厂（参照通道）的最新成绩和它画的图；下面榜单里「与原厂」和真伪结论都拿它比较
        </div>
        {items.length > 1 ? (
          <div className="chip-row" style={{ marginTop: 10 }}>
            {items.map((g, i) => (
              <button
                key={g.probe_id}
                type="button"
                className={`chip${g.probe_id === item?.probe_id ? " active" : ""}`}
                onClick={() => setActive(i)}
              >
                {g.title}
              </button>
            ))}
          </div>
        ) : null}
      </div>
      <div style={{ padding: "6px 20px 18px", display: "grid", gap: 12 }}>
        {originals.map((o) => {
          const entries = item && o.drawingKey ? item.entries.filter((e) => e.channel === o.drawingKey) : [];
          const drawn = o.drawingKey ? drawnAt.get(o.drawingKey) : undefined;
          return (
            <div
              key={o.canonical}
              style={{
                border: "1px solid var(--border)",
                borderRadius: 10,
                padding: 14,
                display: "grid",
                gridTemplateColumns: "minmax(260px, 1fr) 2fr",
                gap: 16,
                alignItems: "start",
              }}
            >
              <div>
                <div style={{ fontWeight: 700, fontSize: 16 }}>{o.canonical}</div>
                <div className="muted" style={{ fontSize: 13, marginBottom: 10 }}>
                  {o.label}
                  {o.tier ? ` · 参照 ${o.tier} 级` : ""}
                </div>
                {o.row ? (
                  <>
                    <div style={{ display: "grid", gridTemplateColumns: "repeat(4, auto)", gap: 14 }}>
                      <Stat label="综合" value={o.row.composite.score} ci={o.row.composite.ci} />
                      {SCORE_CATEGORIES.map((c) => (
                        <Stat
                          key={c}
                          label={CATEGORY_LABELS[c]}
                          value={o.row?.categories[c]?.score}
                          ci={o.row?.categories[c]?.ci}
                        />
                      ))}
                    </div>
                    <div className="muted" style={{ fontSize: 12, marginTop: 8 }}>
                      <Link href={`/text/${o.row.batch_id}`}>{when(o.row.created_at)}测评</Link>
                      {o.row.stale ? "（较旧，建议重跑）" : ""}
                    </div>
                  </>
                ) : (
                  <div className="muted" style={{ fontSize: 13 }}>
                    这张榜还没有它的成绩：新建测评时勾选它跑一次完整档
                  </div>
                )}
              </div>
              <div>
                {entries.length ? (
                  <>
                    <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
                      {entries.map((e) => (
                        <figure
                          key={e.sample_idx}
                          style={{
                            margin: 0,
                            width: 180,
                            border: "1px solid var(--border)",
                            borderRadius: 8,
                            overflow: "hidden",
                          }}
                        >
                          <SvgPicture entry={e} label={`${o.label} 画的${item?.title}`} onZoom={setZoom} />
                          {entries.length > 1 ? (
                            <figcaption className="muted" style={{ fontSize: 12, padding: "4px 8px" }}>
                              第 {e.sample_idx + 1} 次
                            </figcaption>
                          ) : null}
                        </figure>
                      ))}
                    </div>
                    <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>
                      {item?.title}
                      {drawn ? (
                        <>
                          {" · "}
                          <Link href={`/text/${drawn.batch_id}`}>{when(drawn.created_at)}画的</Link>
                        </>
                      ) : null}
                    </div>
                  </>
                ) : (
                  <div className="muted" style={{ fontSize: 13, paddingTop: 4 }}>
                    还没有画图：新建测评选「绘图」档并勾选原厂通道，几分钟就能出图
                  </div>
                )}
              </div>
            </div>
          );
        })}
      </div>
      <SvgZoom target={zoom} onClose={() => setZoom(null)} />
    </div>
  );
}
