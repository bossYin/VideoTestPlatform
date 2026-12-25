// 代码生成模型测评（界面叫法；代码里仍用 text）：接口类型与展示用的文案

import { api } from "./api";

// contents：每类题选了几道（items）、每题跑几次（samples，题目各自写了次数时可能有多个）、合计调用（calls）
export type SuiteTierPart = { category: string; items: number; samples: number[]; calls: number };
export type SuiteTier = { key: string; label: string; calls_per_model: number; contents?: SuiteTierPart[] };

export type Suite = {
  id: string;
  name: string;
  description?: string;
  version?: string;
  builtin: boolean;
  // false：不出现在榜单的题库下拉框里（试跑、校准用的题库）
  leaderboard?: boolean;
  items?: Record<string, number>;
  tiers?: SuiteTier[];
  error?: string;
};

/** 挑题测用的题目，不含题面和答案。 */
export type ProbeInfo = {
  probe_id: string;
  category: string;
  title: string;
  type: string | null;
  difficulty: string | null;
  samples: number;
  quick: boolean;
  full: boolean;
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
  // 各题库版本、档位下最新一条成绩的时间
  scores?: { suite_id: string; suite_version: string; tier: string; created_at: string }[];
};

// 成绩超过这么多天视为过时（和后端 leaderboard.STALE_DAYS 一致）
export const STALE_DAYS = 30;

/** 接口给的时间；没写时区的按 UTC。 */
export function parseTime(iso: string): number {
  return Date.parse(iso.endsWith("Z") || /[+-]\d\d:\d\d$/.test(iso) ? iso : iso + "Z");
}

export function daysAgo(iso: string | null | undefined): number | null {
  if (!iso) return null;
  const t = parseTime(iso);
  return Number.isNaN(t) ? null : Math.floor((Date.now() - t) / 86400000);
}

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

export type TokenizerRow = {
  probe_id: string;
  target: number;
  reference?: number;
  diff?: number;
};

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
  solve_p50_ms?: number | null;
  solve_p90_ms?: number | null;
  speed_p50_tps: number | null;
  tokens_per_char: number | null;
  prompt_tokens: number;
  completion_tokens: number;
  // 会话缓存命中率（0 到 1）：多轮题第 2 轮起的输入命中缓存的比例；没有按轮数据时为 null
  session_cache_rate?: number | null;
  session_cache_jobs?: number;
  cost: number;
};

export type CodeItem = {
  probe_id: string;
  type: string | null;
  difficulty: string | null;
  samples: number;
  rate: number | null;
};

export type CodeSummary = {
  score: number | null;
  // 95% 置信区间（按题重抽样），0 到 100
  ci?: [number, number] | null;
  items_graded: number;
  items_total: number;
  samples: number;
  by_type: Record<string, number>;
  by_difficulty: Record<string, number>;
  statuses: Record<string, number>;
  truncated: number;
  items: CodeItem[];
};

/** 调用失败的错误码里需要单独说明的；其余直接显示错误码。 */
export function errorLabel(code: string): string {
  return code === "UPSTREAM_TIMEOUT" ? "上游超时" : code;
}

export type ToolsSummary = {
  score: number | null;
  // 95% 置信区间（按题重抽样），0 到 100
  ci?: [number, number] | null;
  items_graded: number;
  items_total: number;
  samples: number;
  by_type: Record<string, number>;
  failed_checks: Record<string, number>;
  // 跑到中转时长上限才断的次数，按 0 分计入
  upstream_timeouts?: number;
  items: { probe_id: string; type: string | null; samples: number; rate: number | null }[];
};

export type LongContextLength = {
  length: string;
  target_tokens: number | null;
  prompt_tokens: number | null;
  ratio: number | null;
  rate: number | null;
  positions: Record<string, number | null>;
  errors: Record<string, number>;
};

export type LongContextSummary = {
  score: number | null;
  // 95% 置信区间（按题重抽样），0 到 100
  ci?: [number, number] | null;
  lengths: LongContextLength[];
  effective: { length: string; tokens: number | null } | null;
  truncation: {
    length: string;
    target_tokens: number;
    prompt_tokens: number;
    expected_tokens: number;
    base_length: string;
  } | null;
  max_prompt_tokens: number | null;
};

export type Paired = {
  diff: number | null;
  ci: [number, number] | null;
  items: number;
  significant: boolean;
  direction: "higher" | "lower" | "same" | "unknown";
};

export type RankRow = {
  key: string;
  rank: number | null;
  tier: number | null;
  score: number | null;
  ci: [number, number] | null;
  items: number;
  vs_leader: Paired | null;
};

export type CategoryComparison = {
  ranking: RankRow[];
  pairs: (Paired & { a: string; b: string })[];
};

export type SvgEntry = {
  channel: string;
  // 这张图对应的任务 ID，评分用
  job_id?: string;
  sample_idx: number;
  status: string;
  valid: boolean | null;
  // 清洗后的图里有没有动画（SVG 动画元素或 CSS 动画）
  animated?: boolean | null;
  // 清洗过的 SVG；用 <img> 显示，不执行脚本
  svg: string | null;
  error: string | null;
  completion_tokens: number | null;
  latency_ms: number | null;
  // 人工评分（T7b）：所有人的平均分、评分人数、我打的分
  rating?: number | null;
  rating_count?: number;
  my_score?: number | null;
};

export type SvgRating = { job_id: string; rating: number | null; rating_count: number; my_score: number | null };

/** 给一张图打 1 到 5 分；score 为 null 撤销自己的评分。 */
export function rateSvg(jobId: string, score: number | null): Promise<SvgRating> {
  return api<SvgRating>(`/api/text/jobs/${encodeURIComponent(jobId)}/review`, {
    method: "PUT",
    body: JSON.stringify({ score }),
  });
}

/** 一个通道的评分：每题第一张图的平均分再取平均（和后端 reviews.channel_ratings 一致）。 */
export function channelRating(items: SvgGalleryItem[], channel: string): { rating: number | null; reviews: number } {
  const scores: number[] = [];
  let reviews = 0;
  for (const item of items) {
    const entry = item.entries.filter((e) => e.channel === channel).sort((a, b) => a.sample_idx - b.sample_idx)[0];
    if (entry?.rating != null) {
      scores.push(entry.rating);
      reviews += entry.rating_count || 0;
    }
  }
  if (!scores.length) return { rating: null, reviews: 0 };
  return { rating: Math.round((scores.reduce((a, b) => a + b, 0) / scores.length) * 100) / 100, reviews };
}

export type SvgGalleryItem = {
  probe_id: string;
  title: string;
  prompt: string;
  entries: SvgEntry[];
};

export const SVG_ERROR_LABELS: Record<string, string> = {
  truncated: "输出到上限被截断，图没画完",
  reasoning_exhausted: "思考用完了输出上限，没来得及画",
  no_svg: "回答里没有 SVG",
  invalid_xml: "SVG 代码有语法错误，画不出来",
  not_svg: "回答的不是 SVG",
  doctype: "含 DTD 声明，已拒绝",
  too_large: "图太大，已拒绝",
};

/** SVG 自己的宽高比（宽 / 高），按 viewBox，其次 width / height；读不出或太离谱时按正方形。 */
export function svgAspect(svg: string | null | undefined): number {
  if (!svg) return 1;
  const head = svg.slice(0, 2000).match(/<svg\b[^>]*>/i)?.[0] || "";
  const box = head.match(/viewBox\s*=\s*["']\s*[-\d.]+[\s,]+[-\d.]+[\s,]+([\d.]+)[\s,]+([\d.]+)/i);
  let ratio = box ? Number(box[1]) / Number(box[2]) : NaN;
  if (!Number.isFinite(ratio) || ratio <= 0) {
    const w = head.match(/\bwidth\s*=\s*["']\s*([\d.]+)(px)?\s*["']/i);
    const h = head.match(/\bheight\s*=\s*["']\s*([\d.]+)(px)?\s*["']/i);
    ratio = w && h ? Number(w[1]) / Number(h[1]) : NaN;
  }
  if (!Number.isFinite(ratio) || ratio <= 0) return 1;
  return Math.min(2, Math.max(0.5, ratio));
}

export function svgDataUrl(svg: string): string {
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}

export const SCORE_CATEGORIES = ["code", "contest", "tools", "long_context"] as const;

// 和后端 stats.describe 同样的写法
export function describePaired(p: Paired, a: string, b: string): string {
  if (p.direction === "unknown" || p.ci === null || p.diff === null) return `${a} 和 ${b} 共同的题太少，无法比较`;
  const span = `95% 区间 ${p.ci[0]} 到 ${p.ci[1]}`;
  if (!p.significant) return `${a} 和 ${b} 无显著差异（差 ${p.diff} 分，${span}）`;
  return `${a} 比 ${b} ${p.direction === "higher" ? "高" : "低"} ${Math.abs(p.diff)} 分（${span}）`;
}

// 把 A 减 B 的结果翻成 B 减 A
export function flipPaired(p: Paired): Paired {
  const direction = p.direction === "higher" ? "lower" : p.direction === "lower" ? "higher" : p.direction;
  return {
    ...p,
    diff: p.diff === null ? null : -p.diff,
    ci: p.ci ? [-p.ci[1], -p.ci[0]] : null,
    direction,
  };
}

export type CalibrationItem = {
  probe_id: string;
  type: string | null;
  difficulty: string | null;
  rates: Record<string, number | null>;
  mean: number | null;
  spread: number | null;
  stdev: number | null;
  verdict: string;
};

export type Calibration = {
  thresholds: { easy: number; hard: number; min_spread: number };
  channels: { key: string; label: string; mean: number | null }[];
  items: CalibrationItem[];
  counts: Record<string, number>;
};

export type Channel = {
  // 上游返回了思考，但模型没勾「支持思考」，输出上限按普通模型给
  reasoning_unflagged?: boolean;
  // 输出到上限被截断的回答数
  capped_jobs?: number;
  provider_model_id: number;
  provider_name: string;
  alias: string;
  upstream_model: string;
  canonical_model: string;
  protocol_label: string;
  is_reference: boolean;
  reference_tier: string | null;
  // 测的时候用的思考强度，没单独设为空
  reasoning_effort?: string;
  progress: { total: number; [status: string]: number };
  perf: Perf;
  fingerprint?: Fingerprint;
  code?: CodeSummary;
  contest?: CodeSummary;
  tools?: ToolsSummary;
  long_context?: LongContextSummary;
  // 和同一标准模型的参照（原厂）逐类配对比较；批次结束后才有
  vs_reference?: Record<string, Paired> | null;
  // 综合分（权重同榜单）；缺任何一类成绩时 score 为 null
  composite?: { score: number | null; ci: [number, number] | null; items: number; missing: string[] } | null;
  // 综合分和原厂的配对比较；批次结束后才有
  vs_reference_composite?: Paired | null;
  // 真伪结论：批次结束后才有；参照自身、无从比较的为 null
  verdict?: Verdict | null;
  compared_with: {
    label: string;
    tier: string | null;
    // batch：本批次带的参照；stored：库里的原厂基准
    source?: "batch" | "stored";
    batch_id?: string;
    created_at?: string | null;
  } | null;
  usage_check: (Part & { ratio: number | null }) | null;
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
  calibration: Calibration | null;
  // 各类别的排名、梯队和两两比较；批次结束后才有
  comparison: Record<string, CategoryComparison> | null;
  // 综合分权重（只在本批次出现的类别里归一）
  weights?: Record<string, number>;
  // SVG 画廊（鹈鹕测试），按题分组，参照排在最前
  svg_gallery?: SvgGalleryItem[];
};

export const CATEGORY_LABELS: Record<string, string> = {
  fingerprint: "指纹",
  code: "代码",
  contest: "竞赛题",
  tools: "工具调用",
  long_context: "长上下文",
  svg: "SVG",
  overall: "综合",
};

export const CODE_TYPE_LABELS: Record<string, string> = {
  spec: "规格",
  bugfix: "修 bug",
  modify: "改代码",
  algo: "算法",
  stdlib: "标准库",
  project: "大任务",
  reasoning: "推理题",
  contest: "竞赛题",
};

export const TOOL_TYPE_LABELS: Record<string, string> = {
  single: "单个工具",
  choose: "选对工具",
  args: "复杂参数",
  parallel: "并行调用",
  multi_turn: "多轮",
  no_tool: "不该调用",
  scenario: "场景",
};

export const TOOL_CHECK_LABELS: Record<string, string> = {
  format: "没调用或参数不是 JSON",
  tool: "工具选错或多调",
  schema: "不符合参数定义",
  args: "参数值不对",
  no_call: "不该调用却调用",
  answer: "最终回答不对",
};

export const POSITION_LABELS: Record<string, string> = {
  start: "开头",
  middle: "中间",
  end: "结尾",
  updated: "中途改过的",
};

export function lengthLabel(length: string): string {
  return length === "max" ? "上限" : length;
}

// 12345 → 12.3k
export function tokens(n: number | null | undefined): string {
  if (n === null || n === undefined) return "-";
  return n >= 1000 ? `${(n / 1000).toFixed(n >= 100000 ? 0 : 1)}k` : String(n);
}

export const DIFFICULTY_LABELS: Record<string, string> = {
  easy: "简单",
  medium: "中等",
  hard: "困难",
};

export const VERDICT_LABELS: Record<string, { label: string; badge: string; note: string }> = {
  keep: {
    label: "保留",
    badge: "badge badge-ok",
    note: "不同通道差异大，有区分度",
  },
  low_spread: {
    label: "区分度低",
    badge: "badge badge-warn",
    note: "通道之间差异小于 30 个百分点",
  },
  too_easy: {
    label: "太简单",
    badge: "badge badge-pending",
    note: "所有通道都 ≥ 90%，可删或留作链路检查",
  },
  too_hard: {
    label: "太难",
    badge: "badge badge-bad",
    note: "所有通道都 ≤ 10%，先检查题目和测试",
  },
  insufficient: {
    label: "数据不足",
    badge: "badge badge-pending",
    note: "有效数据的通道不足 2 个",
  },
};

export const CALIBRATE_TIER = "calibrate";
// 只画 SVG 的档位：不算能力分，不进榜单排名，画的图进榜单的画廊
export const DRAW_TIER = "draw";
// 手动挑题，和后端 suite.PICK_TIER 一致
export const PICK_TIER = "picked";

export function tierLabel(tier: string | null): string {
  if (tier === "full") return "完整档";
  if (tier === "quick") return "快速档";
  if (tier === CALIBRATE_TIER) return "校准";
  if (tier === DRAW_TIER) return "绘图";
  if (tier === PICK_TIER) return "挑题";
  return tier || "-";
}

export function pct(rate: number | null | undefined): string {
  if (rate === null || rate === undefined) return "-";
  return Math.round(rate * 100) + "%";
}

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

// ---------------- 真伪结论与榜单 ----------------

export type Verdict = {
  verdict: "replaced" | "truncated" | "degraded" | "suspicious" | "unknown" | "consistent";
  label: string;
  level: "A" | "B" | "C" | "D";
  baseline: string;
  categories: Record<string, Paired & { status: "ok" | "lower" | "insufficient" }>;
  evidence: string[];
};

export const VERDICT_STYLE: Record<string, { badge: string; icon: string }> = {
  replaced: { badge: "badge-bad", icon: "🔴" },
  truncated: { badge: "badge-bad", icon: "🔴" },
  degraded: { badge: "badge-bad", icon: "🔴" },
  suspicious: { badge: "badge-warn", icon: "🟡" },
  unknown: { badge: "badge-pending", icon: "⚪" },
  consistent: { badge: "badge-ok", icon: "🟢" },
};

export type BoardCategory = {
  score: number | null;
  ci: [number, number] | null;
  items: number;
  effective?: { length: string; tokens: number } | null;
  truncation?: Record<string, unknown> | null;
} | null;

export type BoardRow = {
  key: string;
  score_id: string;
  batch_id: string;
  provider_model_id: number;
  provider_id: number;
  provider_name: string;
  alias: string;
  canonical_model: string;
  protocol_label: string;
  is_reference: boolean;
  reference_tier: string | null;
  categories: Record<string, BoardCategory>;
  // 综合分：代码 60%、工具调用 20%、竞赛题 20%（长上下文不计入）；缺任何一类时 score 为 null，missing 列出缺的类别
  composite: { score: number | null; ci: [number, number] | null; items: number; missing: string[] };
  perf: {
    ttft_p50_ms?: number | null;
    // 每题耗时（中位）：代码题和竞赛题每次回答的总耗时
    solve_p50_ms?: number | null;
    speed_p50_tps?: number | null;
    error_rate?: number | null;
    session_cache_rate?: number | null;
    cost?: number | null;
    cost_per_item?: number | null;
  };
  verdict: Verdict["verdict"] | null;
  verdict_label: string | null;
  verdict_level: string | null;
  verdict_evidence: string[];
  vs_reference: Record<string, Paired> | null;
  created_at: string | null;
  stale: boolean;
  runs: number;
};

export type Board = {
  suite_id: string;
  version: string | null;
  tier: string;
  versions: { version: string; scores: number; channels: number; latest: string | null }[];
  weights: Record<string, number>;
  rows: BoardRow[];
  rankings: Record<string, RankRow[]>;
};

export type HistoryRow = {
  score_id: string;
  batch_id: string;
  created_at: string | null;
  categories: Record<string, BoardCategory>;
  verdict: string | null;
  verdict_label: string | null;
};

export type DrawingChannel = {
  key: string;
  provider_model_id: number;
  provider_name: string;
  alias: string;
  canonical_model: string;
  is_reference: boolean;
  reference_tier: string | null;
  // 这个标准模型当前的原厂通道（参照，A 级优先）
  original: boolean;
  batch_id: string;
  created_at: string | null;
  // 人工评分（T7b）：各张图平均分的平均、评过的图数、评分总人次
  rating?: number | null;
  rated?: number;
  reviews?: number;
};

// by_rating：按评分从高到低的通道顺序，没评过的在最后
export type Drawings = { channels: DrawingChannel[]; items: SvgGalleryItem[]; by_rating?: string[] };

export function weightsText(weights: Record<string, number>): string {
  return Object.entries(weights)
    .map(([c, w]) => `${CATEGORY_LABELS[c] || c} ${Math.round(w * 100)}%`)
    .join(" + ");
}

/** 参照通道在榜单上的标记：A 级是原厂官方，B 级是腾讯云（可信云厂商）；不是参照返回 null。 */
export const REFERENCE_BADGES: Record<string, string> = { A: "原厂", B: "腾讯云" };

export function referenceBadge(isReference: boolean, tier: string | null | undefined): string | null {
  if (!isReference || !tier) return null;
  return REFERENCE_BADGES[tier] ?? `参照 ${tier} 级`;
}

/** 会话缓存命中率（0 到 1）写成百分数，统一保留一位小数；没有数据时是「-」。 */
export function cacheRateText(rate: number | null | undefined): string {
  return rate == null ? "-" : `${(rate * 100).toFixed(1)}%`;
}

/** 每题耗时：一分钟以内写秒，否则写分钟（一位小数）；没有数据时是「-」。 */
export function solveTimeText(ms: number | null | undefined): string {
  if (ms == null) return "-";
  return ms < 60_000 ? `${Math.round(ms / 1000)} 秒` : `${(ms / 60_000).toFixed(1)} 分钟`;
}
