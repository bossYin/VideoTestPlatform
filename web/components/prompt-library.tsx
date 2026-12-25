"use client";

import { useCallback, useEffect, useState } from "react";
import { api, ApiError, BatchRef, PromptItem, refPayload } from "../lib/api";

type Props = {
  open: boolean;
  /** 打开时直接进入“保存当前提示词”表单，并预填这段文字。 */
  saveText?: string | null;
  onClose: () => void;
  onPick: (item: PromptItem) => void;
  /** 一次测几条：勾选后整批带走。 */
  onPickMany: (items: PromptItem[]) => void;
  /** 保存当前提示词时一起存下的素材和规格。 */
  current: { refs: BatchRef[]; ratio: string; duration: number; resolution: string };
};

type Form = {
  id: number | null;
  title: string;
  category: string;
  body: string;
  refs: BatchRef[];
  spec: { ratio: string | null; duration: number | null; resolution: string | null };
};

const NO_SPEC = { ratio: null, duration: null, resolution: null };
const EMPTY: Form = { id: null, title: "", category: "", body: "", refs: [], spec: NO_SPEC };

export function specText(p: { ratio: string | null; duration: number | null; resolution: string | null }): string {
  return [p.ratio, p.duration ? p.duration + "s" : "", p.resolution].filter(Boolean).join(" · ");
}

export default function PromptLibrary({ open, saveText, onClose, onPick, onPickMany, current }: Props) {
  // 勾选的整条存下来，换搜索词、换分类后仍然在
  const [checked, setChecked] = useState<PromptItem[]>([]);
  const [items, setItems] = useState<PromptItem[]>([]);
  const [categories, setCategories] = useState<string[]>([]);
  const [category, setCategory] = useState("");
  const [q, setQ] = useState("");
  const [form, setForm] = useState<Form | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const params = new URLSearchParams();
      if (category) params.set("category", category);
      if (q.trim()) params.set("q", q.trim());
      const data = await api<{ items: PromptItem[]; categories: string[] }>(
        "/api/prompts" + (params.toString() ? "?" + params : "")
      );
      setItems(data.items);
      setCategories(data.categories);
      setError("");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "加载失败");
    }
  }, [category, q]);

  useEffect(() => {
    if (!open) return;
    const timer = setTimeout(load, 200);
    return () => clearTimeout(timer);
  }, [open, load]);

  useEffect(() => {
    if (open && saveText != null) {
      const { refs, ...spec } = current;
      setForm({ ...EMPTY, body: saveText, category: category, refs, spec });
    }
    if (!open) {
      setForm(null);
      setChecked([]);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, saveText]);

  async function save() {
    if (!form) return;
    if (!form.title.trim() || !form.body.trim()) {
      setError("标题和内容都要填");
      return;
    }
    setBusy(true);
    try {
      const payload = JSON.stringify({
        title: form.title.trim(),
        body: form.body.trim(),
        category: form.category.trim() || null,
        references: form.refs.map(refPayload),
        ...form.spec,
      });
      if (form.id == null) {
        await api("/api/prompts", { method: "POST", body: payload });
      } else {
        await api("/api/prompts/" + form.id, { method: "PATCH", body: payload });
      }
      setForm(null);
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "保存失败");
    } finally {
      setBusy(false);
    }
  }

  async function remove(item: PromptItem) {
    if (!window.confirm("删除提示词「" + item.title + "」？删除后不能恢复。")) return;
    try {
      await api("/api/prompts/" + item.id, { method: "DELETE" });
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "删除失败");
    }
  }

  if (!open) return null;

  return (
    <>
      <div className="drawer-mask" onClick={onClose} />
      <div className="drawer">
        <div className="drawer-head">
          <h2 className="section-title" style={{ margin: 0 }}>
            提示词库
          </h2>
          <div className="row-actions">
            {!form ? (
              <button className="btn" onClick={() => setForm({ ...EMPTY, category })}>
                + 新建
              </button>
            ) : null}
            <button className="btn" onClick={onClose}>
              关闭
            </button>
          </div>
        </div>

        {error ? <div className="alert alert-error">{error}</div> : null}

        {form ? (
          <div className="card" style={{ marginBottom: 16, background: "var(--surface-2)" }}>
            <div className="section-title">{form.id == null ? "保存为模板" : "编辑提示词"}</div>
            <div className="field">
              <label>标题</label>
              <input
                type="text"
                value={form.title}
                maxLength={128}
                placeholder="例如：雏菊花田推镜"
                onChange={(e) => setForm({ ...form, title: e.target.value })}
              />
            </div>
            <div className="field">
              <label>分类（可选）</label>
              <input
                type="text"
                list="prompt-categories"
                value={form.category}
                maxLength={32}
                placeholder="例如：风景、产品、人物；可选已有分类"
                onChange={(e) => setForm({ ...form, category: e.target.value })}
              />
              <datalist id="prompt-categories">
                {categories.map((c) => (
                  <option key={c} value={c} />
                ))}
              </datalist>
            </div>
            <div className="field">
              <label>内容</label>
              <textarea
                value={form.body}
                maxLength={2000}
                onChange={(e) => setForm({ ...form, body: e.target.value })}
              />
              <div className="muted">{form.body.length} / 2000</div>
            </div>
            <div className="field">
              <label>参考素材和默认规格</label>
              {form.refs.length ? (
                <div className="chip-row">
                  {form.refs.map((ref) => (
                    <button
                      key={ref.key + ref.role}
                      type="button"
                      className="chip"
                      title="点击去掉这份素材"
                      onClick={() => setForm({ ...form, refs: form.refs.filter((r) => r !== ref) })}
                    >
                      {ref.kind === "video" ? "视频" : "图片"} · {ref.name || "素材"} ×
                    </button>
                  ))}
                </div>
              ) : (
                <span className="muted">没有素材</span>
              )}
              <div className="hint">
                {specText(form.spec) ? `默认规格 ${specText(form.spec)}` : "没存默认规格"}
                。要换素材，请在工作台加好后重新存入。
              </div>
            </div>
            <div className="row-actions">
              <button className="btn btn-primary" disabled={busy} onClick={save}>
                {busy ? "保存中…" : "保存"}
              </button>
              <button className="btn" onClick={() => setForm(null)}>
                取消
              </button>
            </div>
          </div>
        ) : null}

        <input
          type="text"
          value={q}
          placeholder="搜索标题或内容"
          onChange={(e) => setQ(e.target.value)}
          style={{ width: "100%", marginBottom: 10 }}
        />
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 12 }}>
          <span className={"chip" + (category === "" ? " active" : "")} onClick={() => setCategory("")}>
            全部
          </span>
          {categories.map((c) => (
            <span key={c} className={"chip" + (category === c ? " active" : "")} onClick={() => setCategory(c)}>
              {c}
            </span>
          ))}
        </div>

        {items.length === 0 ? (
          <p className="muted">
            {q || category ? "没有匹配的提示词" : "还没有保存的提示词。在工作台写好提示词后点「存入提示词库」即可保存。"}
          </p>
        ) : null}

        {checked.length ? (
          <div className="notice" style={{ marginBottom: 12, display: "flex", gap: 8, alignItems: "center" }}>
            <span>已勾选 {checked.length} 条</span>
            <button
              className="btn btn-primary btn-sm"
              onClick={() => {
                onPickMany(checked);
                onClose();
              }}
            >
              一起测这几条
            </button>
            <button className="btn btn-sm" onClick={() => setChecked([])}>
              清空
            </button>
          </div>
        ) : null}

        {items.map((item) => (
          <div className="prompt-item" key={item.id}>
            <div className="prompt-item-head">
              <label className="checkbox" style={{ marginBottom: 0 }}>
                <input
                  type="checkbox"
                  checked={checked.some((c) => c.id === item.id)}
                  onChange={(e) =>
                    setChecked((prev) => (e.target.checked ? [...prev, item] : prev.filter((c) => c.id !== item.id)))
                  }
                />
                <strong>{item.title}</strong>
              </label>
              {item.category ? <span className="badge">{item.category}</span> : null}
            </div>
            <div className="prompt-body">{item.body}</div>
            <div className="prompt-item-foot">
              <span className="muted">
                {[
                  item.created_by || "-",
                  item.refs.length ? `${item.refs.length} 份素材` : "",
                  specText(item),
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </span>
              <div className="row-actions">
                <button
                  className="btn btn-primary btn-sm"
                  onClick={() => {
                    onPick(item);
                    onClose();
                  }}
                >
                  使用
                </button>
                {item.editable ? (
                  <>
                    <button
                      className="btn btn-sm"
                      onClick={() =>
                        setForm({
                          id: item.id,
                          title: item.title,
                          category: item.category,
                          body: item.body,
                          refs: item.refs,
                          spec: { ratio: item.ratio, duration: item.duration, resolution: item.resolution },
                        })
                      }
                    >
                      编辑
                    </button>
                    <button className="btn btn-danger btn-sm" onClick={() => remove(item)}>
                      删除
                    </button>
                  </>
                ) : null}
              </div>
            </div>
          </div>
        ))}
      </div>
    </>
  );
}
