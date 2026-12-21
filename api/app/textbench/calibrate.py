"""出题校准（docs/11 · 11.8「出题与校准」）。

流程：选 3 到 5 个强弱不同的通道，用「校准」档位（完整档的代码题，没按标签分档时是全部代码题；每题 1 次）建一个批次跑完，
然后按区分度给每道题一个建议：
    keep        不同通道之间通过率差异大，保留
    too_easy    所有通道都 ≥ 90%，删掉（或留作链路检查的简单题）
    too_hard    所有通道都 ≤ 10%，先人工检查题目和测试，再决定删不删
    low_spread  通道之间差异小于 30 个百分点，区分度低
    insufficient 有效数据的通道不足 2 个，无法判断

另外提供命令行自检：用参考答案跑一遍隐藏测试，检查题目本身有没有写错。
    python -m app.textbench.calibrate check <题库 ID>
"""

from __future__ import annotations

import statistics
import sys
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

EASY = 0.9
HARD = 0.1
MIN_SPREAD = 0.3
VERDICT_ORDER = ("keep", "low_spread", "too_easy", "too_hard", "insufficient")


@dataclass
class Sample:
    probe_id: str
    channel: str
    # None：调用失败，不计入通过率
    score: float | None


def _verdict(rates: list[float]) -> str:
    if len(rates) < 2:
        return "insufficient"
    if all(r >= EASY for r in rates):
        return "too_easy"
    if all(r <= HARD for r in rates):
        return "too_hard"
    if max(rates) - min(rates) < MIN_SPREAD:
        return "low_spread"
    return "keep"


def analyze(
    samples: Iterable[Sample],
    channels: list[dict[str, Any]],
    meta: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """channels: [{key, label}]，按显示顺序；meta: {probe_id: {type, difficulty}}。"""
    scores: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for s in samples:
        if s.score is not None:
            scores[s.probe_id][s.channel].append(s.score)

    items: list[dict[str, Any]] = []
    for probe_id in meta:
        per_channel = scores.get(probe_id, {})
        rates = {
            c["key"]: (round(sum(v) / len(v), 3) if (v := per_channel.get(c["key"])) else None)
            for c in channels
        }
        valid = [r for r in rates.values() if r is not None]
        items.append(
            {
                "probe_id": probe_id,
                "type": meta[probe_id].get("type"),
                "difficulty": meta[probe_id].get("difficulty"),
                "rates": rates,
                "mean": round(statistics.fmean(valid), 3) if valid else None,
                "spread": round(max(valid) - min(valid), 3) if len(valid) >= 2 else None,
                "stdev": round(statistics.pstdev(valid), 3) if len(valid) >= 2 else None,
                "verdict": _verdict(valid),
            }
        )
    items.sort(key=lambda i: (VERDICT_ORDER.index(i["verdict"]), -(i["stdev"] or 0), i["probe_id"]))

    channel_rates = []
    for c in channels:
        values = [i["rates"][c["key"]] for i in items if i["rates"][c["key"]] is not None]
        channel_rates.append({**c, "mean": round(statistics.fmean(values), 3) if values else None})
    counts = {v: sum(1 for i in items if i["verdict"] == v) for v in VERDICT_ORDER}
    return {
        "thresholds": {"easy": EASY, "hard": HARD, "min_spread": MIN_SPREAD},
        "channels": channel_rates,
        "items": items,
        "counts": counts,
    }


# ---------------- 命令行自检 ----------------


def check_suite(suite_id: str) -> list[dict[str, Any]]:
    from .probes.code import self_check
    from .probes.tools import self_check as tools_self_check
    from .suite import get_suite

    suite = get_suite(suite_id)
    rows = []
    for item in suite.items.get("code", []) + suite.items.get("contest", []):
        result = self_check(item)
        if result is None:
            rows.append({"probe_id": item.probe_id, "status": "no_solution"})
        elif result.all_passed:
            rows.append({"probe_id": item.probe_id, "status": "ok", "ms": result.duration_ms})
        else:
            detail = result.error or "; ".join(
                f"#{f['index']} {f['error']}" for f in result.failures[:3]
            )
            rows.append({"probe_id": item.probe_id, "status": "failed", "detail": detail})
    for item in suite.items.get("tools", []):
        problems = tools_self_check(item)
        if problems:
            rows.append(
                {"probe_id": item.probe_id, "status": "failed", "detail": "; ".join(problems[:3])}
            )
        else:
            rows.append({"probe_id": item.probe_id, "status": "ok"})
    return rows


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2 or args[0] != "check":
        print("用法：python -m app.textbench.calibrate check <题库 ID>")
        return 2
    rows = check_suite(args[1])
    labels = {"ok": "通过", "failed": "失败", "no_solution": "无参考答案"}
    for row in rows:
        line = f"{labels[row['status']]:　<5} {row['probe_id']}"
        if row.get("detail"):
            line += f"  {row['detail']}"
        print(line)
    failed = sum(1 for r in rows if r["status"] == "failed")
    print(f"共检查 {len(rows)} 道题（代码题跑参考答案，工具题走标准调用），{failed} 道没有通过")
    return 1 if failed else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
