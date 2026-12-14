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
  base_url: string;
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
  price_per_run: number;
  price_unit: "run" | "second";
  ratios: string[];
  durations: number[];
  resolutions: string[];
  param_style: string;
  enabled: boolean;
};

export type JobRow = {
  id: string;
  status: string;
  provider: string;
  model: string;
  ratio: string;
  duration: number;
  resolution: string;
  seed: number | null;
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