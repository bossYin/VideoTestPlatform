"""真伪校验（docs/11 · 11.6「真伪校验」）：拿一个通道的成绩和原厂基准比较，给出结论和证据。

结论按顺序判断，命中第一条就停：
    1 分词指纹不一致（A、B、C 级参照）              replaced   模型被替换
    2 长上下文判为输入被截断                        truncated  上下文被截断
    3 代码、工具、长上下文中 2 类以上显著偏低       degraded   降智
    4 只有 1 类显著偏低，或有去掉思考、注入、缓存等提示 suspicious 可疑
    5 参照是 D 级，或有效样本不足                   unknown    无法判定
    6 以上都不满足                                  consistent 和原厂一致
D 级（同模型其他通道交叉对比）时 1 到 3 条最多降到「可疑」。

「显著偏低」要同时满足：配对差的置信区间整体低于 0，且平均差超过 15 分；共同的题少于 10 道记为样本不足。
"""

from __future__ import annotations

from typing import Any

from . import stats

CATEGORIES = ("code", "contest", "tools", "long_context")
CATEGORY_LABELS = {
    "code": "代码题",
    "contest": "竞赛题",
    "tools": "工具调用",
    "long_context": "长上下文",
}
MIN_ITEMS = 10
MIN_DROP = 15.0
LEVELS = ("A", "B", "C", "D")
HEAVY = ("replaced", "truncated", "degraded")

LABELS = {
    "replaced": "模型被替换",
    "truncated": "上下文被截断",
    "degraded": "降智",
    "suspicious": "可疑",
    "unknown": "无法判定",
    "consistent": "和原厂一致",
}


def category_check(target: stats.Rates, baseline: stats.Rates) -> dict[str, Any]:
    """单个类别：目标对比基准的配对差，以及是否显著偏低。"""
    result = stats.paired(target, baseline)
    if result["items"] < MIN_ITEMS or result["ci"] is None:
        status = "insufficient"
    elif result["ci"][1] < 0 and result["diff"] <= -MIN_DROP:
        status = "lower"
    else:
        status = "ok"
    return {**result, "status": status}


def _fingerprint_flags(fp: dict[str, Any] | None, baseline_cache: bool = False) -> list[str]:
    """指纹里不足以单独定性、但值得提示的地方。原厂自己也总是给出同样回答时，不算缓存。"""
    if not fp:
        return []
    flags = []
    if (fp.get("tokenizer") or {}).get("status") == "offset":
        flags.append("每段输入都多出固定数量的 token，可能被注入了系统提示词")
    if (fp.get("reasoning") or {}).get("status") == "stripped":
        flags.append("参照有思考过程，这个通道没有，可能被去掉了思考")
    if (fp.get("cache") or {}).get("status") == "suspect" and not baseline_cache:
        flags.append("开放题多次采样的回答完全一样，可能返回了缓存")
    return flags


def decide(
    *,
    target_rates: dict[str, stats.Rates],
    baseline_rates: dict[str, stats.Rates],
    level: str,
    baseline_label: str,
    fingerprint: dict[str, Any] | None = None,
    truncation: dict[str, Any] | None = None,
    baseline_cache: bool = False,
) -> dict[str, Any]:
    """返回 {verdict, label, level, baseline, categories, evidence}。

    target_rates / baseline_rates：各类别每道题的通过率（0 到 1）。
    fingerprint：fingerprint.compare 的结果（和同一参照比较）；没有时不看指纹。
    truncation：长上下文汇总里的 truncation 字段。
    baseline_cache：原厂基准的开放题回答也完全一样（模型本身就很确定），这时不把相同回答当成缓存。
    """
    if level not in LEVELS:
        raise ValueError(f"未知的参照等级 {level}")
    cross = level == "D"
    categories = {
        c: category_check(target_rates[c], baseline_rates[c])
        for c in CATEGORIES
        if target_rates.get(c) and baseline_rates.get(c)
    }
    lower = [c for c, r in categories.items() if r["status"] == "lower"]
    sufficient = [c for c, r in categories.items() if r["status"] != "insufficient"]
    tokenizer = (fingerprint or {}).get("tokenizer") or {}
    flags = _fingerprint_flags(fingerprint, baseline_cache)

    evidence: list[str] = []
    for c, r in categories.items():
        name = CATEGORY_LABELS[c]
        if r["status"] == "insufficient":
            evidence.append(f"{name}：共同的题只有 {r['items']} 道，样本不足")
            continue
        verdict_word = (
            "显著偏低"
            if r["status"] == "lower"
            else ("差异不显著" if not r["significant"] else "有差异但不到 15 分")
        )
        evidence.append(
            f"{name}：配对差 {r['diff']:+.1f} 分（95% 区间 {r['ci'][0]} 到 {r['ci'][1]}，{r['items']} 道题），{verdict_word}"
        )
    if tokenizer.get("status") == "mismatch":
        evidence.append("分词指纹不一致：同样的输入，token 数和参照对不上，用的不是同一个分词器")
    elif tokenizer.get("status") == "match":
        evidence.append("分词指纹一致：没有换成别家的模型")
    if truncation:
        evidence.append(
            f"长上下文 {truncation.get('length')} 档：应有约 {truncation.get('expected_tokens')} 个输入 token，"
            f"上游只报了 {truncation.get('prompt_tokens')} 个，输入被截断"
        )
    evidence.extend(flags)

    if tokenizer.get("status") == "mismatch" and not cross:
        verdict = "replaced"
    elif truncation:
        verdict = "truncated"
    elif len(lower) >= 2:
        verdict = "degraded"
    elif lower or flags:
        verdict = "suspicious"
    elif cross or not sufficient:
        verdict = "unknown"
    else:
        verdict = "consistent"
    if cross and verdict in HEAVY:
        verdict = "suspicious"
        evidence.append("参照是同模型其他通道的交叉对比（D 级），可信度不够，结论最多到「可疑」")
    if verdict == "degraded" and tokenizer.get("status") == "match":
        evidence.append("模型没有换成别家，但能力明显下降，可能是量化版或蒸馏版")

    return {
        "verdict": verdict,
        "label": LABELS[verdict],
        "level": level,
        "baseline": baseline_label,
        "categories": {
            c: {k: r[k] for k in ("diff", "ci", "items", "significant", "status")}
            for c, r in categories.items()
        },
        "evidence": evidence,
    }


def pool(rates_list: list[stats.Rates]) -> stats.Rates:
    """D 级参照：把同模型其他通道每道题的通过率取平均。"""
    sums: dict[str, list[float]] = {}
    for rates in rates_list:
        for pid, value in rates.items():
            if value is not None:
                sums.setdefault(pid, []).append(value)
    return {pid: sum(v) / len(v) for pid, v in sums.items()}
