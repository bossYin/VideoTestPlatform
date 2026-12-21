"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { api, ApiError } from "../../../lib/api";
import {
  CALIBRATE_TIER,
  DRAW_TIER,
  CATEGORY_LABELS,
  daysAgo,
  STALE_DAYS,
  Suite,
  TargetGroup,
  TargetModel,
} from "../../../lib/text";
import { IconArrowLeft, IconSettings } from "../../../components/icons";

export default function NewTextBatchPage() {
  const router = useRouter();
  const [suites, setSuites] = useState<Suite[]>([]);
  const [groups, setGroups] = useState<TargetGroup[]>([]);
  const [suiteId, setSuiteId] = useState("");
  const [tier, setTier] = useState("quick");
  const [selected, setSelected] = useState<number[]>([]);
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [modelFilter, setModelFilter] = useState("");
  const [providerFilter, setProviderFilter] = useState("");

  useEffect(() => {
    Promise.all([api<Suite[]>("/api/text/suites"), api<TargetGroup[]>("/api/text/targets")])
      .then(([s, g]) => {
        setSuites(s);
        setGroups(g);
        // 默认选第一个能用的私有题库；内置题库只是示例，分数和正式题库不能比
        const ok = s.filter((x) => !x.error);
        setSuiteId((cur) => cur || (ok.find((x) => !x.builtin) ?? ok[0])?.id || "");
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

  const providers = useMemo(() => {
    const seen = new Map<number, string>();
    for (const g of groups) for (const m of g.models) seen.set(m.provider_id, m.provider_name);
    return [...seen.entries()].sort((a, b) => a[1].localeCompare(b[1]));
  }, [groups]);

  // 按模型、按中转筛选后看得到的通道
  const visible = useMemo(
    () =>
      groups
        .filter((g) => !modelFilter || g.canonical_model === modelFilter)
        .map((g) => ({
          ...g,
          models: g.models.filter((m) => !providerFilter || String(m.provider_id) === providerFilter),
        }))
        .filter((g) => g.models.length > 0),
    [groups, modelFilter, providerFilter],
  );
  const visibleIds = visible.flatMap((g) => g.models.filter((m) => m.enabled).map((m) => m.id));
  const allVisibleSelected = visibleIds.length > 0 && visibleIds.every((id) => selected.includes(id));

  const referenceIds = new Set(groups.map((g) => g.reference?.provider_model_id).filter(Boolean) as number[]);
  const selectedRefs = selected.filter((id) => referenceIds.has(id)).length;

  // 已在当前题库版本、当前档位下有成绩，且不到 30 天：提示不必重跑
  function recentScore(model: TargetModel): number | null {
    if (!suite) return null;
    const hit = (model.scores || []).find(
      (s) => s.suite_id === suite.id && s.suite_version === suite.version && s.tier === tier,
    );
    const days = daysAgo(hit?.created_at);
    return days !== null && days < STALE_DAYS ? days : null;
  }
  const recentSelected = groups
    .flatMap((g) => g.models)
    .filter((m) => selected.includes(m.id) && recentScore(m) !== null);

  function toggle(id: number) {
    setSelected((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  }

  function toggleVisible() {
    setSelected((prev) =>
      allVisibleSelected ? prev.filter((id) => !visibleIds.includes(id)) : [...new Set([...prev, ...visibleIds])],
    );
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
            代码生成 / 新建测评
          </div>
          <h1 className="title">新建代码生成模型测评</h1>
          <div className="subtitle">勾选要测的通道，只跑勾选的；和原厂比较用榜单上已有的原厂基准</div>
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
                      ? "校准：只跑代码题，每题 1 次，不分参照。选 3 到 5 个强弱不同的通道，用来按区分度筛题"
                      : tier === DRAW_TIER
                        ? "绘图：只画 SVG（鹈鹕骑自行车等 3 道题，每题画一张），几分钟出图；不算能力分，画的图进榜单的画廊"
                        : "快速档用于日常巡检；只有完整档的成绩进榜单"}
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
                <>
                  <div className="form-grid" style={{ marginBottom: 12 }}>
                    <div className="field" style={{ marginBottom: 0 }}>
                      <label htmlFor="model-filter">按模型</label>
                      <select id="model-filter" value={modelFilter} onChange={(e) => setModelFilter(e.target.value)}>
                        <option value="">全部模型</option>
                        {groups.map((g) => (
                          <option key={g.canonical_model} value={g.canonical_model}>
                            {g.canonical_model}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div className="field" style={{ marginBottom: 0 }}>
                      <label htmlFor="provider-filter">按中转</label>
                      <select
                        id="provider-filter"
                        value={providerFilter}
                        onChange={(e) => setProviderFilter(e.target.value)}
                      >
                        <option value="">全部中转</option>
                        {providers.map(([id, label]) => (
                          <option key={id} value={String(id)}>
                            {label}
                          </option>
                        ))}
                      </select>
                    </div>
                  </div>
                  <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 12 }}>
                    <button type="button" className="btn btn-sm" onClick={toggleVisible} disabled={!visibleIds.length}>
                      {allVisibleSelected ? "取消全选" : modelFilter || providerFilter ? "全选筛选结果" : "全选"}
                    </button>
                    {selected.length ? (
                      <button type="button" className="btn btn-sm" onClick={() => setSelected([])}>
                        清空
                      </button>
                    ) : null}
                    <span className="muted">已选 {selected.length} 个通道</span>
                  </div>
                  <div className="grid grid-2">
                    {visible.flatMap((group) => [
                      <div className="option-group-label" key={"g" + group.canonical_model}>
                        {group.canonical_model}
                        {" · "}
                        {group.reference
                          ? `参照：${group.reference.label}（${group.reference.tier} 级），勾选它就是跑原厂基准`
                          : "没有参照通道，和同模型其他通道交叉对比"}
                      </div>,
                      ...group.models.map((model) => {
                        const isRef = group.reference?.provider_model_id === model.id;
                        const recent = recentScore(model);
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
                                {recent !== null ? ` · ${recent === 0 ? "今天" : `${recent} 天前`}测过` : ""}
                              </div>
                            </div>
                            {isRef ? <span className="option-side">参照</span> : null}
                          </div>
                        );
                      }),
                    ])}
                  </div>
                </>
              )}
            </div>
          </div>

          <div>
            <div className="card estimate">
              <h2 className="section-title">预估</h2>
              <div className="muted">通道</div>
              <div className="stat-value">{selected.length}</div>
              {!calibrating && tier !== DRAW_TIER && selectedRefs ? (
                <div className="muted" style={{ marginTop: 4 }}>
                  其中 {selectedRefs} 个参照通道，跑完成为原厂基准
                </div>
              ) : null}
              <div className="muted" style={{ marginTop: 12 }}>
                每个通道约 {tierInfo?.calls_per_model ?? "-"} 次调用
              </div>
              <div className="hint">不支持思考的模型会跳过思考题，实际调用会略少；精确费用在建批次后显示。</div>
              {recentSelected.length ? (
                <div className="hint" style={{ color: "var(--warning-text)" }}>
                  {recentSelected.map((m) => m.alias).join("、")} 在这个题库版本、这个档位下 {STALE_DAYS}{" "}
                  天内测过，已在榜单上，不必重跑
                </div>
              ) : null}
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
