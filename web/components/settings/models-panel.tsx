"use client";

import { useEffect, useState } from "react";
import {
  api,
  ApiError,
  INPUT_MODE_LABELS,
  InputMode,
  ModelInfo,
  BILLING_LABELS,
  MODALITY_LABELS,
  PriceUnit,
  Provider,
  REFERENCE_TIER_LABELS,
  ReferenceTier,
} from "../../lib/api";

const RATIOS = ["16:9", "9:16", "1:1", "4:3", "3:4", "21:9", "adaptive"];
const DURATIONS = [3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 20, 25, 30];
const RESOLUTIONS = ["480p", "720p", "1080p"];

// 思考强度从低到高；和后端 schemas/providers.py 一致
const EFFORTS = ["none", "minimal", "low", "medium", "high", "xhigh", "max"];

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
  // 代码生成模型
  context_window: string;
  supports_tools: boolean;
  supports_reasoning: boolean;
  reasoning_effort: string;
  reasoning_budget: string;
  price_input: number;
  price_output: number;
  is_reference: boolean;
  reference_tier: ReferenceTier;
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
  context_window: "",
  supports_tools: true,
  supports_reasoning: false,
  reasoning_effort: "",
  reasoning_budget: "",
  price_input: 0,
  price_output: 0,
  is_reference: false,
  reference_tier: "A",
};

function formatContext(tokens: number | null): string {
  if (!tokens) return "—";
  return tokens >= 1000 ? Math.round(tokens / 1000) + "K" : String(tokens);
}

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

  const provider = providers.find((p) => p.id === providerId);
  const isText = provider?.modality === "text";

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
      context_window: model.context_window ? String(model.context_window) : "",
      supports_tools: model.supports_tools,
      supports_reasoning: model.supports_reasoning,
      reasoning_effort: model.reasoning_effort || "",
      reasoning_budget: model.reasoning_budget ? String(model.reasoning_budget) : "",
      price_input: model.price_input,
      price_output: model.price_output,
      is_reference: model.is_reference,
      reference_tier: model.reference_tier || "A",
    });
  }

  function textBody(f: FormState) {
    const context = f.context_window.trim() ? Number(f.context_window) : null;
    return {
      alias: f.alias.trim(),
      upstream_model: f.upstream_model.trim(),
      canonical_model: f.canonical_model.trim(),
      price_unit: "token" as PriceUnit,
      context_window: context,
      supports_tools: f.supports_tools,
      supports_reasoning: f.supports_reasoning,
      // 取消勾选「支持思考」时一起清空
      reasoning_effort: (f.supports_reasoning && f.reasoning_effort) || null,
      reasoning_budget: f.supports_reasoning && f.reasoning_budget.trim() ? Number(f.reasoning_budget) : null,
      price_input: f.price_input,
      price_output: f.price_output,
      is_reference: f.is_reference,
      reference_tier: f.is_reference ? f.reference_tier : null,
    };
  }

  async function save() {
    if (!form || providerId === null) return;
    if (!form.alias.trim()) return setError("请填写显示名称");
    if (!form.upstream_model.trim()) return setError("请填写上游模型名");
    if (isText && form.context_window.trim()) {
      const n = Number(form.context_window);
      if (!Number.isInteger(n) || n < 1024) return setError("上下文长度填整数 token 数，至少 1024；不知道就留空");
    }
    if (isText && form.supports_reasoning && form.reasoning_budget.trim()) {
      const n = Number(form.reasoning_budget);
      if (!Number.isInteger(n) || n < 1024 || n > 131072) return setError("思考预算填 1024 到 131072 之间的整数，不知道就留空");
    }
    if (!isText && (!form.ratios.length || !form.durations.length || !form.resolutions.length)) {
      return setError("比例、时长、分辨率至少各选一个");
    }
    const body = isText ? textBody(form) : {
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

  async function remove(model: ModelInfo) {
    if (providerId === null) return;
    if (
      !window.confirm(
        "彻底删除模型「" +
          model.alias +
          "」？它的调用记录、生成的视频和图、榜单成绩都会一起删除，不能恢复。只想暂时不用请点「停用」。"
      )
    )
      return;
    setError("");
    setMessage("");
    try {
      await api("/api/models/" + model.id, { method: "DELETE" });
      if (form?.id === model.id) setForm(null);
      setMessage("已删除「" + model.alias + "」");
      await loadModels(providerId);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "删除失败");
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
            {(["video", "text"] as const).map((modality) => (
              <optgroup key={modality} label={MODALITY_LABELS[modality]}>
                {providers
                  .filter((p) => p.modality === modality)
                  .map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                      {p.enabled ? "" : "（已停用）"}
                    </option>
                  ))}
              </optgroup>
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
              <input
                type="text"
                value={form.alias}
                onChange={(e) => update("alias", e.target.value)}
                placeholder={isText ? "例如：DeepSeek V3" : "例如：Seedance 2.0 Fast"}
              />
            </div>
            <div className="field">
              <label>上游模型名</label>
              <input
                type="text"
                value={form.upstream_model}
                onChange={(e) => update("upstream_model", e.target.value)}
                placeholder={
                  isText
                    ? "中转文档里的 model 参数，例如 deepseek-chat"
                    : "中转文档里的 model 参数，例如 doubao-seedance-2-0-fast-260128"
                }
              />
            </div>
            <div className="field full">
              <label>标准模型名（跨平台对比用）</label>
              <input
                type="text"
                list="canonical-models"
                value={form.canonical_model}
                onChange={(e) => update("canonical_model", e.target.value)}
                placeholder={
                  isText ? "例如 deepseek-v3；留空则等于上游模型名" : "例如 seedance-2.0-fast；留空则等于上游模型名"
                }
              />
              <datalist id="canonical-models">
                {canonicals.map((name) => (
                  <option key={name} value={name} />
                ))}
              </datalist>
              <div className="hint">
                不同中转对同一个模型叫法可能不同。这里填同一个名字，榜单和对比就会把它们当成同一个模型来比。
                {isText ? "模型测评也靠它把中转和参照对应起来。" : null}
              </div>
            </div>
            {isText ? (
              <>
                <div className="field">
                  <label>输入单价（元 / 百万 token）</label>
                  <input
                    type="number"
                    min={0}
                    step="0.01"
                    value={form.price_input}
                    onChange={(e) => update("price_input", Number(e.target.value) || 0)}
                  />
                </div>
                <div className="field">
                  <label>输出单价（元 / 百万 token）</label>
                  <input
                    type="number"
                    min={0}
                    step="0.01"
                    value={form.price_output}
                    onChange={(e) => update("price_output", Number(e.target.value) || 0)}
                  />
                </div>
                <div className="field">
                  <label>上下文长度（token，可选）</label>
                  <input
                    type="number"
                    min={1024}
                    value={form.context_window}
                    onChange={(e) => update("context_window", e.target.value)}
                    placeholder="例如 128000"
                  />
                  <div className="hint">填官方标称值。长上下文测试会按它出题，检查中转有没有偷偷截断；不填按 272K 测。</div>
                </div>
                <div className="field">
                  <label>能力</label>
                  <label className="checkbox" style={{ fontWeight: 500 }}>
                    <input
                      type="checkbox"
                      checked={form.supports_tools}
                      onChange={(e) => update("supports_tools", e.target.checked)}
                    />
                    支持工具调用
                  </label>
                  <label className="checkbox" style={{ fontWeight: 500 }}>
                    <input
                      type="checkbox"
                      checked={form.supports_reasoning}
                      onChange={(e) => update("supports_reasoning", e.target.checked)}
                    />
                    支持思考（推理）
                  </label>
                </div>
                {form.supports_reasoning ? (
                  <>
                    <div className="field">
                      <label htmlFor="reasoning-effort">思考强度</label>
                      <select
                        id="reasoning-effort"
                        value={form.reasoning_effort}
                        onChange={(e) => update("reasoning_effort", e.target.value)}
                      >
                        <option value="">默认（沿用上游）</option>
                        {EFFORTS.map((v) => (
                          <option key={v} value={v}>
                            {v}
                          </option>
                        ))}
                      </select>
                      <div className="hint">改了只影响之后的测评；强度不同的成绩在趋势图里分开画线。</div>
                    </div>
                    <div className="field">
                      <label htmlFor="reasoning-budget">思考预算（token，可选）</label>
                      <input
                        id="reasoning-budget"
                        type="number"
                        min={1024}
                        max={131072}
                        value={form.reasoning_budget}
                        onChange={(e) => update("reasoning_budget", e.target.value)}
                        placeholder="留空按强度换算"
                      />
                      <div className="hint">只对 Anthropic 协议有效。</div>
                    </div>
                  </>
                ) : null}
                <div className="field full">
                  <label className="checkbox" style={{ fontWeight: 500 }}>
                    <input
                      type="checkbox"
                      checked={form.is_reference}
                      onChange={(e) => update("is_reference", e.target.checked)}
                    />
                    作为参照（这个通道的结果被当作「正品」标准）
                  </label>
                  {form.is_reference ? (
                    <select
                      value={form.reference_tier}
                      onChange={(e) => update("reference_tier", e.target.value as ReferenceTier)}
                      style={{ maxWidth: 260, marginTop: 8 }}
                    >
                      <option value="A">{REFERENCE_TIER_LABELS.A}</option>
                      <option value="B">{REFERENCE_TIER_LABELS.B}</option>
                    </select>
                  ) : null}
                  <div className="hint">
                    只把官方接口或可信云厂商的通道设为参照。没有参照的模型会退回用历史快照和多个中转交叉对比，结论会保守一些。
                  </div>
                </div>
              </>
            ) : (
              <>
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
              <div className="chip-row">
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
              <div className="chip-row">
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
              <div className="chip-row">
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
              </>
            )}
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
        <div className="table-wrap">
        <table className="list-table">
          <thead>
            <tr>
              <th>显示名称</th>
              <th>上游模型名</th>
              <th>标准模型名</th>
              <th>{isText ? "单价（元/百万 token）" : "计费方式"}</th>
              <th>{isText ? "能力 / 参照" : "能力"}</th>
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
                {m.modality === "text" ? (
                  <>
                    <td style={{ whiteSpace: "nowrap" }}>
                      入 {m.price_input} / 出 {m.price_output}
                    </td>
                    <td className="muted">
                      上下文 {formatContext(m.context_window)}
                      {m.supports_tools ? " · 工具" : ""}
                      {m.supports_reasoning ? " · 思考" : ""}
                      {m.is_reference && m.reference_tier ? (
                        <div>
                          <span className="badge badge-ok">参照 {REFERENCE_TIER_LABELS[m.reference_tier]}</span>
                        </div>
                      ) : null}
                    </td>
                  </>
                ) : (
                  <>
                    <td style={{ whiteSpace: "nowrap" }}>
                      {BILLING_LABELS[m.price_unit] || m.price_unit}
                    </td>
                    <td className="muted">
                      {(m.ratios || []).join(" ")}
                      <br />
                      {(m.durations || []).join("/")}s · {(m.resolutions || []).join(" ")}
                    </td>
                  </>
                )}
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
                    <button className="btn btn-sm btn-danger" onClick={() => remove(m)}>
                      删除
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
    </div>
  );
}
