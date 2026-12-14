export type User = {
  id: number;
  username: string;
  display_name: string | null;
  role: string;
  must_change_password: boolean;
};

export type Provider = {
  id: number;
  name: string;
  protocol: string;
  protocol_label: string;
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
  price_unit: "run" | "second";
  ratios: string[];
  durations: number[];
  resolutions: string[];
  param_style: string;
  enabled: boolean;
};

export type ProtocolInfo = {
  key: string;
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
  cost: number | null;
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