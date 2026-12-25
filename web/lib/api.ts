export type User = {
  id: number;
  username: string;
  display_name: string | null;
  role: string;
  must_change_password: boolean;
};

export type Modality = "video" | "text";

export const MODALITY_LABELS: Record<Modality, string> = {
  video: "视频生成",
  text: "代码生成",
};

export type Provider = {
  id: number;
  name: string;
  protocol: string;
  protocol_label: string;
  modality: Modality;
  stream: boolean;
  reasoning_on: Record<string, unknown> | null;
  reasoning_off: Record<string, unknown> | null;
  base_url: string;
  task_path: string;
  auth_header: string;
  auth_prefix: string;
  supports_image_ref: boolean;
  supports_video_ref: boolean;
  notice: string;
  api_key_tail: string;
  has_key: boolean;
  concurrency: number;
  timeout_s: number;
  enabled: boolean;
  model_count: number;
  p50_ms: number | null;
  sample_count: number;
};

export type ModelInfo = {
  id: number;
  provider_id: number;
  alias: string;
  upstream_model: string;
  canonical_model: string;
  price_per_run: number;
  price_unit: PriceUnit;
  ratios: string[];
  durations: number[];
  resolutions: string[];
  param_style: string;
  input_mode: InputMode;
  enabled: boolean;
  modality: Modality;
  is_reference: boolean;
  reference_tier: ReferenceTier | null;
  context_window: number | null;
  supports_tools: boolean;
  supports_reasoning: boolean;
  // 空为沿用上游默认
  reasoning_effort: string | null;
  reasoning_budget: number | null;
  price_input: number;
  price_output: number;
};

export type ReferenceTier = "A" | "B";

export const REFERENCE_TIER_LABELS: Record<ReferenceTier, string> = {
  A: "A 官方直连",
  B: "B 可信云厂商",
};

export type InputMode = "any" | "text" | "image" | "reference";

export const INPUT_MODE_LABELS: Record<InputMode, string> = {
  any: "不限",
  text: "文生视频",
  image: "图生视频",
  reference: "参考生视频",
};

/** 按模型输入方式检查当前参考素材，返回问题说明；没问题返回空串。 */
export function modeIssue(mode: InputMode, roles: string[]): string {
  if (mode === "text" && roles.length) return "文生模型，不能带参考素材";
  if (mode === "image") {
    const frames = roles.filter((r) => r === "first_frame" || r === "last_frame");
    if (!frames.length || frames.length !== roles.length) return "图生模型，需要首帧图";
  }
  if (mode === "reference") {
    if (!roles.length) return "参考生模型，需要上传参考图或视频";
    if (roles.some((r) => r === "first_frame" || r === "last_frame")) return "参考生模型，素材用途请选「参考图」";
  }
  return "";
}

export type ProtocolInfo = {
  key: string;
  modality: Modality;
  default_auth_header: string;
  default_auth_prefix: string;
  label: string;
  description: string;
  default_base_url: string;
  default_task_path: string;
  task_path_editable: boolean;
  supports_image_ref: boolean;
  supports_video_ref: boolean;
  notice: string;
};

export type RefFile = {
  id: string;
  kind: "image" | "video";
  filename: string;
  mime: string;
  bytes: number;
  url: string;
  public: boolean;
};

export type UserRow = User & { is_active: boolean };

export type JobRow = {
  id: string;
  status: string;
  provider: string;
  model: string;
  ratio: string;
  duration: number;
  resolution: string;
  seed: number | null;
  has_refs?: boolean;
  // 从提示词库挑几条测时，这条用的是哪个提示词
  question?: string | null;
  cost: number | null;
  billing?: PriceUnit;
  latency_ms: number | null;
  error_code: string | null;
  error_msg: string | null;
  submitted_at: string | null;
  finished_at: string | null;
  created_at: string | null;
  video_url: string | null;
  thumb_url: string | null;
  verdict: string | null;
  score: number | null;
  refs?: BatchRef[];
  checks?: CheckBrief[];
};

export type BatchRef = {
  key: string;
  kind: "image" | "video" | string;
  role: string;
  name: string | null;
  // 上传的素材有编号，再次提交时用它；链接素材用 url
  ref_id?: string | null;
  url: string | null;
};

/** 素材再次提交给接口时的写法。 */
export function refPayload(ref: { ref_id?: string | null; url?: string | null; kind: string; role: string }) {
  return ref.ref_id ? { ref_id: ref.ref_id, role: ref.role } : { url: ref.url, kind: ref.kind, role: ref.role };
}

export type CheckBrief = {
  key: string;
  level: "pass" | "warn" | "fail";
  title: string;
  detail: string;
};

/** 检测项里「通过」但实际是跳过/样本不足的，单独算作“未检测”，避免误读为已验证。 */
export function isSkipped(check: CheckBrief): boolean {
  return check.level === "pass" && /跳过|仅记录|不足|未配置/.test(check.detail || "");
}

export type CheckSummary = {
  fail: CheckBrief[];
  warn: CheckBrief[];
  passed: CheckBrief[];
  skipped: CheckBrief[];
  text: string;
};

export function summarizeChecks(checks: CheckBrief[] | undefined): CheckSummary {
  const list = checks || [];
  const fail = list.filter((c) => c.level === "fail");
  const warn = list.filter((c) => c.level === "warn");
  const skipped = list.filter(isSkipped);
  const passed = list.filter((c) => c.level === "pass" && !isSkipped(c));
  let text: string;
  if (list.length === 0) text = "还没有检测结果";
  else if (fail.length) text = "发现 " + fail.length + " 项异常：" + fail.map((c) => c.title).join("、");
  else if (warn.length) text = "无明显异常，" + warn.length + " 项需留意：" + warn.map((c) => c.title).join("、");
  else text = "已验证 " + passed.length + " 项均正常";
  if (list.length && skipped.length) text += "；" + skipped.length + " 项因样本不足或未配置未检测";
  return { fail, warn, passed, skipped, text };
}

export type PromptItem = {
  id: number;
  title: string;
  body: string;
  category: string;
  refs: BatchRef[];
  // 默认规格，空为没存
  ratio: string | null;
  duration: number | null;
  resolution: string | null;
  created_by: string | null;
  created_at: string | null;
  editable: boolean;
};

export type InspectionCheck = {
  key: string;
  level: "pass" | "warn" | "fail";
  title: string;
  detail: string;
  evidence: Record<string, unknown>;
};

export type Inspection = {
  verdict: string;
  score: number;
  checks: InspectionCheck[];
  engine_version: string;
};

export type Review = {
  dims: Record<string, number>;
  comment: string | null;
};

export type JobDetail = {
  id: string;
  status: string;
  provider: string | null;
  model: string | null;
  prompt: string;
  ratio: string;
  duration: number;
  resolution: string;
  seed: number | null;
  cost: number | null;
  latency_ms: number | null;
  error_code: string | null;
  error_msg: string | null;
  references?: Array<{ kind: string; role: string; name: string; url: string }>;
  assets: Array<{
    id: string;
    kind: string;
    url: string;
    thumb_url: string | null;
    width: number | null;
    height: number | null;
    duration_ms: number | null;
    bit_rate: number | null;
    bytes: number | null;
    sha256: string | null;
  }>;
  inspection: Inspection | null;
  review: Review | null;
};

export type BatchDetail = {
  prompt: string;
  // 从提示词库挑的几条；手写提示词的批次为空
  questions?: { title: string; prompt: string; refs: BatchRef[] }[];
  batch: {
    id: string;
    name: string;
    status: string;
    total_jobs: number;
    created_by: string | null;
    created_at: string;
    updated_at: string;
  };
  summary: Record<string, number>;
  jobs: JobRow[];
  refs?: BatchRef[];
};

export class ApiError extends Error {
  status: number;
  code: string;
  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const extraHeaders = (init && init.headers) || {};
  const res = await fetch(path, {
    credentials: "include",
    cache: "no-store",
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(extraHeaders as Record<string, string>),
    },
  });

  if (!res.ok) {
    let code = "HTTP_" + res.status;
    let message = res.statusText || "请求失败";
    try {
      const body = await res.json();
      if (body && body.error) {
        code = body.error.code || code;
        message = body.error.message || message;
      }
    } catch {
      // ignore non-json error body
    }
    throw new ApiError(res.status, code, message);
  }

  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}

/** 上传文件（multipart），不设置 Content-Type，交给浏览器带 boundary。 */
export async function upload<T>(path: string, file: File): Promise<T> {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch(path, { method: "POST", body: form, credentials: "include" });
  if (!res.ok) {
    let code = "HTTP_" + res.status;
    let message = res.statusText || "上传失败";
    try {
      const body = await res.json();
      if (body && body.error) {
        code = body.error.code || code;
        message = body.error.message || message;
      }
    } catch {
      // ignore
    }
    throw new ApiError(res.status, code, message);
  }
  return (await res.json()) as T;
}

export const REF_ROLE_LABELS: Record<string, string> = {
  first_frame: "首帧",
  last_frame: "尾帧",
  reference_image: "参考图",
  reference_video: "参考视频",
};

export type PriceUnit = "run" | "second" | "token";

export const BILLING_LABELS: Record<PriceUnit, string> = {
  run: "按条计费",
  second: "按秒计费",
  token: "按 token 计费",
};

export const PRICE_UNIT_LABELS: Record<PriceUnit, string> = {
  run: "条",
  second: "秒",
  token: "百万 token",
};

const SHORT_SIDE: Record<string, number> = { "480p": 480, "720p": 720, "1080p": 1080 };

/** Seedance 计费 token 估算：宽×高×24fps×时长÷1024，各比例像素面积按同档 16:9 计。 */
export function estimateTokens(resolution: string, duration: number): number {
  const short = SHORT_SIDE[resolution] || 720;
  return Math.floor((short * short * 16) / 9 * 24 * duration / 1024);
}

/** 单条视频预估成本，与后端 services/pricing.py 保持一致。 */
export function unitCost(
  price: number,
  unit: PriceUnit,
  duration: number,
  resolution: string
): number {
  if (unit === "second") return price * duration;
  if (unit === "token") return (price * estimateTokens(resolution, duration)) / 1_000_000;
  return price;
}

export function statusLabel(status: string): string {
  const map: Record<string, string> = {
    pending: "排队中",
    queued: "已入队",
    submitted: "已提交",
    running: "生成中",
    downloading: "下载中",
    succeeded: "已完成",
    failed: "失败",
    timeout: "超时",
    cancelled: "已取消",
  };
  return map[status] || status;
}

export function formatMs(ms: number | null): string {
  if (!ms) return "-";
  const seconds = Math.round(ms / 1000);
  if (seconds < 60) return seconds + "s";
  return Math.floor(seconds / 60) + "m" + (seconds % 60) + "s";
}
