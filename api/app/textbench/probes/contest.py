"""竞赛题探针（docs/11 · 11.5 第 3 类）：算法竞赛原题，模型写代码，沙箱里跑原题的测试数据，全部通过才算做对。

判分和代码题完全一样（复用 CodeProbe），单独成一个类别，是为了：
- 在综合分里单独计权重（代码 60 / 工具调用 20 / 竞赛题 20，docs/11 · 11.6）；
- 输出上限比代码题高：难题常常要想 4 万 token 以上，6.5 万的上限会让强模型想不完、一行代码都写不出
  （2026-12-21 校准：pro 有 12 / 28 次用满 65536 没写出代码），竞赛题考的是能不能做对，不是想得快不快。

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
# 思考模型的上限：代码题的两倍。2026-12-21 实测 deepseek 官方、open-design 各通道都接受 131072
CONTEST_REASONING_MAX_TOKENS = 131072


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
