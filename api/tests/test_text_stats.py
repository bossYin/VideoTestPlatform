"""能力分统计：置信区间、配对比较、梯队。"""

from __future__ import annotations

import random

import pytest

from app.textbench import stats
from app.textbench.stats import all_pairs, bootstrap_ci, category_score, describe, paired, rank


def rates(values: list[float], prefix: str = "q") -> dict[str, float]:
    return {f"{prefix}{i:02d}": v for i, v in enumerate(values)}


def test_category_score_and_ci():
    data = category_score(rates([1, 1, 0, 0.5]))
    assert data["score"] == 62.5
    low, high = data["ci"]
    assert 0 <= low < 62.5 < high <= 100
    assert data["items"] == 4
    assert category_score({}) == {"score": None, "ci": None, "items": 0}
    # 只有一道题不给区间
    assert category_score(rates([1]))["ci"] is None


def test_ci_is_deterministic_and_narrows_with_more_items():
    rng = random.Random(1)
    few = [float(rng.random() < 0.6) for _ in range(10)]
    many = [float(rng.random() < 0.6) for _ in range(200)]
    assert bootstrap_ci(few) == bootstrap_ci(list(few))
    width = lambda ci: ci[1] - ci[0]  # noqa: E731
    assert width(bootstrap_ci(many)) < width(bootstrap_ci(few))


def test_paired_identical_is_not_significant():
    a = rates([1, 0, 0.5, 1, 0.25] * 6)
    result = paired(a, dict(a))
    assert result["diff"] == 0.0
    assert result["significant"] is False
    assert result["direction"] == "same"


def test_paired_clear_difference():
    strong = rates([1.0] * 20 + [0.5] * 10)
    weak = rates([0.5] * 20 + [0.0] * 10)
    result = paired(strong, weak)
    assert result["diff"] == 50.0
    assert result["significant"] and result["direction"] == "higher"
    assert result["ci"][0] > 0
    reverse = paired(weak, strong)
    assert reverse["direction"] == "lower" and reverse["diff"] == -50.0


def test_paired_cancels_item_difficulty():
    """题目难度差别很大，但 A 每道题都比 B 高一点：独立看两个区间重叠，配对比较能分出来。"""
    difficulty = [0.95, 0.9, 0.2, 0.1, 0.6, 0.5, 0.85, 0.15, 0.4, 0.7] * 3
    a = rates([min(1.0, d + 0.1) for d in difficulty])
    b = rates(difficulty)
    ci_a, ci_b = category_score(a)["ci"], category_score(b)["ci"]
    assert ci_a[0] < ci_b[1]  # 各自的区间重叠
    assert paired(a, b)["significant"]


def test_paired_uses_common_items_only():
    a = {"x": 1.0, "y": 1.0, "z": 0.0}
    b = {"x": 0.0, "y": 0.0}
    result = paired(a, b)
    assert result["items"] == 2
    assert result["diff"] == 100.0
    assert paired({"x": 1.0}, {"x": 0.0})["direction"] == "unknown"


def test_describe():
    strong = rates([1.0] * 20)
    weak = rates([0.4] * 20)
    assert describe(paired(strong, weak), "甲", "乙").startswith("甲 比 乙 高 60 分（95% 区间")
    assert "无显著差异" in describe(paired(strong, strong))
    assert "无法比较" in describe(paired({}, {}))


def test_rank_tiers():
    rng = random.Random(7)

    def model(p: float) -> dict[str, float]:
        # 每道题采样 4 次的通过率
        return rates([sum(rng.random() < p for _ in range(4)) / 4 for _ in range(40)])

    channels = [
        ("weak", model(0.3)),
        ("strong", model(0.9)),
        ("strong2", model(0.88)),
        ("none", {}),
    ]
    rows = rank(channels)
    assert [r["key"] for r in rows] == ["strong", "strong2", "weak", "none"] or [
        r["key"] for r in rows
    ] == ["strong2", "strong", "weak", "none"]
    tiers = {r["key"]: r["tier"] for r in rows}
    assert tiers["strong"] == tiers["strong2"] == 1
    assert tiers["weak"] == 2
    assert tiers["none"] is None
    leader = rows[0]
    assert leader["rank"] == 1 and leader["vs_leader"] is None
    weak = next(r for r in rows if r["key"] == "weak")
    assert weak["vs_leader"]["direction"] == "lower"


def test_all_pairs():
    pairs = all_pairs([("a", rates([1] * 5)), ("b", rates([0] * 5)), ("c", rates([1] * 5))])
    assert [(p["a"], p["b"]) for p in pairs] == [("a", "b"), ("a", "c"), ("b", "c")]
    assert pairs[0]["direction"] == "higher"
    assert pairs[1]["direction"] == "same"


def test_ci_does_not_depend_on_item_order():
    values = [0.0] * 7 + [-1.0] * 3
    shuffled = [-1.0, 0.0, 0.0, -1.0, 0.0, 0.0, 0.0, -1.0, 0.0, 0.0]
    assert bootstrap_ci(values) == bootstrap_ci(shuffled)
    a = {f"q{i}": 1.0 for i in range(10)}
    b1 = {**a, "q0": 0.0, "q1": 0.0, "q2": 0.0}
    b2 = {**a, "q7": 0.0, "q8": 0.0, "q9": 0.0}
    assert paired(b1, a) == paired(b2, a)


def _rates(n: int, passed: int) -> dict[str, float]:
    return {f"q{i}": 1.0 if i < passed else 0.0 for i in range(n)}


def test_composite_weights_code_sixty_tools_contest_twenty():
    w = stats.weights_for(["code", "contest", "tools", "long_context"])
    # 长上下文不计入综合分
    assert w == pytest.approx({"code": 0.6, "tools": 0.2, "contest": 0.2})
    # 题库没有竞赛题时在剩下的类别里归一
    assert stats.weights_for(["code", "tools"]) == pytest.approx({"code": 0.75, "tools": 0.25})
    assert stats.weights_for(["tools", "long_context"]) == pytest.approx({"tools": 1.0})
    assert stats.weights_for(["long_context"]) == {}
    data = {
        "code": _rates(10, 8),
        "contest": _rates(12, 6),
        "tools": _rates(20, 20),
        "long_context": _rates(4, 0),
    }
    result = stats.composite_score(data, w)
    # 0.6 × 80 + 0.2 × 50 + 0.2 × 100，按类别加权而不是按题数平均；长上下文 0 分不影响
    assert result["score"] == 78.0 and result["items"] == 42
    low, high = result["ci"]
    assert low <= 78.0 <= high
    # 同样的数据区间不变
    assert stats.composite_score(data, w)["ci"] == result["ci"]
    # 缺竞赛题成绩的通道不给综合分
    assert stats.composite_score({"code": data["code"], "tools": data["tools"]}, w)["missing"] == [
        "contest"
    ]


def test_composite_missing_category():
    w = stats.weights_for(["code", "tools"])
    result = stats.composite_score({"code": _rates(10, 5)}, w)
    assert result["score"] is None and result["missing"] == ["tools"]


def test_composite_paired_and_rank():
    w = stats.weights_for(["code", "tools"])
    strong = {"code": _rates(10, 10), "tools": _rates(10, 10)}
    same = {"code": _rates(10, 10), "tools": _rates(10, 10)}
    weak = {"code": _rates(10, 2), "tools": _rates(10, 10)}
    assert stats.composite_paired(strong, same, w)["direction"] == "same"
    result = stats.composite_paired(weak, strong, w)
    assert result["direction"] == "lower" and result["diff"] == round(-80 * 0.75, 1)
    # 缺一类的通道排在最后，没有梯队
    rows = stats.rank_composite(
        [("weak", weak), ("strong", strong), ("same", same), ("half", {"code": _rates(10, 10)})], w
    )
    assert [r["key"] for r in rows] == ["same", "strong", "weak", "half"]
    assert [r["tier"] for r in rows] == [1, 1, 2, None]
