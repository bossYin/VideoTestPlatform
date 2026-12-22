"""竞赛题探针（docs/11 · 11.5 第 3 类）：算法竞赛原题，模型写代码，沙箱里跑原题的测试数据，全部通过才算做对。

判分和代码题完全一样（复用 CodeProbe），单独成一个类别，是为了：
- 在综合分里单独计权重（代码 60 / 工具调用 20 / 竞赛题 20，docs/11 · 11.6）；
- 输出上限和代码题一样是 65536：在这个预算里做出来才算对，想得太久没写出代码记 0 分。
  2026-12-21 试过 131072，deepseek 系几乎全对、拉不开差距，又改回 65536。

题目格式同代码题（suites/<题库>/contest.yaml 或 contest/*.yaml）；type 写 contest，scoring 一般写 groups
（只有一组，等于全部通过才得分，好处是整体超时时会逐条重跑）。
"""

from __future__ import annotations

from typing import Any

from ..adapters.base import ChatRequest
from ..suite import ProbeItem
from .base import ModelInfo, output_budget, simple_request
from .code import INSTRUCTION, CodeProbe, summarize
from .code import validate_item as validate_code_item

CATEGORY = "contest"
TYPES = ("contest",)
# 普通模型的上限，和代码题一样
CONTEST_MAX_TOKENS = 16384
# 思考模型的上限，和代码题一样 65536。2026-12-21 试过放宽到 131072：deepseek 系几乎全对、拉不开差距，
# 而且费时费钱；限定在 65536 内做出来，也算进了效率（2026-12-22 改回）
CONTEST_REASONING_MAX_TOKENS = 65536


def validate_item(item: ProbeItem) -> None:
    kind = item.data.get("type")
    if kind is not None and kind not in TYPES:
        raise ValueError(f"{item.probe_id} 的 type 应为 contest")
    validate_code_item(ProbeItem(item.probe_id, item.category, {**item.data, "type": None}))


class ContestProbe(CodeProbe):
    category = CATEGORY

    def build(self, item: ProbeItem, model: ModelInfo) -> ChatRequest | None:
        prompted = ProbeItem(
            probe_id=item.probe_id,
            category=item.category,
            data={**item.data, "prompt": str(item.data["prompt"]).rstrip() + INSTRUCTION},
        )
        return simple_request(
            prompted,
            model,
            max_tokens=output_budget(
                model,
                item.data.get("max_tokens") or CONTEST_MAX_TOKENS,
                CONTEST_REASONING_MAX_TOKENS,
            ),
        )


def summarize_contest(
    rows: list[tuple[str, float | None, dict[str, Any] | None]],
) -> dict[str, Any]:
    """和代码题的汇总一样（得分、按难度、判分状态、逐题通过率）。"""
    return summarize(rows)
