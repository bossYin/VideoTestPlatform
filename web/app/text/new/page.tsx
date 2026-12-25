"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { api, ApiError } from "../../../lib/api";
import {
  CALIBRATE_TIER,
  DRAW_TIER,
  PICK_TIER,
  CATEGORY_LABELS,
  daysAgo,
  ProbeInfo,
  STALE_DAYS,
  Suite,
  TargetGroup,
  TargetModel,
} from "../../../lib/text";
import { ProbePicker } from "./probe-picker";
import { IconArrowLeft, IconSettings } from "../../../components/icons";

export default function NewTextBatchPage() {
  const router = useRouter();
  const [suites, setSuites] = useState<Suite[]>([]);
  const [groups, setGroups] = useState<TargetGroup[]>([]);
  const [suiteId, setSuiteId] = useState("");
  const [tier, setTier] = useState("full");
  const [selected, setSelected] = useState<number[]>([]);
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [modelFilter, setModelFilter] = useState("");
  const [providerFilter, setProviderFilter] = useState("");
  const [probes, setProbes] = useState<ProbeInfo[]>([]);
  const [picked, setPicked] = useState<string[]>([]);

  useEffect(() => {
    Promise.all([api<Suite[]>("/api/text/suites"), api<TargetGroup[]>("/api/text/targets")])
      .then(([s, g]) => {
        // 只列出榜的题库（suite.yaml 写了 leaderboard: false 的试跑、校准题库不列）；全都不出榜时退回列出全部
        const listed = s.filter((x) => x.leaderboard !== false);
        const shown = listed.some((x) => !x.error) ? listed : s;
        setSuites(shown);
        setGroups(g);
        // 默认选第一个能用的私有题库；内置题库只是示例，分数和正式题库不能比
        const ok = shown.filter((x) => !x.error);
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
  // 校准档只给命令行筛题用，页面上不列；完整档放最前面
  const tiers = useMemo(() => {
    const list = (suite?.tiers || []).filter((t) => t.key !== CALIBRATE_TIER);
    return [...list.filter((t) => t.key === "full"), ...list.filter((t) => t.key !== "full")];
  }, [suite]);
  const tierInfo = tiers.find((t) => t.key === tier);
  const picking = tier === PICK_TIER;
  const pickedCalls = probes.filter((p) => picked.includes(p.probe_id)).reduce((n, p) => n + p.samples, 0);

  // 换题库后题目不一样，选过的作废
  useEffect(() => {
    setPicked([]);
    setProbes([]);
  }, [suiteId]);
  useEffect(() => {
    if (!picking || !suiteId) return;
    let live = true;
    api<ProbeInfo[]>(`/api/text/suites/${encodeURIComponent(suiteId)}/probes`)
      .then((list) => live && setProbes(list))
      .catch((err) => live && setError(err instanceof ApiError ? err.message : "题目加载失败"));
    return () => {
      live = false;
    };
  }, [picking, suiteId]);

  // 换了题库、当前档位在新题库里没有时，回到完整档（没有就第一个）
  useEffect(() => {
    if (tier !== PICK_TIER && tiers.length && !tiers.some((t) => t.key === tier)) setTier(tiers[0].key);
  }, [tiers, tier]);

  const calibrating = tier === CALIBRATE_TIER;

  const providers = useMemo(() => {
    const seen = new Map<number, string>();
    for (const g of groups) for (const m of g.models) seen.set(m.provider_id, m.provider_name);
    return [...seen.entries()].sort((a, b) => a[1].localeCompare(b[1]));
  }, [groups]);

  // 按模型、按中转筛选后看得到的通道，按中转分组：同一个中转的模型放在一起，组内按标准模型、再按别名排
  const visible = useMemo(() => {
    const byProvider = new Map<number, { id: number; name: string; models: (TargetModel & { group: TargetGroup })[] }>();
    for (const g of groups) {
      if (modelFilter && g.canonical_model !== modelFilter) continue;
      for (const m of g.models) {
        if (providerFilter && String(m.provider_id) !== providerFilter) continue;
        const entry = byProvider.get(m.provider_id) ?? { id: m.provider_id, name: m.provider_name, models: [] };
        entry.models.push({ ...m, group: g });
        byProvider.set(m.provider_id, entry);
      }
    }
    const list = [...byProvider.values()].sort((a, b) => a.name.localeCompare(b.name));
    for (const p of list)
      p.models.sort(
        (a, b) => a.group.canonical_model.localeCompare(b.group.canonical_model) || a.alias.localeCompare(b.alias),
      );
    return list;
  }, [groups, modelFilter, providerFilter]);
  const visibleIds = visible.flatMap((p) => p.models.filter((m) => m.enabled).map((m) => m.id));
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
          probe_ids: picking ? picked : [],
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
                    {tiers.map((t) => (
                      <span
                        key={t.key}
                        className={"chip" + (tier === t.key ? " active" : "")}
                        onClick={() => setTier(t.key)}
                      >
                        {t.label}
                      </span>
                    ))}
                    <span className={"chip" + (picking ? " active" : "")} onClick={() => setTier(PICK_TIER)}>
                      挑题测
                    </span>
                  </div>
                  <div className="hint">
                    {tierInfo?.contents?.length ? (
                      <div style={{ marginBottom: 4 }}>
                        包含：
                        {tierInfo.contents
                          .map(
                            (p) =>
                              `${CATEGORY_LABELS[p.category] || p.category} ${p.items} 道` +
                              (p.samples.length === 1 ? `（每题 ${p.samples[0]} 次）` : `（共 ${p.calls} 次）`),
                          )
                          .join("、")}
                        ；每个通道共 {tierInfo.calls_per_model} 次调用
                      </div>
                    ) : null}
                    {picking
                      ? "挑题测：只跑下面勾选的题，在报告里看结果，不进榜单"
                      : calibrating
                      ? "校准：只跑代码题，每题 1 次，不分参照。选 3 到 5 个强弱不同的通道，用来按区分度筛题"
                      : tier === DRAW_TIER
                        ? "绘图：只画 SVG，几分钟出图；不算能力分，画的图进榜单的画廊"
                        : tier === "full"
                          ? "完整档：成绩进榜单"
                          : tier === "contest"
                            ? "竞赛档：只跑竞赛题，单独看竞赛题得分，不进综合榜单"
                            : "快速档：题少，用于日常巡检，不进榜单"}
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

            {picking ? <ProbePicker probes={probes} picked={picked} onChange={setPicked} /> : null}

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
                    {visible.flatMap((provider) => [
                      <div className="option-group-label" key={"p" + provider.id}>
                        {provider.name} · {provider.models.length} 个模型
                        {provider.models[0]?.protocol_label ? ` · ${provider.models[0].protocol_label}` : ""}
                      </div>,
                      ...provider.models.map((model) => {
                        const group = model.group;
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
                              <div
                                className="option-sub"
                                title={
                                  group.reference
                                    ? `参照：${group.reference.label}（${group.reference.tier} 级）`
                                    : "这个模型没有参照通道，和同模型其他通道交叉对比"
                                }
                              >
                                标准模型 {group.canonical_model}
                                {model.enabled ? "" : " · 已停用"}
                                {recent !== null ? ` · ${recent === 0 ? "今天" : `${recent} 天前`}测过` : ""}
                              </div>
                            </div>
                            {isRef ? (
                              <span className="option-side" title="勾选它就是跑原厂基准">
                                参照{group.reference?.tier ? ` ${group.reference.tier} 级` : ""}
                              </span>
                            ) : null}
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
              {!calibrating && !picking && tier !== DRAW_TIER && selectedRefs ? (
                <div className="muted" style={{ marginTop: 4 }}>
                  其中 {selectedRefs} 个参照通道，跑完成为原厂基准
                </div>
              ) : null}
              <div className="muted" style={{ marginTop: 12 }}>
                {picking ? `已选 ${picked.length} 道题，` : ""}每个通道约{" "}
                {picking ? pickedCalls : (tierInfo?.calls_per_model ?? "-")} 次调用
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
                disabled={selected.length === 0 || !suite || submitting || (picking && picked.length === 0)}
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
