// 代码生成模型测评（界面叫法；代码里仍用 text）：接口类型与展示用的文案

export type SuiteTier = { key: string; label: string; calls_per_model: number };

export type Suite = {
  id: string;
  name: string;
  description?: string;
  version?: string;
  builtin: boolean;
  items?: Record<string, number>;
  tiers?: SuiteTier[];
  error?: string;
};

export type TargetModel = {
  id: number;
  alias: string;
  upstream_model: string;
  provider_id: number;
  provider_name: string;
  protocol_label: string;
  enabled: boolean;
  is_reference: boolean;
  reference_tier: string | null;
  price_input: number;
  price_output: number;
};

export type TargetGroup = {
  canonical_model: string;
  reference: { provider_model_id: number; label: string; tier: string } | null;
  models: TargetModel[];
};

export type TextBatchItem = {
  id: string;
  name: string;
  status: string;
  suite_id: string | null;
  tier: string | null;
  total_jobs: number;
  created_by: string | null;
  created_at: string | null;
};

export type Part = { status: string; note: string; [key: string]: unknown };

export type TokenizerRow = { probe_id: string; target: number; reference?: number; diff?: number };

export type Fingerprint = {
  level: "ok" | "info" | "warn" | "bad";
  tokenizer: Part & { offset?: number; items: TokenizerRow[] };
  reasoning: Part;
  cache: Part;
  model_name: Part & { returned?: string[] };
};

export type Perf = {
  calls: number;
  succeeded: number;
  failed: number;
  error_rate: number | null;
  errors: Record<string, number>;
  ttft_p50_ms: number | null;
  ttft_p90_ms: number | null;
  speed_p50_tps: number | null;
  tokens_per_char: number | null;
  prompt_tokens: number;
  completion_tokens: number;
  cost: number;
};

export type Channel = {
  provider_model_id: number;
  provider_name: string;
  alias: string;
  upstream_model: string;
  canonical_model: string;
  protocol_label: string;
  is_reference: boolean;
  reference_tier: string | null;
  progress: { total: number; [status: string]: number };
  perf: Perf;
  fingerprint?: Fingerprint;
  compared_with: { label: string; tier: string | null } | null;
  usage_check: Part & { ratio: number | null } | null;
};

export type TextReport = {
  id: string;
  name: string;
  status: string;
  suite_id: string | null;
  suite_version: string | null;
  tier: string | null;
  created_at: string | null;
  total_jobs: number;
  finished_jobs: number;
  estimated_cost: number | null;
  channels: Channel[];
};

export const CATEGORY_LABELS: Record<string, string> = {
  fingerprint: "指纹",
  code: "代码",
  tools: "工具调用",
  long_context: "长上下文",
  svg: "SVG",
};

export const TOKENIZER_LABELS: Record<string, string> = {
  match: "一致",
  offset: "固定差值",
  mismatch: "不一致",
  unknown: "无数据",
  no_reference: "无参照",
};

export const LEVEL_LABELS: Record<string, string> = {
  ok: "正常",
  info: "提示",
  warn: "可疑",
  bad: "异常",
};

export function levelBadge(level: string): string {
  if (level === "ok") return "badge badge-ok";
  if (level === "bad") return "badge badge-bad";
  if (level === "warn") return "badge badge-warn";
  return "badge badge-pending";
}

export function partBadge(status: string): string {
  if (["match", "ok"].includes(status)) return "badge badge-ok";
  if (["mismatch", "stripped"].includes(status)) return "badge badge-bad";
  if (["offset", "suspect", "warn"].includes(status)) return "badge badge-warn";
  return "badge badge-pending";
}

export function batchStatusLabel(status: string): string {
  const map: Record<string, string> = {
    running: "进行中",
    done: "已完成",
    partial: "部分失败",
    cancelled: "已取消",
  };
  return map[status] || status;
}

export function batchStatusBadge(status: string): string {
  if (status === "done") return "badge badge-ok";
  if (status === "partial") return "badge badge-warn";
  if (status === "cancelled") return "badge badge-pending";
  return "badge badge-running";
}

export function fmt(value: number | null | undefined, digits = 0, unit = ""): string {
  if (value === null || value === undefined) return "-";
  return value.toFixed(digits) + unit;
}
