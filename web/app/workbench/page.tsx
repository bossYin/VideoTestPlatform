"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import PromptLibrary, { specText } from "../../components/prompt-library";
import {
  api,
  ApiError,
  formatMs,
  INPUT_MODE_LABELS,
  ModelInfo,
  modeIssue,
  PromptItem,
  Provider,
  REF_ROLE_LABELS,
  RefFile,
  refPayload,
  BILLING_LABELS,
  upload,
} from "../../lib/api";
import { IconBook, IconSave, IconSpark, IconUpload, IconX } from "../../components/icons";

type RefItem = {
  key: string;
  kind: "image" | "video";
  role: string;
  name: string;
  ref_id?: string;
  url?: string;
  preview: string;
  needsPublic?: boolean;
};

const IMAGE_ROLES = ["reference_image", "first_frame", "last_frame"];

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
  const [providers, setProviders] = useState<Provider[]>([]);
  const [models, setModels] = useState<Record<number, ModelInfo[]>>({});
  const [selectedProviders, setSelectedProviders] = useState<number[]>([]);
  const [selectedModels, setSelectedModels] = useState<number[]>([]);
  const [prompt, setPrompt] = useState("");
  const [library, setLibrary] = useState<{ open: boolean; saveText: string | null }>({
    open: false,
    saveText: null,
  });
  // 从提示词库勾选的几条；有内容时不用上面手写的提示词，素材跟着各条走
  const [batch, setBatch] = useState<PromptItem[]>([]);
  const [ratio, setRatio] = useState("16:9");
  const [duration, setDuration] = useState(5);
  const [resolution, setResolution] = useState("720p");
  const [count, setCount] = useState(1);
  const [refs, setRefs] = useState<RefItem[]>([]);
  const [uploading, setUploading] = useState(false);
  const [linkUrl, setLinkUrl] = useState("");
  const [linkKind, setLinkKind] = useState<"image" | "video">("image");
  const [sameSeed, setSameSeed] = useState(true);
  const fileInput = useRef<HTMLInputElement>(null);
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    async function load() {
      try {
        await api("/api/auth/me");
        const list = await api<Provider[]>("/api/providers?modality=video");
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

  const usedRefs = batch.length ? batch.flatMap((item) => item.refs) : refs;
  const needImage = usedRefs.some((item) => item.kind === "image");
  const needVideo = usedRefs.some((item) => item.kind === "video");

  function applyPrompt(item: PromptItem) {
    const same = prompt === item.body && refs.length === 0;
    if ((prompt.trim() || refs.length) && !same && !window.confirm("用这条提示词替换当前的提示词和素材？")) return;
    setBatch([]);
    setPrompt(item.body);
    setRefs(
      item.refs.map((ref) => ({
        key: ref.key + ref.role,
        kind: ref.kind === "video" ? "video" : "image",
        role: ref.role,
        name: ref.name || "素材",
        ref_id: ref.ref_id || undefined,
        url: ref.ref_id ? undefined : ref.url || undefined,
        preview: ref.url || "",
      }))
    );
    // 选中的模型不支持时，下面会自动换成支持的
    if (item.ratio) setRatio(item.ratio);
    if (item.duration) setDuration(item.duration);
    if (item.resolution) setResolution(item.resolution);
  }

  function unsupportedReason(provider: Provider): string {
    if (needImage && !provider.supports_image_ref) return "不支持参考图";
    if (needVideo && !provider.supports_video_ref) return "不支持参考视频";
    return "";
  }

  // 加了参考素材后，自动取消不支持的平台
  useEffect(() => {
    const blocked = providers.filter((p) => unsupportedReason(p)).map((p) => p.id);
    if (blocked.length === 0) return;
    setSelectedProviders((prev) => prev.filter((id) => !blocked.includes(id)));
    setSelectedModels((prev) =>
      prev.filter((id) => {
        const model = allModels.find((m) => m.id === id);
        return model ? !blocked.includes(model.provider_id) : false;
      })
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [needImage, needVideo, providers, allModels]);

  async function onFiles(files: FileList | null) {
    if (!files || files.length === 0) return;
    setUploading(true);
    setError("");
    try {
      for (const file of Array.from(files)) {
        const ref = await upload<RefFile>("/api/references", file);
        setRefs((prev) => [
          ...prev,
          {
            key: ref.id,
            kind: ref.kind,
            role: ref.kind === "image" ? "reference_image" : "reference_video",
            name: ref.filename,
            ref_id: ref.id,
            preview: ref.url,
            needsPublic: ref.kind === "video" && !ref.public,
          },
        ]);
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "上传失败");
    } finally {
      setUploading(false);
      if (fileInput.current) fileInput.current.value = "";
    }
  }

  function addLink() {
    const url = linkUrl.trim();
    if (!/^https?:\/\//.test(url)) {
      setError("链接要以 http:// 或 https:// 开头");
      return;
    }
    setError("");
    setRefs((prev) => [
      ...prev,
      {
        key: "u" + Date.now(),
        kind: linkKind,
        role: linkKind === "image" ? "reference_image" : "reference_video",
        name: url.split("/").pop() || url,
        url,
        preview: url,
      },
    ]);
    setLinkUrl("");
  }

  function setRole(key: string, role: string) {
    setRefs((prev) => prev.map((item) => (item.key === key ? { ...item, role } : item)));
  }

  function removeRef(key: string) {
    setRefs((prev) => prev.filter((item) => item.key !== key));
  }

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
    if (chosen.length === 0) return [4, 5, 6, 8, 10, 12];
    const values = intersectNumbers(chosen.map((m) => m.durations));
    return values.length ? values : [4, 5, 6, 8, 10, 12];
  }, [chosen]);

  const resolutionOptions = useMemo(() => {
    if (chosen.length === 0) return ["480p", "720p", "1080p"];
    const values = intersectStrings(chosen.map((m) => m.resolutions));
    return values.length ? values : ["480p", "720p", "1080p"];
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

  const jobCount = chosen.length * count * Math.max(batch.length, 1);
  // 预估耗时：每个视频按 3 分钟累加
  const SECONDS_PER_VIDEO = 180;
  const estimate = useMemo(() => ({ seconds: jobCount * SECONDS_PER_VIDEO }), [jobCount]);

  function toggleProvider(id: number) {
    const provider = providers.find((item) => item.id === id);
    if (provider && unsupportedReason(provider)) return;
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


  // 每条提示词各自检查素材合不合模型的输入方式
  const roleSets = batch.length
    ? batch.map((item) => ({ title: "「" + item.title + "」", roles: item.refs.map((r) => r.role) }))
    : [{ title: "", roles: refs.map((item) => item.role) }];
  function issueOf(model: ModelInfo): string {
    for (const { title, roles } of roleSets) {
      const issue = modeIssue(model.input_mode || "any", roles);
      if (issue) return title + issue;
    }
    return "";
  }

  async function submit() {
    const issues = chosen.map((model) => (issueOf(model) ? model.alias + "：" + issueOf(model) : "")).filter(Boolean);
    if (issues.length) {
      setError(issues.join("；"));
      return;
    }
    if (!batch.length && !prompt.trim()) {
      setError("请填写提示词");
      return;
    }
    if (chosen.length === 0) {
      setError("请至少选择一个模型");
      return;
    }
    if (jobCount > 12 && !window.confirm(`这次会生成 ${jobCount} 条视频，提交后就开始计费。确定提交？`)) return;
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
          prompt: batch.length ? "" : prompt,
          prompt_ids: batch.map((item) => item.id),
          ratio,
          duration,
          resolution,
          count,
          seed: sameSeed ? Math.floor(Math.random() * 2_000_000_000) : null,
          references: batch.length ? [] : refs.map(refPayload),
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
        <div className="loading">
          <span className="spinner" />
          加载中…
        </div>
      </div>
    );
  }

  const activeProviders = providers.filter((item) => selectedProviders.includes(item.id));

  return (
    <div className="shell">
      <div className="topbar">
        <div>
          <div className="eyebrow">工作区 / 新建测试</div>
          <h1 className="title">新建测试</h1>
          <div className="subtitle">选平台和模型，写好提示词，提交后自动进入任务墙</div>
        </div>
      </div>

      {error ? <div className="alert alert-error">{error}</div> : null}

      <div className="two-col">
        <div>
          <div className="card">
            <div className="card-head">
              <h2 className="section-title">
                <span className="step-num">1</span>选择平台
                <span className="count">
                  {selectedProviders.length}/{providers.length}
                </span>
              </h2>
            </div>
            <div className="grid grid-3">
              {providers.map((item) => {
                const reason = unsupportedReason(item);
                return (
                  <div
                    key={item.id}
                    className={
                      "option" +
                      (selectedProviders.includes(item.id) ? " active" : "") +
                      (reason ? " disabled" : "")
                    }
                    onClick={() => toggleProvider(item.id)}
                    title={item.notice || undefined}
                  >
                    <div className="option-main">
                      <div className="option-title">{item.name}</div>
                      {reason ? (
                        <span className="chip-note">{reason}，已自动取消</span>
                      ) : item.notice ? (
                        <span className="chip-note">{item.notice}</span>
                      ) : null}
                    </div>
                    <span className="option-side">{item.model_count} 个模型</span>
                  </div>
                );
              })}
            </div>
            {providers.length === 0 ? (
              <div className="empty" style={{ padding: "28px 12px" }}>
                <div className="empty-title">还没有可用平台</div>
                <div>请先在「设置 · 中转平台」中添加</div>
              </div>
            ) : null}
          </div>

          <div className="card">
            <div className="card-head">
              <h2 className="section-title">
                <span className="step-num">2</span>选择模型
                <span className="count">已选 {chosen.length}</span>
              </h2>
            </div>
            <div className="grid grid-2">
              {activeProviders.map((provider) => {
                const list = models[provider.id] || [];
                if (list.length === 0) return null;
                return [
                  <div className="option-group-label" key={"g" + provider.id}>
                    {provider.name}
                  </div>,
                  ...list.map((model) => (
                    <div
                      key={model.id}
                      className={"option" + (selectedModels.includes(model.id) ? " active" : "")}
                      onClick={() => toggleModel(model.id)}
                    >
                      <div className="option-main">
                        <div className="option-title">{model.alias}</div>
                        <div className="option-sub">
                          {provider.name}
                          {model.input_mode && model.input_mode !== "any"
                            ? " · " + INPUT_MODE_LABELS[model.input_mode]
                            : ""}
                        </div>
                        {selectedModels.includes(model.id) && issueOf(model) ? (
                          <span className="chip-note">{issueOf(model)}</span>
                        ) : null}
                      </div>
                      <span className="option-side">{BILLING_LABELS[model.price_unit] || model.price_unit}</span>
                    </div>
                  )),
                ];
              })}
            </div>
            {activeProviders.length === 0 ? <p className="muted" style={{ margin: 0 }}>先在上方选择至少一个平台</p> : null}
          </div>

          <div className="card">
            <div className="card-head">
              <h2 className="section-title">
                <span className="step-num">3</span>提示词与参考素材
              </h2>
            </div>
            <PromptLibrary
              open={library.open}
              saveText={library.saveText}
              onClose={() => setLibrary({ open: false, saveText: null })}
              onPick={applyPrompt}
              onPickMany={setBatch}
              current={{
                refs: refs.map((r) => ({ key: r.key, kind: r.kind, role: r.role, name: r.name, ref_id: r.ref_id, url: r.url || null })),
                ratio,
                duration,
                resolution,
              }}
            />
            {batch.length ? (
              <div>
                <div className="muted" style={{ marginBottom: 10 }}>
                  已从提示词库选 {batch.length} 条，每条各用自己的素材，下面的生成参数统一使用。
                </div>
                {batch.map((item) => (
                  <div className="prompt-item" key={item.id}>
                    <div className="prompt-item-head">
                      <strong>{item.title}</strong>
                      <button
                        className="btn btn-sm btn-ghost"
                        onClick={() => setBatch((prev) => prev.filter((x) => x.id !== item.id))}
                      >
                        移除
                      </button>
                    </div>
                    <div className="prompt-body">{item.body}</div>
                    <div className="muted" style={{ fontSize: 12 }}>
                      {item.refs.length ? `${item.refs.length} 份素材` : "没有素材"}
                      {specText(item) ? ` · 存的规格 ${specText(item)}` : ""}
                    </div>
                  </div>
                ))}
                <div className="row-actions">
                  <button className="btn btn-sm" onClick={() => setLibrary({ open: true, saveText: null })}>
                    重新选
                  </button>
                  <button className="btn btn-sm" onClick={() => setBatch([])}>
                    改为手写一条
                  </button>
                </div>
              </div>
            ) : (
              <>
            <div className="prompt-editor">
              <textarea
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                placeholder="描述画面内容、风格、镜头运动…"
                maxLength={2000}
              />
              <div className="prompt-editor-foot">
                <span className="muted num">{prompt.length} / 2000</span>
                <div className="row-actions">
                  <button className="btn btn-sm btn-ghost" onClick={() => setLibrary({ open: true, saveText: null })}>
                    <IconBook size={14} />
                    从提示词库选
                  </button>
                  <button
                    className="btn btn-sm btn-ghost"
                    disabled={!prompt.trim()}
                    onClick={() => setLibrary({ open: true, saveText: prompt })}
                  >
                    <IconSave size={14} />
                    存入提示词库
                  </button>
                </div>
              </div>
            </div>

            <div className="field" style={{ marginTop: 20, marginBottom: 0 }}>
              <label>
                参考素材 <span className="muted" style={{ fontWeight: 500 }}>· 可选</span>
              </label>
              <div className="muted" style={{ marginBottom: 10 }}>
                模仿爆款时可以上传参考图 / 首帧图 / 参考视频。不支持的平台会自动取消勾选。
              </div>
              <div className="dropzone">
                <input
                  ref={fileInput}
                  type="file"
                  accept="image/jpeg,image/png,image/webp,video/mp4,video/quicktime"
                  multiple
                  style={{ display: "none" }}
                  onChange={(e) => onFiles(e.target.files)}
                />
                <button className="btn" disabled={uploading} onClick={() => fileInput.current?.click()}>
                  <IconUpload size={15} />
                  {uploading ? "上传中…" : "上传图片 / 视频"}
                </button>
                <span className="dropzone-divider">或</span>
                <div className="link-input">
                  <select value={linkKind} onChange={(e) => setLinkKind(e.target.value as "image" | "video")}>
                    <option value="image">图片</option>
                    <option value="video">视频</option>
                  </select>
                  <input
                    type="url"
                    value={linkUrl}
                    onChange={(e) => setLinkUrl(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") addLink();
                    }}
                    placeholder="粘贴素材链接 https://..."
                  />
                  <button className="btn" onClick={addLink} disabled={!linkUrl.trim()}>
                    添加
                  </button>
                </div>
              </div>
              {refs.length ? (
                <div className="ref-list">
                  {refs.map((item) => (
                    <div className="ref-item" key={item.key}>
                      {item.kind === "image" ? (
                        // eslint-disable-next-line @next/next/no-img-element
                        <img src={item.preview} alt={item.name} />
                      ) : (
                        <video src={item.preview} muted playsInline preload="metadata" />
                      )}
                      <span className="ref-kind">{item.kind === "image" ? "图片" : "视频"}</span>
                      <button className="ref-remove" onClick={() => removeRef(item.key)} title="移除" aria-label="移除">
                        <IconX size={13} />
                      </button>
                      <div className="ref-body">
                        <span className="ref-name" title={item.name}>
                          {item.name}
                        </span>
                        {item.kind === "image" ? (
                          <select value={item.role} onChange={(e) => setRole(item.key, e.target.value)}>
                            {IMAGE_ROLES.map((role) => (
                              <option key={role} value={role}>
                                {REF_ROLE_LABELS[role]}
                              </option>
                            ))}
                          </select>
                        ) : (
                          <span className="muted">{REF_ROLE_LABELS[item.role]}</span>
                        )}
                        {item.needsPublic ? (
                          <span className="chip-note">上传的视频需管理员配置公网地址，建议改用链接</span>
                        ) : null}
                      </div>
                    </div>
                  ))}
                </div>
              ) : null}
              {chosen.some((m) => m.input_mode === "reference") && refs.length ? (
                <div className="notice">
                  参考生模型：在提示词里用 @图片1、@视频1 这样的编号指代素材（图片、视频各自按添加顺序从 1 编号），并写清楚每份素材保留什么、改什么。
                </div>
              ) : null}
              {refs.some((item) => item.role === "first_frame" || item.role === "last_frame") ? (
                <div className="notice">首帧 / 尾帧模式下不能再加参考图或参考视频。</div>
              ) : null}
            </div>
              </>
            )}
          </div>

          <div className="card">
            <div className="card-head">
              <h2 className="section-title">
                <span className="step-num">4</span>生成参数
              </h2>
            </div>
            <div className="param-grid">
              <div className="field">
                <label>比例</label>
                <div className="chip-row">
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
                <label>分辨率</label>
                <div className="chip-row">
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
              <div className="field">
                <label>时长</label>
                <div className="chip-row">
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
                <label>每个组合生成条数</label>
                <div className="chip-row">
                  {[1, 2, 3].map((value) => (
                    <span
                      key={value}
                      className={"chip" + (count === value ? " active" : "")}
                      onClick={() => setCount(value)}
                    >
                      × {value}
                    </span>
                  ))}
                </div>
              </div>
            </div>

            <label className="toggle-row">
              <input type="checkbox" checked={sameSeed} onChange={(e) => setSameSeed(e.target.checked)} />
              <span>
                <strong>各平台使用相同的随机种子（推荐）</strong>
                <span className="hint" style={{ display: "block", marginTop: 3 }}>
                  同样的提示词和种子，走同一个官方模型的渠道出来的画面通常很接近；某家明显不同，就要留意是否换了模型。
                </span>
              </span>
            </label>
          </div>
        </div>

        <div className="estimate">
          <div className="summary-card">
            <h2 className="section-title">本次预估</h2>
            <div className="summary-hero">
              <div>
                <span>任务数</span>
                <strong>
                  {jobCount}
                  <small>条</small>
                </strong>
              </div>
              <div>
                <span>预估耗时</span>
                <strong style={{ fontSize: estimate.seconds ? 22 : 26 }}>
                  {estimate.seconds ? formatMs(estimate.seconds * 1000) : "-"}
                </strong>
              </div>
            </div>
            {chosen.length ? (
              <ul className="summary-list">
                {chosen.map((m) => (
                  <li key={m.id}>
                    <span>{m.alias}</span>
                    <span>× {count * Math.max(batch.length, 1)}</span>
                  </li>
                ))}
              </ul>
            ) : null}
            <div className="estimate-row">
              <span>参数</span>
              <strong className="num">
                {ratio} · {duration}s · {resolution}
              </strong>
            </div>
            <div className="estimate-row">
              <span>计费方式</span>
              <strong>
                {chosen.length
                  ? Array.from(new Set(chosen.map((m) => BILLING_LABELS[m.price_unit] || m.price_unit))).join(" / ")
                  : "-"}
              </strong>
            </div>
            <div className="estimate-row">
              <span>参考素材</span>
              <strong>{usedRefs.length ? usedRefs.length + " 份" : "无"}</strong>
            </div>
            <button
              className="btn btn-primary btn-lg btn-block"
              style={{ marginTop: 14 }}
              disabled={submitting || jobCount === 0}
              onClick={submit}
            >
              <IconSpark size={17} />
              {submitting ? "提交中…" : "开始生成"}
            </button>
            <p className="summary-note" style={{ marginTop: 12 }}>
              {jobCount === 0
                ? "先选择至少一个模型。"
                : "耗时按每个视频 3 分钟估算。"}
              提交后自动跳转任务墙，进度实时更新。
            </p>
          </div>
        </div>
      </div>
    </div>
  );
}
