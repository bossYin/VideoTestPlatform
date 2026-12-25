"use client";

import { Dispatch, SetStateAction, useState } from "react";
import { CATEGORY_LABELS, CODE_TYPE_LABELS, ProbeInfo, TOOL_TYPE_LABELS } from "../../../lib/text";

const TYPE_LABELS: Record<string, string> = { ...CODE_TYPE_LABELS, ...TOOL_TYPE_LABELS, all: "多处" };
const DIFFICULTY: Record<string, string> = { easy: "简单", medium: "中等", hard: "困难" };

/** 挑题测：按类别分组勾选题目，每组可以全选。 */
export function ProbePicker({
  probes,
  picked,
  onChange,
}: {
  probes: ProbeInfo[];
  picked: string[];
  onChange: Dispatch<SetStateAction<string[]>>;
}) {
  const [query, setQuery] = useState("");
  const q = query.trim().toLowerCase();
  const shown = probes.filter((p) => !q || `${p.probe_id} ${p.title}`.toLowerCase().includes(q));
  const categories = [...new Set(shown.map((p) => p.category))];

  function toggle(ids: string[]) {
    onChange((prev) => {
      const all = ids.every((id) => prev.includes(id));
      return all ? prev.filter((id) => !ids.includes(id)) : [...new Set([...prev, ...ids])];
    });
  }

  return (
    <div className="card">
      <h2 className="section-title">要测的题</h2>
      <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 12, flexWrap: "wrap" }}>
        <input
          type="text"
          value={query}
          placeholder="搜题号或标题"
          aria-label="搜题号或标题"
          onChange={(e) => setQuery(e.target.value)}
          style={{ maxWidth: 260 }}
        />
        {picked.length ? (
          <button type="button" className="btn btn-sm" onClick={() => onChange([])}>
            清空
          </button>
        ) : null}
        <span className="muted">已选 {picked.length} 道</span>
      </div>
      {!probes.length ? <div className="muted">题目加载中…</div> : null}
      {probes.length && !shown.length ? <div className="muted">没有匹配的题</div> : null}
      {categories.map((category) => {
        const list = shown.filter((p) => p.category === category);
        const ids = list.map((p) => p.probe_id);
        const all = ids.every((id) => picked.includes(id));
        return (
          <div key={category} style={{ marginBottom: 14 }}>
            <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 6 }}>
              <strong>{CATEGORY_LABELS[category] || category}</strong>
              <span className="muted">{list.length} 道</span>
              <button type="button" className="btn btn-sm" onClick={() => toggle(ids)}>
                {all ? "取消全选" : "全选"}
              </button>
            </div>
            <div className="chip-row">
              {list.map((p) => (
                <button
                  key={p.probe_id}
                  type="button"
                  aria-pressed={picked.includes(p.probe_id)}
                  className={"chip" + (picked.includes(p.probe_id) ? " active" : "")}
                  title={[
                    p.probe_id,
                    p.type ? TYPE_LABELS[p.type] || p.type : "",
                    p.difficulty ? DIFFICULTY[p.difficulty] || p.difficulty : "",
                    `每个通道跑 ${p.samples} 次`,
                    p.full ? "完整档会测" : "完整档不测",
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                  onClick={() => toggle([p.probe_id])}
                >
                  {p.title || p.probe_id.slice(category.length + 1)}
                </button>
              ))}
            </div>
          </div>
        );
      })}
    </div>
  );
}
