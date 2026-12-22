"""性能与计费（docs/11 · 11.5 第 6 类）：从各类探针的响应里统计，只做提示，不参与判定。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class CallStat:
    ok: bool
    ttft_ms: int | None
    latency_ms: int | None
    prompt_tokens: int | None
    completion_tokens: int | None
    reasoning_tokens: int | None
    content_chars: int
    error_code: str | None = None
    # 多轮对话第 2 轮起的输入 token 和其中命中缓存的 token（没有按轮记录或没报缓存时为空）
    later_prompt_tokens: int | None = None
    later_cached_tokens: int | None = None
    category: str | None = None


# 每题耗时只看要写代码的题：工具题是多轮、长上下文和指纹题耗时取决于输入长度，混在一起没有意义
SOLVE_CATEGORIES = ("code", "contest")


def later_turns(usage: dict[str, Any]) -> tuple[int | None, int | None]:
    """多轮题第 2 轮起的输入 token 合计和命中缓存的合计；任一轮没报缓存就不算这道题。"""
    turns = (usage or {}).get("per_turn") or []
    later = turns[1:]
    if not later or any(
        t.get("prompt_tokens") is None or t.get("cached_tokens") is None for t in later
    ):
        return None, None
    return sum(t["prompt_tokens"] for t in later), sum(t["cached_tokens"] for t in later)


def percentile(values: list[float], q: float) -> float | None:
    """线性插值分位数；q 取 0 到 1。"""
    if not values:
        return None
    data = sorted(values)
    pos = (len(data) - 1) * q
    low = int(pos)
    high = min(low + 1, len(data) - 1)
    return data[low] + (data[high] - data[low]) * (pos - low)


def _round(value: float | None, digits: int = 1) -> float | None:
    return None if value is None else round(value, digits)


def summarize(
    calls: list[CallStat], price_input: float = 0.0, price_output: float = 0.0
) -> dict[str, Any]:
    finished = [c for c in calls if c.ok or c.error_code]
    ok = [c for c in calls if c.ok]
    ttfts = [float(c.ttft_ms) for c in ok if c.ttft_ms is not None]
    solves = [float(c.latency_ms) for c in ok if c.category in SOLVE_CATEGORIES and c.latency_ms]
    speeds = [
        c.completion_tokens / ((c.latency_ms - c.ttft_ms) / 1000)
        for c in ok
        if c.completion_tokens
        and c.latency_ms
        and c.ttft_ms is not None
        and c.latency_ms > c.ttft_ms
    ]
    errors: dict[str, int] = {}
    for c in finished:
        if not c.ok and c.error_code:
            errors[c.error_code] = errors.get(c.error_code, 0) + 1

    # 输出用量倍率：每个可见字符计了多少输出 token（去掉思考 token），和参照比较
    visible_tokens = 0
    visible_chars = 0
    for c in ok:
        if c.completion_tokens is None or c.content_chars <= 0:
            continue
        visible_tokens += c.completion_tokens - (c.reasoning_tokens or 0)
        visible_chars += c.content_chars

    later = [c for c in ok if c.later_prompt_tokens and c.later_cached_tokens is not None]
    later_prompt = sum(c.later_prompt_tokens or 0 for c in later)
    later_cached = sum(c.later_cached_tokens or 0 for c in later)

    prompt_total = sum(c.prompt_tokens or 0 for c in ok)
    completion_total = sum(c.completion_tokens or 0 for c in ok)
    return {
        "calls": len(calls),
        "succeeded": len(ok),
        "failed": len(finished) - len(ok),
        "error_rate": _round((len(finished) - len(ok)) / len(finished), 3) if finished else None,
        "errors": errors,
        "ttft_p50_ms": _round(percentile(ttfts, 0.5), 0),
        "ttft_p90_ms": _round(percentile(ttfts, 0.9), 0),
        "speed_p50_tps": _round(percentile(speeds, 0.5)),
        # 每题耗时：代码题和竞赛题每次回答从发出请求到回答结束的时间（含思考），中位数
        "solve_p50_ms": _round(percentile(solves, 0.5), 0),
        "solve_p90_ms": _round(percentile(solves, 0.9), 0),
        "tokens_per_char": _round(visible_tokens / visible_chars, 3) if visible_chars else None,
        "prompt_tokens": prompt_total,
        "completion_tokens": completion_total,
        # 会话缓存命中率：多轮题第 2 轮起，重发的对话有多少输入 token 命中了缓存
        "session_cache_rate": _round(later_cached / later_prompt, 3) if later_prompt else None,
        "session_cache_jobs": len(later),
        "cost": round((prompt_total * price_input + completion_total * price_output) / 1e6, 4),
    }


# 输出用量倍率比参照高出这么多，提示可能虚报输出用量
INFLATION_WARN = 1.3


def compare_usage(target: dict[str, Any], reference: dict[str, Any] | None) -> dict[str, Any]:
    mine = target.get("tokens_per_char")
    theirs = (reference or {}).get("tokens_per_char")
    if not mine or not theirs:
        return {"status": "unknown", "ratio": None, "note": "缺少用量数据，无法比较"}
    ratio = round(mine / theirs, 2)
    if ratio >= INFLATION_WARN:
        return {
            "status": "warn",
            "ratio": ratio,
            "note": f"同样长度的回答，计费 token 是参照的 {ratio} 倍，可能虚报输出用量",
        }
    return {"status": "ok", "ratio": ratio, "note": f"输出用量是参照的 {ratio} 倍，正常"}
