"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { api, ApiError } from "../../../lib/api";
import { CALIBRATE_TIER, CATEGORY_LABELS, Suite, TargetGroup } from "../../../lib/text";
import { IconArrowLeft, IconSettings } from "../../../components/icons";

export default function NewTextBatchPage() {
  const router = useRouter();
  const [suites, setSuites] = useState<Suite[]>([]);
  const [groups, setGroups] = useState<TargetGroup[]>([]);
  const [suiteId, setSuiteId] = useState("default");
  const [tier, setTier] = useState("quick");
  const [selected, setSelected] = useState<number[]>([]);
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    Promise.all([api<Suite[]>("/api/text/suites"), api<TargetGroup[]>("/api/text/targets")])
      .then(([s, g]) => {
        setSuites(s);
        setGroups(g);
      })
      .catch((err) => {
        if (err instanceof ApiError && err.status === 401) {
          router.replace("/login");
          return;
        }
        setError(err instanceof ApiError ? err.message : "加载失败");
      })
      .finally(() => setLoading(false));
  }, [router]);

  const suite = suites.find((s) => s.id === suiteId && !s.error);
  const tierInfo = suite?.tiers?.find((t) => t.key === tier);

  const calibrating = tier === CALIBRATE_TIER;

  // 选中的模型加上会被自动带上的参照通道，用于估算调用次数；校准批次不带参照
  const channelCount = useMemo(() => {
    const ids = new Set(selected);
    if (calibrating) return ids.size;
    for (const group of groups) {
      if (group.reference && group.models.some((m) => selected.includes(m.id))) {
        ids.add(group.reference.provider_model_id);
      }
    }
    return ids.size;
  }, [groups, selected, calibrating]);

  function toggle(id: number) {
    setSelected((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  }

  async function submit() {
    setError("");
    setSubmitting(true);
    try {
      const data = await api<{ batch_id: string }>("/api/text/batches", {
        method: "POST",
        body: JSON.stringify({
          name,
          model_ids: selected,
          suite_id: suiteId,
          tier,
        }),
      });
      router.push("/text/" + data.batch_id);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "创建失败");
      setSubmitting(false);
    }
  }

  return (
    <div className="shell">
      <div className="topbar">
        <div>
          <div className="eyebrow">
            <Link href="/text">模型测评</Link> / 新建测评
          </div>
          <h1 className="title">新建代码生成模型测评</h1>
          <div className="subtitle">选要测的中转通道，参照通道会按标准模型自动带上</div>
        </div>
        <Link href="/text" className="btn">
          <IconArrowLeft size={15} />
          返回
        </Link>
      </div>

      {error ? <div className="alert alert-error">{error}</div> : null}

      {loading ? (
        <div className="loading">
          <span className="spinner" />
          加载中…
        </div>
      ) : (
        <div className="two-col">
          <div>
            <div className="card">
              <h2 className="section-title">题库与档位</h2>
              <div className="form-grid">
                <div className="field">
                  <label htmlFor="suite">题库</label>
                  <select id="suite" value={suiteId} onChange={(e) => setSuiteId(e.target.value)}>
                    {suites.map((s) => (
                      <option key={s.id} value={s.id} disabled={Boolean(s.error)}>
                        {s.name}
                        {s.builtin ? "（内置）" : ""}
                        {s.error ? "（格式错误）" : ""}
                      </option>
                    ))}
                  </select>
                  {suite ? (
                    <div className="hint">
                      {suite.description} 版本 {suite.version}；
                      {Object.entries(suite.items || {})
                        .map(([k, n]) => `${CATEGORY_LABELS[k] || k} ${n} 题`)
                        .join("、")}
                    </div>
                  ) : null}
                  {suites
                    .filter((s) => s.error)
                    .map((s) => (
                      <div className="hint" key={s.id} style={{ color: "var(--danger-text)" }}>
                        题库 {s.id}：{s.error}
                      </div>
                    ))}
                </div>
                <div className="field">
                  <div className="field-label">档位</div>
                  <div className="chip-row">
                    {(suite?.tiers || []).map((t) => (
                      <span
                        key={t.key}
                        className={"chip" + (tier === t.key ? " active" : "")}
                        onClick={() => setTier(t.key)}
                      >
                        {t.label}
                      </span>
                    ))}
                  </div>
                  <div className="hint">
                    {calibrating
                      ? "校准：只跑代码题，每题 5 次，不自动带参照。选 3 到 5 个强弱不同的通道，用来按区分度筛题"
                      : "快速档用于日常巡检，完整档用于新接入的通道"}
                  </div>
                </div>
                <div className="field full">
                  <label htmlFor="name">名称（可选）</label>
                  <input
                    id="name"
                    type="text"
                    value={name}
                    maxLength={128}
                    placeholder="例如：DeepSeek 各通道周检"
                    onChange={(e) => setName(e.target.value)}
                  />
                </div>
              </div>
            </div>

            <div className="card">
              <h2 className="section-title">要测的通道</h2>
              {groups.length === 0 ? (
                <div className="empty" style={{ padding: "28px 12px" }}>
                  <div className="empty-title">还没有代码生成模型</div>
                  <div style={{ marginBottom: 16 }}>先在设置里添加代码生成平台和模型</div>
                  <Link href="/settings" className="btn">
                    <IconSettings size={15} />
                    去设置
                  </Link>
                </div>
              ) : (
                <div className="grid grid-2">
                  {groups.flatMap((group) => [
                    <div className="option-group-label" key={"g" + group.canonical_model}>
                      {group.canonical_model}
                      {" · "}
                      {group.reference
                        ? `参照：${group.reference.label}（${group.reference.tier} 级）`
                        : "没有参照，只记录不比较"}
                    </div>,
                    ...group.models.map((model) => {
                      const isRef = group.reference?.provider_model_id === model.id;
                      return (
                        <div
                          key={model.id}
                          className={
                            "option" +
                            (selected.includes(model.id) ? " active" : "") +
                            (model.enabled ? "" : " disabled")
                          }
                          onClick={() => model.enabled && toggle(model.id)}
                        >
                          <div className="option-main">
                            <div className="option-title">{model.alias}</div>
                            <div className="option-sub">
                              {model.provider_name} · {model.protocol_label}
                              {model.enabled ? "" : " · 已停用"}
                            </div>
                          </div>
                          {isRef ? <span className="option-side">参照</span> : null}
                        </div>
                      );
                    }),
                  ])}
                </div>
              )}
            </div>
          </div>

          <div>
            <div className="card estimate">
              <h2 className="section-title">预估</h2>
              <div className="muted">{calibrating ? "通道" : "通道（含参照）"}</div>
              <div className="stat-value">{channelCount}</div>
              <div className="muted" style={{ marginTop: 12 }}>
                每个通道约 {tierInfo?.calls_per_model ?? "-"} 次调用
              </div>
              <div className="hint">不支持思考的模型会跳过思考题，实际调用会略少；精确费用在建批次后显示。</div>
              <button
                className="btn btn-primary"
                style={{ width: "100%", marginTop: 16 }}
                disabled={selected.length === 0 || !suite || submitting}
                onClick={submit}
              >
                {submitting ? "创建中…" : "开始测评"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
