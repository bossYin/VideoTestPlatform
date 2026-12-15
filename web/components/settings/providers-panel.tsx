"use client";

import { useEffect, useMemo, useState } from "react";
import { api, ApiError, Provider, ProtocolInfo } from "../../lib/api";

type FormState = {
  id: number | null;
  name: string;
  protocol: string;
  base_url: string;
  task_path: string;
  api_key: string;
  auth_header: string;
  auth_prefix: string;
  concurrency: number;
  timeout_s: number;
  supports_image_ref: boolean;
  supports_video_ref: boolean;
  notice: string;
};

const DEFAULT_TIMEOUT = 1000;

function emptyForm(protocol: ProtocolInfo | undefined): FormState {
  return {
    id: null,
    name: "",
    protocol: protocol?.key || "ark",
    base_url: protocol?.default_base_url || "",
    task_path: protocol?.default_task_path || "",
    api_key: "",
    auth_header: "Authorization",
    auth_prefix: "Bearer",
    concurrency: 3,
    timeout_s: DEFAULT_TIMEOUT,
    supports_image_ref: protocol?.supports_image_ref ?? true,
    supports_video_ref: protocol?.supports_video_ref ?? true,
    notice: "",
  };
}

export default function ProvidersPanel({ onChanged }: { onChanged?: () => void }) {
  const [protocols, setProtocols] = useState<ProtocolInfo[]>([]);
  const [providers, setProviders] = useState<Provider[]>([]);
  const [form, setForm] = useState<FormState | null>(null);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [probing, setProbing] = useState<number | null>(null);

  async function load() {
    const [protos, list] = await Promise.all([
      api<ProtocolInfo[]>("/api/providers/protocols"),
      api<Provider[]>("/api/providers"),
    ]);
    setProtocols(protos);
    setProviders(list);
  }

  useEffect(() => {
    load().catch((err) => setError(err instanceof ApiError ? err.message : "加载失败"));
  }, []);

  const protocol = useMemo(
    () => protocols.find((item) => item.key === form?.protocol),
    [protocols, form?.protocol]
  );

  function update<K extends keyof FormState>(key: K, value: FormState[K]) {
    setForm((prev) => (prev ? { ...prev, [key]: value } : prev));
  }

  function changeProtocol(key: string) {
    const info = protocols.find((item) => item.key === key);
    setForm((prev) => {
      if (!prev) return prev;
      const old = protocols.find((item) => item.key === prev.protocol);
      return {
        ...prev,
        protocol: key,
        // 地址和路径还是上一个协议的默认值时，跟着切换
        base_url:
          !prev.base_url || prev.base_url === old?.default_base_url
            ? info?.default_base_url || ""
            : prev.base_url,
        task_path: info?.default_task_path || "",
        supports_image_ref: info?.supports_image_ref ?? true,
        supports_video_ref: info?.supports_video_ref ?? true,
      };
    });
  }

  function startCreate() {
    setError("");
    setMessage("");
    setShowAdvanced(false);
    setForm(emptyForm(protocols[0]));
  }

  function startEdit(item: Provider) {
    setError("");
    setMessage("");
    setShowAdvanced(item.auth_header !== "Authorization" || item.auth_prefix !== "Bearer");
    setForm({
      id: item.id,
      name: item.name,
      protocol: item.protocol,
      base_url: item.base_url,
      task_path: item.task_path,
      api_key: "",
      auth_header: item.auth_header,
      auth_prefix: item.auth_prefix,
      concurrency: item.concurrency,
      timeout_s: item.timeout_s,
      supports_image_ref: item.supports_image_ref,
      supports_video_ref: item.supports_video_ref,
      notice: item.notice,
    });
  }

  async function save() {
    if (!form) return;
    if (!form.name.trim()) return setError("请填写平台名称");
    if (!/^https?:\/\//.test(form.base_url.trim())) return setError("接口地址要以 http:// 或 https:// 开头");
    if (form.id === null && form.api_key.trim().length < 8) return setError("请填写 API Key（至少 8 位）");

    const body: Record<string, unknown> = {
      name: form.name.trim(),
      protocol: form.protocol,
      base_url: form.base_url.trim(),
      concurrency: form.concurrency,
      timeout_s: form.timeout_s,
      auth_header: form.auth_header.trim() || "Authorization",
      auth_prefix: form.auth_prefix.trim(),
      supports_image_ref: form.supports_image_ref,
      supports_video_ref: form.supports_video_ref,
      notice: form.notice.trim(),
    };
    if (protocol?.task_path_editable) body.task_path = form.task_path.trim();
    if (form.api_key.trim()) body.api_key = form.api_key.trim();

    setBusy(true);
    setError("");
    try {
      if (form.id === null) {
        await api("/api/providers", { method: "POST", body: JSON.stringify(body) });
        setMessage("已添加「" + form.name + "」。下一步：到「模型」页给它添加模型，再点「测试连通」确认密钥可用。");
      } else {
        await api("/api/providers/" + form.id, { method: "PATCH", body: JSON.stringify(body) });
        setMessage("已保存「" + form.name + "」");
      }
      setForm(null);
      await load();
      onChanged?.();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "保存失败");
    } finally {
      setBusy(false);
    }
  }

  async function probe(item: Provider) {
    setProbing(item.id);
    setError("");
    setMessage("");
    try {
      const result = await api<{ ok: boolean; message: string }>(
        "/api/providers/" + item.id + "/probe",
        { method: "POST" }
      );
      if (result.ok) setMessage("「" + item.name + "」连通正常：" + result.message);
      else setError("「" + item.name + "」连通异常：" + result.message);
    } catch (err) {
      setError("「" + item.name + "」" + (err instanceof ApiError ? err.message : "连通失败"));
    } finally {
      setProbing(null);
    }
  }

  async function toggle(item: Provider) {
    setError("");
    try {
      await api("/api/providers/" + item.id, {
        method: "PATCH",
        body: JSON.stringify({ enabled: !item.enabled }),
      });
      await load();
      onChanged?.();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "操作失败");
    }
  }

  return (
    <div>
      {error ? <div className="alert alert-error">{error}</div> : null}
      {message ? <div className="alert alert-info">{message}</div> : null}

      {form ? (
        <div className="card">
          <h2 className="section-title">{form.id === null ? "添加中转平台" : "编辑「" + form.name + "」"}</h2>
          <div className="form-grid">
            <div className="field">
              <label>平台名称</label>
              <input type="text" value={form.name} onChange={(e) => update("name", e.target.value)} placeholder="例如：XX 中转" />
            </div>
            <div className="field">
              <label>接口类型</label>
              <select value={form.protocol} onChange={(e) => changeProtocol(e.target.value)}>
                {protocols.map((item) => (
                  <option key={item.key} value={item.key}>
                    {item.label}
                  </option>
                ))}
              </select>
              {protocol ? <div className="hint">{protocol.description}</div> : null}
            </div>
            <div className="field full">
              <label>接口地址</label>
              <input type="text" value={form.base_url} onChange={(e) => update("base_url", e.target.value)} placeholder="https://..." />
              <div className="hint">中转给的根地址，不含后面的接口路径。</div>
            </div>
            {protocol?.task_path_editable ? (
              <div className="field full">
                <label>任务接口路径</label>
                <input type="text" value={form.task_path} onChange={(e) => update("task_path", e.target.value)} />
                <div className="hint">
                  提交任务 = POST 地址 + 路径；查询任务 = GET 地址 + 路径 + /任务ID。中转文档里写的是 {protocol.default_task_path} 就不用改。
                </div>
              </div>
            ) : null}
            <div className="field full">
              <label>API Key</label>
              <input
                type="password"
                autoComplete="new-password"
                value={form.api_key}
                onChange={(e) => update("api_key", e.target.value)}
                placeholder={
                  form.id === null
                    ? "粘贴中转给你的密钥"
                    : "留空表示不修改（当前尾号 " +
                      (providers.find((p) => p.id === form.id)?.api_key_tail || "-") +
                      "）"
                }
              />
              <div className="hint">密钥加密保存，页面上只显示尾号。</div>
            </div>
            <div className="field">
              <label>同时生成条数上限（并发）</label>
              <input
                type="number"
                min={1}
                max={20}
                value={form.concurrency}
                onChange={(e) => update("concurrency", Number(e.target.value) || 1)}
              />
            </div>
            <div className="field">
              <label>超时时间（秒）</label>
              <input
                type="number"
                min={60}
                max={3600}
                value={form.timeout_s}
                onChange={(e) => update("timeout_s", Number(e.target.value) || DEFAULT_TIMEOUT)}
              />
              <div className="hint">从提交起超过这个时间还没生成完，就判为超时。默认 {DEFAULT_TIMEOUT} 秒。</div>
            </div>
            <div className="field full">
              <label>支持的参考素材</label>
              <label className="checkbox" style={{ fontWeight: 500 }}>
                <input
                  type="checkbox"
                  checked={form.supports_image_ref}
                  onChange={(e) => update("supports_image_ref", e.target.checked)}
                />
                参考图 / 首尾帧
              </label>
              <label className="checkbox" style={{ fontWeight: 500 }}>
                <input
                  type="checkbox"
                  checked={form.supports_video_ref}
                  onChange={(e) => update("supports_video_ref", e.target.checked)}
                />
                参考视频
              </label>
            </div>
            <div className="field full">
              <label>给投放同事的提示（可选）</label>
              <input
                type="text"
                value={form.notice}
                onChange={(e) => update("notice", e.target.value)}
                placeholder={protocol?.notice || "例如：该平台不支持参考视频"}
              />
              <div className="hint">会显示在「新建测试」页该平台下方。留空则用默认提示。</div>
            </div>
          </div>

          <div style={{ marginBottom: 12 }}>
            <span className="muted" style={{ cursor: "pointer" }} onClick={() => setShowAdvanced((v) => !v)}>
              {showAdvanced ? "▾" : "▸"} 高级：鉴权方式
            </span>
          </div>
          {showAdvanced ? (
            <div className="form-grid">
              <div className="field">
                <label>鉴权请求头</label>
                <input type="text" value={form.auth_header} onChange={(e) => update("auth_header", e.target.value)} />
              </div>
              <div className="field">
                <label>密钥前缀</label>
                <input type="text" value={form.auth_prefix} onChange={(e) => update("auth_prefix", e.target.value)} />
                <div className="hint">
                  实际发送：{form.auth_header || "Authorization"}: {form.auth_prefix ? form.auth_prefix + " " : ""}
                  &lt;密钥&gt;。前缀留空则只发密钥本身。
                </div>
              </div>
            </div>
          ) : null}

          <div className="row-actions">
            <button className="btn btn-primary" disabled={busy} onClick={save}>
              {busy ? "保存中…" : "保存"}
            </button>
            <button className="btn" onClick={() => setForm(null)}>
              取消
            </button>
          </div>
        </div>
      ) : (
        <div style={{ marginBottom: 16 }}>
          <button className="btn btn-primary" onClick={startCreate} disabled={protocols.length === 0}>
            + 添加中转平台
          </button>
        </div>
      )}

      <div className="card" style={{ marginTop: 16 }}>
        <div className="table-wrap">
        <table className="list-table">
          <thead>
            <tr>
              <th>名称</th>
              <th>接口类型</th>
              <th>密钥</th>
              <th>并发 / 超时</th>
              <th>参考素材</th>
              <th>状态</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            {providers.map((item) => (
              <tr key={item.id}>
                <td>
                  <strong>{item.name}</strong>
                  <div className="hint">{item.base_url}</div>
                </td>
                <td>{item.protocol_label}</td>
                <td>{item.has_key ? "尾号 " + item.api_key_tail : <span className="badge badge-bad">未配置</span>}</td>
                <td>
                  {item.concurrency} / {item.timeout_s}s
                </td>
                <td>
                  {item.supports_image_ref ? "图 ✓" : "图 ✗"} · {item.supports_video_ref ? "视频 ✓" : "视频 ✗"}
                </td>
                <td>
                  <span className={"badge " + (item.enabled ? "badge-ok" : "badge-pending")}>
                    {item.enabled ? "启用" : "停用"}
                  </span>
                </td>
                <td>
                  <div className="row-actions">
                    <button className="btn btn-sm" onClick={() => startEdit(item)}>
                      编辑
                    </button>
                    <button className="btn btn-sm" disabled={probing === item.id} onClick={() => probe(item)}>
                      {probing === item.id ? "测试中…" : "测试连通"}
                    </button>
                    <button className={"btn btn-sm" + (item.enabled ? " btn-danger" : "")} onClick={() => toggle(item)}>
                      {item.enabled ? "停用" : "启用"}
                    </button>
                  </div>
                </td>
              </tr>
            ))}
            {providers.length === 0 ? (
              <tr>
                <td colSpan={7} className="muted">
                  还没有平台，点上方「添加中转平台」。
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
