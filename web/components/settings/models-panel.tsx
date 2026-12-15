"use client";

import { useEffect, useState } from "react";
import {
  api,
  ApiError,
  INPUT_MODE_LABELS,
  InputMode,
  ModelInfo,
  BILLING_LABELS,
  PriceUnit,
  Provider,
} from "../../lib/api";

const RATIOS = ["16:9", "9:16", "1:1", "4:3", "3:4", "21:9", "adaptive"];
const DURATIONS = [3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 20, 25, 30];
const RESOLUTIONS = ["480p", "720p", "1080p"];

type FormState = {
  id: number | null;
  alias: string;
  upstream_model: string;
  canonical_model: string;
  price_per_run: number;
  price_unit: PriceUnit;
  input_mode: InputMode;
  ratios: string[];
  durations: number[];
  resolutions: string[];
};

const EMPTY: FormState = {
  id: null,
  alias: "",
  upstream_model: "",
  canonical_model: "",
  price_per_run: 0,
  price_unit: "run",
  input_mode: "any",
  ratios: ["16:9", "9:16", "1:1"],
  durations: [5, 10],
  resolutions: ["720p"],
};

function toggleIn<T>(list: T[], value: T): T[] {
  return list.includes(value) ? list.filter((item) => item !== value) : [...list, value];
}

export default function ModelsPanel({ version }: { version: number }) {
  const [providers, setProviders] = useState<Provider[]>([]);
  const [providerId, setProviderId] = useState<number | null>(null);
  const [models, setModels] = useState<ModelInfo[]>([]);
  const [canonicals, setCanonicals] = useState<string[]>([]);
  const [form, setForm] = useState<FormState | null>(null);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api<Provider[]>("/api/providers")
      .then(async (list) => {
        setProviders(list);
        setProviderId((prev) => prev ?? (list[0]?.id ?? null));
        // 收集所有平台已用过的标准模型名，方便下拉复用
        const all = await Promise.all(
          list.map((p) => api<ModelInfo[]>("/api/providers/" + p.id + "/models"))
        );
        const names = new Set<string>();
        all.flat().forEach((m) => m.canonical_model && names.add(m.canonical_model));
        setCanonicals(Array.from(names).sort());
      })
      .catch((err) => setError(err instanceof ApiError ? err.message : "加载失败"));
  }, [version]);

  async function loadModels(id: number) {
    const rows = await api<ModelInfo[]>("/api/providers/" + id + "/models");
    setModels(rows);
  }

  useEffect(() => {
    if (providerId === null) return;
    setForm(null);
    loadModels(providerId).catch((err) =>
      setError(err instanceof ApiError ? err.message : "加载失败")
    );
  }, [providerId]);

  function update<K extends keyof FormState>(key: K, value: FormState[K]) {
    setForm((prev) => (prev ? { ...prev, [key]: value } : prev));
  }

  function startEdit(model: ModelInfo) {
    setError("");
    setMessage("");
    setForm({
      id: model.id,
      alias: model.alias,
      upstream_model: model.upstream_model,
      canonical_model: model.canonical_model || "",
      price_per_run: model.price_per_run,
      price_unit: model.price_unit,
      input_mode: model.input_mode || "any",
      ratios: model.ratios || [],
      durations: model.durations || [],
      resolutions: model.resolutions || [],
    });
  }

  async function save() {
    if (!form || providerId === null) return;
    if (!form.alias.trim()) return setError("请填写显示名称");
    if (!form.upstream_model.trim()) return setError("请填写上游模型名");
    if (!form.ratios.length || !form.durations.length || !form.resolutions.length) {
      return setError("比例、时长、分辨率至少各选一个");
    }
    const body = {
      alias: form.alias.trim(),
      upstream_model: form.upstream_model.trim(),
      canonical_model: form.canonical_model.trim(),
      price_per_run: form.price_per_run,
      price_unit: form.price_unit,
      input_mode: form.input_mode,
      ratios: form.ratios,
      durations: [...form.durations].sort((a, b) => a - b),
      resolutions: RESOLUTIONS.filter((r) => form.resolutions.includes(r)),
    };
    setBusy(true);
    setError("");
    try {
      if (form.id === null) {
        await api("/api/providers/" + providerId + "/models", {
          method: "POST",
          body: JSON.stringify(body),
        });
      } else {
        await api("/api/models/" + form.id, { method: "PATCH", body: JSON.stringify(body) });
      }
      setMessage("已保存模型「" + body.alias + "」");
      setForm(null);
      await loadModels(providerId);
      if (body.canonical_model && !canonicals.includes(body.canonical_model)) {
        setCanonicals((prev) => [...prev, body.canonical_model].sort());
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "保存失败");
    } finally {
      setBusy(false);
    }
  }

  async function toggle(model: ModelInfo) {
    if (providerId === null) return;
    try {
      await api("/api/models/" + model.id, {
        method: "PATCH",
        body: JSON.stringify({ enabled: !model.enabled }),
      });
      await loadModels(providerId);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "操作失败");
    }
  }

  return (
    <div>
      {error ? <div className="alert alert-error">{error}</div> : null}
      {message ? <div className="alert alert-info">{message}</div> : null}

      <div className="card">
        <div className="field" style={{ marginBottom: 0, maxWidth: 360 }}>
          <label>选择平台</label>
          <select
            value={providerId ?? ""}
            onChange={(e) => setProviderId(Number(e.target.value))}
          >
            {providers.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
                {p.enabled ? "" : "（已停用）"}
              </option>
            ))}
          </select>
        </div>
      </div>

      {form ? (
        <div className="card">
          <h2 className="section-title">{form.id === null ? "添加模型" : "编辑模型"}</h2>
          <div className="form-grid">
            <div className="field">
              <label>显示名称</label>
              <input type="text" value={form.alias} onChange={(e) => update("alias", e.target.value)} placeholder="例如：Seedance 2.0 Fast" />
            </div>
            <div className="field">
              <label>上游模型名</label>
              <input
                type="text"
                value={form.upstream_model}
                onChange={(e) => update("upstream_model", e.target.value)}
                placeholder="中转文档里的 model 参数，例如 doubao-seedance-2-0-fast-260128"
              />
            </div>
            <div className="field full">
              <label>标准模型名（跨平台对比用）</label>
              <input
                type="text"
                list="canonical-models"
                value={form.canonical_model}
                onChange={(e) => update("canonical_model", e.target.value)}
                placeholder="例如 seedance-2.0-fast；留空则等于上游模型名"
              />
              <datalist id="canonical-models">
                {canonicals.map((name) => (
                  <option key={name} value={name} />
                ))}
              </datalist>
              <div className="hint">
                不同中转对同一个模型叫法可能不同。这里填同一个名字，榜单和对比就会把它们当成同一个模型来比。
              </div>
            </div>
            <div className="field">
              <label>计费方式</label>
              <select
                value={form.price_unit}
                onChange={(e) => update("price_unit", e.target.value as PriceUnit)}
              >
                <option value="token">按 token 计费</option>
                <option value="second">按秒计费</option>
                <option value="run">按条计费</option>
              </select>
            </div>
            <div className="field full">
              <label>输入方式</label>
              <select
                value={form.input_mode}
                onChange={(e) => update("input_mode", e.target.value as InputMode)}
              >
                <option value="any">不限（一个模型同时支持文生、图生、参考）</option>
                <option value="text">文生视频（只用提示词）</option>
                <option value="image">图生视频（首帧 / 尾帧图）</option>
                <option value="reference">参考生视频（参考图 / 参考视频）</option>
              </select>
              <div className="hint">有些中转把文生、图生、参考生拆成不同的模型 ID，这里选对后，工作台会提示该模型需要什么素材。</div>
            </div>
            <div className="field full">
              <label>支持的比例</label>
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                {RATIOS.map((value) => (
                  <span
                    key={value}
                    className={"chip" + (form.ratios.includes(value) ? " active" : "")}
                    onClick={() => update("ratios", toggleIn(form.ratios, value))}
                  >
                    {value === "adaptive" ? "自适应" : value}
                  </span>
                ))}
              </div>
            </div>
            <div className="field full">
              <label>支持的时长（秒）</label>
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                {DURATIONS.map((value) => (
                  <span
                    key={value}
                    className={"chip" + (form.durations.includes(value) ? " active" : "")}
                    onClick={() => update("durations", toggleIn(form.durations, value))}
                  >
                    {value}s
                  </span>
                ))}
              </div>
            </div>
            <div className="field full">
              <label>支持的分辨率</label>
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                {RESOLUTIONS.map((value) => (
                  <span
                    key={value}
                    className={"chip" + (form.resolutions.includes(value) ? " active" : "")}
                    onClick={() => update("resolutions", toggleIn(form.resolutions, value))}
                  >
                    {value}
                  </span>
                ))}
              </div>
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
      ) : providerId !== null ? (
        <div style={{ margin: "16px 0" }}>
          <button className="btn btn-primary" onClick={() => setForm({ ...EMPTY })}>
            + 添加模型
          </button>
        </div>
      ) : null}

      <div className="card">
        <table className="list-table">
          <thead>
            <tr>
              <th>显示名称</th>
              <th>上游模型名</th>
              <th>标准模型名</th>
              <th>计费方式</th>
              <th>能力</th>
              <th>状态</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            {models.map((m) => (
              <tr key={m.id}>
                <td>
                  <strong>{m.alias}</strong>
                </td>
                <td className="muted">
                  {m.upstream_model}
                  {m.input_mode && m.input_mode !== "any" ? (
                    <div className="hint">{INPUT_MODE_LABELS[m.input_mode]}</div>
                  ) : null}
                </td>
                <td>{m.canonical_model}</td>
                <td>
                  {BILLING_LABELS[m.price_unit] || m.price_unit}
                </td>
                <td className="muted">
                  {(m.ratios || []).join(" ")}
                  <br />
                  {(m.durations || []).join("/")}s · {(m.resolutions || []).join(" ")}
                </td>
                <td>
                  <span className={"badge " + (m.enabled ? "badge-ok" : "badge-pending")}>
                    {m.enabled ? "启用" : "停用"}
                  </span>
                </td>
                <td>
                  <div className="row-actions">
                    <button className="btn btn-sm" onClick={() => startEdit(m)}>
                      编辑
                    </button>
                    <button className={"btn btn-sm" + (m.enabled ? " btn-danger" : "")} onClick={() => toggle(m)}>
                      {m.enabled ? "停用" : "启用"}
                    </button>
                  </div>
                </td>
              </tr>
            ))}
            {models.length === 0 ? (
              <tr>
                <td colSpan={7} className="muted">
                  这个平台还没有模型。
                </td>
              </tr>
            ) : null}
          </tbody>
        </table>
      </div>
    </div>
  );
}
