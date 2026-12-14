"use client";

import { useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import {
  api,
  ApiError,
  formatMs,
  ModelInfo,
  Provider,
  User,
} from "../../lib/api";

function intersectStrings(lists: string[][]): string[] {
  if (lists.length === 0) return [];
  return lists.reduce((acc, cur) => acc.filter((value) => cur.includes(value)));
}

function intersectNumbers(lists: number[][]): number[] {
  if (lists.length === 0) return [];
  return lists.reduce((acc, cur) => acc.filter((value) => cur.includes(value)));
}

export default function WorkbenchPage() {
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  const [providers, setProviders] = useState<Provider[]>([]);
  const [models, setModels] = useState<Record<number, ModelInfo[]>>({});
  const [selectedProviders, setSelectedProviders] = useState<number[]>([]);
  const [selectedModels, setSelectedModels] = useState<number[]>([]);
  const [prompt, setPrompt] = useState("");
  const [ratio, setRatio] = useState("16:9");
  const [duration, setDuration] = useState(5);
  const [resolution, setResolution] = useState("720p");
  const [count, setCount] = useState(1);
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    async function load() {
      try {
        const me = await api<{ user: User }>("/api/auth/me");
        setUser(me.user);
        const list = await api<Provider[]>("/api/providers");
        const enabled = list.filter((item) => item.enabled);
        setProviders(enabled);
        const entries = await Promise.all(
          enabled.map(async (item) => {
            const rows = await api<ModelInfo[]>("/api/providers/" + item.id + "/models");
            return [item.id, rows.filter((m) => m.enabled)] as const;
          })
        );
        setModels(Object.fromEntries(entries));
        setSelectedProviders(enabled.map((item) => item.id));
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          router.replace("/login");
          return;
        }
        setError(err instanceof ApiError ? err.message : "加载失败");
      } finally {
        setLoading(false);
      }
    }
    load();
  }, [router]);

  const allModels = useMemo(() => Object.values(models).flat(), [models]);

  const chosen = useMemo(
    () => allModels.filter((item) => selectedModels.includes(item.id)),
    [allModels, selectedModels]
  );

  const ratioOptions = useMemo(() => {
    if (chosen.length === 0) return ["16:9", "9:16", "1:1", "4:3", "21:9"];
    const values = intersectStrings(chosen.map((m) => m.ratios));
    return values.length ? values : ["16:9"];
  }, [chosen]);

  const durationOptions = useMemo(() => {
    if (chosen.length === 0) return [5, 10];
    const values = intersectNumbers(chosen.map((m) => m.durations));
    return values.length ? values : [5, 10];
  }, [chosen]);

  const resolutionOptions = useMemo(() => {
    if (chosen.length === 0) return ["720p"];
    const values = intersectStrings(chosen.map((m) => m.resolutions));
    return values.length ? values : ["720p"];
  }, [chosen]);

  useEffect(() => {
    if (!ratioOptions.includes(ratio)) setRatio(ratioOptions[0]);
  }, [ratioOptions, ratio]);

  useEffect(() => {
    if (!durationOptions.includes(duration)) setDuration(durationOptions[0]);
  }, [durationOptions, duration]);

  useEffect(() => {
    if (!resolutionOptions.includes(resolution)) setResolution(resolutionOptions[0]);
  }, [resolutionOptions, resolution]);

  const jobCount = chosen.length * count;
  const estimatedCost = chosen.reduce((sum, item) => {
    const unit = item.price_unit === "second" ? item.price_per_run * duration : item.price_per_run;
    return sum + unit * count;
  }, 0);
  const estimate = useMemo(() => {
    let seconds = 0;
    let samples = 0;
    let history = true;
    const activeProviders = providers.filter((item) => selectedProviders.includes(item.id));
    for (const provider of activeProviders) {
      const modelCount = chosen.filter((model) => model.provider_id === provider.id).length;
      if (modelCount === 0) continue;
      const hasHistory = (provider.sample_count || 0) >= 3 && !!provider.p50_ms;
      if (!hasHistory) history = false;
      samples += provider.sample_count || 0;
      const base = hasHistory && provider.p50_ms ? provider.p50_ms / 1000 : 300;
      const waves = Math.ceil((modelCount * count) / Math.max(provider.concurrency, 1));
      seconds = Math.max(seconds, waves * base);
    }
    return {
      seconds: seconds > 0 ? Math.round(seconds + 60) : 0,
      history,
      samples,
    };
  }, [providers, selectedProviders, chosen, count]);

  function toggleProvider(id: number) {
    const on = selectedProviders.includes(id);
    if (on) {
      setSelectedProviders((prev) => prev.filter((value) => value !== id));
      setSelectedModels((prev) =>
        prev.filter((modelId) => {
          const model = allModels.find((item) => item.id === modelId);
          return model ? model.provider_id !== id : false;
        })
      );
    } else {
      setSelectedProviders((prev) => [...prev, id]);
    }
  }

  function toggleModel(id: number) {
    setSelectedModels((prev) =>
      prev.includes(id) ? prev.filter((value) => value !== id) : [...prev, id]
    );
  }

  async function logout() {
    await api("/api/auth/logout", { method: "POST" }).catch(() => undefined);
    router.replace("/login");
  }

  async function submit() {
    if (!prompt.trim()) {
      setError("请填写提示词");
      return;
    }
    if (chosen.length === 0) {
      setError("请至少选择一个模型");
      return;
    }
    setSubmitting(true);
    setError("");
    try {
      const targets = providers
        .filter((item) => selectedProviders.includes(item.id))
        .map((item) => ({
          provider_id: item.id,
          model_ids: chosen
            .filter((model) => model.provider_id === item.id)
            .map((model) => model.id),
        }))
        .filter((target) => target.model_ids.length > 0);

      const result = await api<{ batch_id: string }>("/api/batches", {
        method: "POST",
        body: JSON.stringify({
          name: new Date().toLocaleString("zh-CN") + " 批次",
          targets,
          prompt,
          ratio,
          duration,
          resolution,
          count,
        }),
      });
      router.push("/runs/" + result.batch_id);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "提交失败");
    } finally {
      setSubmitting(false);
    }
  }

  if (loading) {
    return (
      <div className="shell">
        <p className="muted">加载中…</p>
      </div>
    );
  }

  return (
    <div className="shell">
      <div className="topbar">
        <div className="brand">视频生成测试平台</div>
        <div className="muted">
          {user ? user.display_name || user.username : ""}
          <button className="btn" style={{ marginLeft: 12 }} onClick={logout}>
            退出
          </button>
        </div>
      </div>

      {error ? <div className="alert alert-error">{error}</div> : null}

      <div className="two-col">
        <div>
          <div className="card">
            <h2 className="section-title">平台</h2>
            <div className="grid grid-3">
              {providers.map((item) => (
                <div
                  key={item.id}
                  className={"chip" + (selectedProviders.includes(item.id) ? " active" : "")}
                  onClick={() => toggleProvider(item.id)}
                  style={{ justifyContent: "space-between", padding: "10px 14px" }}
                >
                  <span>{item.name}</span>
                  <span className="muted">{item.model_count} 个模型</span>
                </div>
              ))}
              {providers.length === 0 ? (
                <p className="muted">还没有可用平台，请先在设置中添加。</p>
              ) : null}
            </div>
          </div>

          <div className="card">
            <h2 className="section-title">模型</h2>
            <div className="grid grid-2">
              {providers
                .filter((item) => selectedProviders.includes(item.id))
                .map((provider) =>
                  (models[provider.id] || []).map((model) => (
                    <div
                      key={model.id}
                      className={"chip" + (selectedModels.includes(model.id) ? " active" : "")}
                      onClick={() => toggleModel(model.id)}
                      style={{ justifyContent: "space-between", padding: "10px 14px" }}
                    >
                      <span>{model.alias}</span>
                      <span className="muted">¥{model.price_per_run}</span>
                    </div>
                  ))
                )}
            </div>
          </div>

          <div className="card">
            <h2 className="section-title">提示词</h2>
            <textarea
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              placeholder="描述画面内容、风格、镜头运动…"
              maxLength={2000}
            />
            <div className="muted" style={{ marginTop: 6 }}>
              {prompt.length} / 2000
            </div>

            <div className="grid grid-3" style={{ marginTop: 16 }}>
              <div className="field">
                <label>比例</label>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                  {ratioOptions.map((value) => (
                    <span
                      key={value}
                      className={"chip" + (ratio === value ? " active" : "")}
                      onClick={() => setRatio(value)}
                    >
                      {value}
                    </span>
                  ))}
                </div>
              </div>
              <div className="field">
                <label>时长</label>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                  {durationOptions.map((value) => (
                    <span
                      key={value}
                      className={"chip" + (duration === value ? " active" : "")}
                      onClick={() => setDuration(value)}
                    >
                      {value}s
                    </span>
                  ))}
                </div>
              </div>
              <div className="field">
                <label>分辨率</label>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                  {resolutionOptions.map((value) => (
                    <span
                      key={value}
                      className={"chip" + (resolution === value ? " active" : "")}
                      onClick={() => setResolution(value)}
                    >
                      {value}
                    </span>
                  ))}
                </div>
              </div>
            </div>

            <div className="field" style={{ marginBottom: 0 }}>
              <label>每个组合生成条数</label>
              <div style={{ display: "flex", gap: 8 }}>
                {[1, 2, 3].map((value) => (
                  <span
                    key={value}
                    className={"chip" + (count === value ? " active" : "")}
                    onClick={() => setCount(value)}
                  >
                    {value}
                  </span>
                ))}
              </div>
            </div>
          </div>
        </div>

        <div className="estimate">
          <div className="card">
            <h2 className="section-title">本次预估</h2>
            <div className="estimate-row">
              <span>任务数</span>
              <strong>{jobCount}</strong>
            </div>
            <div className="estimate-row">
              <span>预估耗时</span>
              <strong>{formatMs(estimate.seconds * 1000)}</strong>
            </div>
            <p className="muted" style={{ marginTop: 2, marginBottom: 8 }}>
              {estimate.history
                ? "基于 " + estimate.samples + " 条历史 P50"
                : "历史样本不足，按 5 分钟/波估算"}
            </p>
            <div className="estimate-row">
              <span>预估成本</span>
              <strong>¥{estimatedCost.toFixed(2)}</strong>
            </div>
            <button
              className="btn btn-primary"
              style={{ width: "100%", marginTop: 16 }}
              disabled={submitting || jobCount === 0}
              onClick={submit}
            >
              {submitting ? "提交中…" : "开始生成"}
            </button>
            <p className="muted" style={{ marginTop: 12 }}>
              提交后自动跳转任务墙，生成进度实时更新。
            </p>
          </div>
        </div>
      </div>
    </div>
  );
}