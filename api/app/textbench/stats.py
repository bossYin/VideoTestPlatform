"""能力分的统计（docs/11 · 11.6）：按题重抽样的置信区间、配对比较、梯队。

输入都是「题目 ID → 通过率（0 到 1）」，输出的分数和差值都换算成 0 到 100。

为什么按题重抽样：同一道题的几次采样高度相关（题难就都错），按次数重抽样会把区间算得过窄。
为什么用配对比较：所有通道答的是同一批题，逐题相减就把「题目难度」这个最大的波动来源抵消了，
比两个独立比例的检验灵敏得多。

重抽样用固定的随机种子，同样的数据每次算出同样的区间，报告不会每次刷新都变。
"""

from __future__ import annotations

import random
from collections.abc import Callable, Sequence
from typing import Any

BOOTSTRAP_ROUNDS = 1000
SEED = 20261217
CONFIDENCE = 0.95
# 题数少于这个值不给区间，也不判显著
MIN_ITEMS = 2

Rates = dict[str, float]


def _resample_indexes(n: int, rounds: int = BOOTSTRAP_ROUNDS) -> list[list[int]]:
    rng = random.Random(SEED + n)
    return [[rng.randrange(n) for _ in range(n)] for _ in range(rounds)]


_CACHE: dict[int, list[list[int]]] = {}


def _indexes(n: int) -> list[list[int]]:
    """同样题数的重抽样下标只生成一次，多次配对比较共用。"""
    if n not in _CACHE:
        _CACHE[n] = _resample_indexes(n)
    return _CACHE[n]


def _percentile(sorted_values: Sequence[float], q: float) -> float:
    if not sorted_values:
        raise ValueError("empty")
    pos = (len(sorted_values) - 1) * q
    low = int(pos)
    high = min(low + 1, len(sorted_values) - 1)
    return sorted_values[low] + (sorted_values[high] - sorted_values[low]) * (pos - low)


def bootstrap_ci(values: Sequence[float]) -> tuple[float, float] | None:
    """均值的 95% 区间（百分位法）。题数不足时返回 None。"""
    n = len(values)
    if n < MIN_ITEMS:
        return None
    # 先排序：同样的一组数不管题目顺序如何，算出的区间都一样
    values = sorted(values)
    means = sorted(sum(values[i] for i in idx) / n for idx in _indexes(n))
    tail = (1 - CONFIDENCE) / 2
    return _percentile(means, tail), _percentile(means, 1 - tail)


def _pct(value: float) -> float:
    return round(100 * value, 1)


def category_score(rates: Rates) -> dict[str, Any]:
    """一个通道一个类别的能力分：各题通过率的平均和 95% 区间。"""
    values = [v for v in rates.values() if v is not None]
    if not values:
        return {"score": None, "ci": None, "items": 0}
    ci = bootstrap_ci(values)
    return {
        "score": _pct(sum(values) / len(values)),
        "ci": None if ci is None else [_pct(ci[0]), _pct(ci[1])],
        "items": len(values),
    }


def paired(a: Rates, b: Rates) -> dict[str, Any]:
    """A 减 B 的配对比较，只用两边都有成绩的题。

    significant：区间不含 0；direction：higher / lower / same（不显著）/ unknown（题数不足）。
    """
    common = sorted(k for k in a.keys() & b.keys() if a[k] is not None and b[k] is not None)
    if len(common) < MIN_ITEMS:
        return {
            "diff": None,
            "ci": None,
            "items": len(common),
            "significant": False,
            "direction": "unknown",
        }
    diffs = [a[k] - b[k] for k in common]
    mean = sum(diffs) / len(diffs)
    ci = bootstrap_ci(diffs)
    assert ci is not None
    low, high = ci
    # 两边逐题完全一样时区间退化成一个点 0，不算显著
    significant = low > 0 or high < 0
    direction = "same" if not significant else ("higher" if mean > 0 else "lower")
    return {
        "diff": _pct(mean),
        "ci": [_pct(low), _pct(high)],
        "items": len(common),
        "significant": significant,
        "direction": direction,
    }


def describe(result: dict[str, Any], a: str = "A", b: str = "B") -> str:
    """配对比较的一句话结论，报告和页面共用这个写法。"""
    if result["direction"] == "unknown":
        return f"{a} 和 {b} 共同的题不足 {MIN_ITEMS} 道，无法比较"
    low, high = result["ci"]
    span = f"95% 区间 {low:g} 到 {high:g}"
    if not result["significant"]:
        return f"{a} 和 {b} 无显著差异（差 {result['diff']:g} 分，{span}）"
    word = "高" if result["direction"] == "higher" else "低"
    return f"{a} 比 {b} {word} {abs(result['diff']):g} 分（{span}）"


def rank(
    channels: list[tuple[str, Any]],
    score: Callable[[Any], dict[str, Any]] = category_score,
    compare: Callable[[Any, Any], dict[str, Any]] = paired,
) -> list[dict[str, Any]]:
    """按分数排序并分梯队：和本梯队领头的通道差异不显著的都归入同一梯队。

    channels：(通道键, 各题通过率)。没有成绩的通道排在最后，梯队为 None。
    综合排名传入 composite 的 score 和 compare，数据是「类别 → 各题通过率」。
    """
    scored = []
    unscored = []
    for key, rates in channels:
        summary = score(rates)
        (scored if summary["score"] is not None else unscored).append((key, rates, summary))
    scored.sort(key=lambda row: (-row[2]["score"], row[0]))

    rows: list[dict[str, Any]] = []
    leader = scored[0] if scored else None
    tier = 0
    tier_head: tuple[str, Rates, dict[str, Any]] | None = None
    for position, (key, rates, summary) in enumerate(scored, start=1):
        if tier_head is None:
            tier, tier_head = 1, (key, rates, summary)
        elif compare(tier_head[1], rates)["significant"]:
            tier, tier_head = tier + 1, (key, rates, summary)
        vs_leader = None if leader is None or leader[0] == key else compare(rates, leader[1])
        rows.append(
            {
                "key": key,
                "rank": position,
                "tier": tier,
                **summary,
                "vs_leader": vs_leader,
            }
        )
    rows.extend(
        {"key": key, "rank": None, "tier": None, **summary, "vs_leader": None}
        for key, _, summary in unscored
    )
    return rows


def all_pairs(channels: list[tuple[str, Rates]]) -> list[dict[str, Any]]:
    """所有通道两两比较（A 在前，B 在后，A 的键小于 B 的键之外不做约定；页面按需取反）。"""
    out = []
    for i, (key_a, rates_a) in enumerate(channels):
        for key_b, rates_b in channels[i + 1 :]:
            out.append({"a": key_a, "b": key_b, **paired(rates_a, rates_b)})
    return out


# ---------------- 综合分 ----------------
# 代码 60%、工具调用 20%、竞赛题 20%（2026-12-21 加竞赛题；之前代码 70 / 工具 30，再之前 60 / 30 / 10、50 / 25 / 25）。
# 长上下文不计入综合分：大多数模型都满分，区分不出来，只在榜单上单独列一栏。
# 按类别加权而不是按题数平均：各类题数不同，按题数平均会让题多的类别说了算。
WEIGHTS: dict[str, float] = {"code": 0.6, "tools": 0.2, "contest": 0.2}

ByCategory = dict[str, Rates]


def _clean(rates: Rates | None) -> list[float]:
    return [v for v in (rates or {}).values() if v is not None]


def weights_for(categories: Sequence[str]) -> dict[str, float]:
    """在榜单实际出现的类别里重新归一权重（比如题库没有长上下文题时，代码占 2/3）。"""
    present = {c: WEIGHTS[c] for c in categories if c in WEIGHTS}
    total = sum(present.values())
    return {c: w / total for c, w in present.items()} if total else {}


def _weighted_ci(
    columns: dict[str, list[float]], weights: dict[str, float]
) -> tuple[float, float] | None:
    """各类别各自按题重抽样，同一轮的类别均值加权相加，得到综合分（或综合差）的区间。"""
    if any(len(values) < MIN_ITEMS for values in columns.values()):
        return None
    ordered = {c: sorted(v) for c, v in columns.items()}
    totals = [0.0] * BOOTSTRAP_ROUNDS
    for category, values in ordered.items():
        n = len(values)
        w = weights[category]
        for r, idx in enumerate(_indexes(n)):
            totals[r] += w * sum(values[i] for i in idx) / n
    totals.sort()
    tail = (1 - CONFIDENCE) / 2
    return _percentile(totals, tail), _percentile(totals, 1 - tail)


def composite_score(rates: ByCategory, weights: dict[str, float]) -> dict[str, Any]:
    """综合分 = 各类别得分按权重相加。缺任何一类成绩就不给综合分，列出缺了哪些。"""
    columns = {c: _clean(rates.get(c)) for c in weights}
    missing = [c for c, values in columns.items() if not values]
    items = sum(len(v) for v in columns.values())
    if not weights or missing:
        return {"score": None, "ci": None, "items": items, "missing": missing}
    mean = sum(weights[c] * sum(v) / len(v) for c, v in columns.items())
    ci = _weighted_ci(columns, weights)
    return {
        "score": _pct(mean),
        "ci": None if ci is None else [_pct(ci[0]), _pct(ci[1])],
        "items": items,
        "missing": [],
    }


def composite_paired(a: ByCategory, b: ByCategory, weights: dict[str, float]) -> dict[str, Any]:
    """综合分的配对比较：每类逐题相减，各类的平均差按权重相加。任何一类共同的题不足就无法比较。"""
    columns: dict[str, list[float]] = {}
    for category in weights:
        ra, rb = a.get(category) or {}, b.get(category) or {}
        common = sorted(k for k in ra.keys() & rb.keys() if ra[k] is not None and rb[k] is not None)
        columns[category] = [ra[k] - rb[k] for k in common]
    items = sum(len(v) for v in columns.values())
    if not weights or any(len(v) < MIN_ITEMS for v in columns.values()):
        return {
            "diff": None,
            "ci": None,
            "items": items,
            "significant": False,
            "direction": "unknown",
        }
    mean = sum(weights[c] * sum(v) / len(v) for c, v in columns.items())
    ci = _weighted_ci(columns, weights)
    assert ci is not None
    low, high = ci
    significant = low > 0 or high < 0
    direction = "same" if not significant else ("higher" if mean > 0 else "lower")
    return {
        "diff": _pct(mean),
        "ci": [_pct(low), _pct(high)],
        "items": items,
        "significant": significant,
        "direction": direction,
    }


def rank_composite(
    channels: list[tuple[str, ByCategory]], weights: dict[str, float]
) -> list[dict[str, Any]]:
    return rank(
        channels,
        score=lambda r: composite_score(r, weights),
        compare=lambda x, y: composite_paired(x, y, weights),
    )
