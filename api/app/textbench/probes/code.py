"""代码题探针（docs/11 · 11.5 第 2 类）：模型写代码，沙箱里跑隐藏测试，全部通过才算做对。

题目格式（suites/<题库>/code/*.yaml）：
    id          题目 ID
    type        spec / bugfix / modify / algo / stdlib
    difficulty  easy / medium / hard
    entry       要实现的函数名（可选，填了会先检查函数是否存在）
    prompt      题意和函数签名
    setup       每条测试前都会执行的公共代码（可选）
    tests       隐藏测试列表，每条是一段 Python；可以用 with raises(ValueError): ...
    solution    参考答案（可选），只用于自检隐藏测试是否写对，不会发给模型
"""

from __future__ import annotations

import re
from typing import Any

from ..adapters.base import ChatRequest, ChatResult
from ..executor import ExecResult, get_executor, run_async
from ..suite import ProbeItem
from .base import ModelInfo, output_budget, simple_request

CATEGORY = "code"
TYPES = ("spec", "bugfix", "modify", "algo", "stdlib")
DIFFICULTIES = ("easy", "medium", "hard")
# 普通模型的上限；思考模型见 base.REASONING_MAX_TOKENS
CODE_MAX_TOKENS = 8192
MAX_STORED_CODE = 20000
INSTRUCTION = (
    "\n\n要求：只用 Python 3 标准库；只返回一个 ```python 代码块，"
    "里面包含完整实现（含需要的 import），不要写测试代码和示例调用。"
)

FENCE = re.compile(r"```[ \t]*([\w+-]*)[^\n]*\n(.*?)```", re.S)
PYTHON_TAGS = {"python", "py", "python3"}


def extract_code(content: str) -> tuple[str, str]:
    """返回 (代码, 提取方式)。提取方式：block / unclosed / whole / none。

    规则（docs/11 · 11.5）：取最后一个 Python 代码块；没有标语言的代码块也接受；
    回答被截断导致代码块没闭合时，取开头标记之后的全部内容；完全没有代码块时把整个回答当作代码。
    """
    text = content or ""
    blocks = FENCE.findall(text)
    tagged = [code for tag, code in blocks if tag.lower() in PYTHON_TAGS]
    untagged = [code for tag, code in blocks if not tag]
    if tagged or untagged:
        return (tagged or untagged)[-1].strip("\n"), "block"
    opening = re.search(r"```[ \t]*(?:python3?|py)?[^\n]*\n", text, re.I)
    if opening and "```" not in text[opening.end() :]:
        return text[opening.end() :].strip("\n"), "unclosed"
    stripped = text.strip()
    if not stripped:
        return "", "none"
    return stripped, "whole"


def validate_item(item: ProbeItem) -> None:
    data = item.data
    if not str(data.get("prompt") or "").strip():
        raise ValueError(f"{item.probe_id} 缺少 prompt")
    tests = data.get("tests")
    if not isinstance(tests, list) or not tests or not all(isinstance(t, str) for t in tests):
        raise ValueError(f"{item.probe_id} 的 tests 应为非空的字符串列表")
    if data.get("solution") is not None and not isinstance(data.get("solution"), str):
        raise ValueError(f"{item.probe_id} 的 solution 应为字符串")
    if data.get("type") is not None and data.get("type") not in TYPES:
        raise ValueError(f"{item.probe_id} 的 type 应为 {' / '.join(TYPES)}")
    if data.get("difficulty") is not None and data.get("difficulty") not in DIFFICULTIES:
        raise ValueError(f"{item.probe_id} 的 difficulty 应为 {' / '.join(DIFFICULTIES)}")


def self_check(item: ProbeItem) -> ExecResult | None:
    """用参考答案跑一遍隐藏测试；没有参考答案时返回 None。出题和校准时用。"""
    solution = item.data.get("solution")
    if not solution:
        return None
    return get_executor().run(
        solution,
        list(item.data["tests"]),
        entry=item.data.get("entry"),
        setup=str(item.data.get("setup") or ""),
    )


def _grade_json(
    item: ProbeItem, result: ChatResult, code: str, how: str, run: ExecResult | None
) -> tuple[float, dict[str, Any]]:
    grade: dict[str, Any] = {
        "type": item.data.get("type"),
        "difficulty": item.data.get("difficulty"),
        "extract": how,
        "truncated": result.finish_reason == "length",
        "code": code[:MAX_STORED_CODE],
    }
    if run is None:
        grade.update(status="no_code", passed=0, total=len(item.data["tests"]))
        grade["error"] = "回答里没有代码"
        return 0.0, grade
    grade.update(
        status=run.status,
        passed=run.passed,
        total=run.total,
        failures=run.failures,
        error=run.error,
        duration_ms=run.duration_ms,
    )
    return (1.0 if run.all_passed else 0.0), grade


class CodeProbe:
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
            max_tokens=output_budget(model, item.data.get("max_tokens") or CODE_MAX_TOKENS),
        )

    def _prepare(self, item: ProbeItem, result: ChatResult) -> tuple[str, str]:
        return extract_code(result.content)

    def grade(self, item: ProbeItem, result: ChatResult) -> tuple[float | None, dict[str, Any]]:
        code, how = self._prepare(item, result)
        if not code:
            return _grade_json(item, result, code, how, None)
        run = get_executor().run(
            code,
            list(item.data["tests"]),
            entry=item.data.get("entry"),
            setup=str(item.data.get("setup") or ""),
        )
        return _grade_json(item, result, code, how, run)

    async def grade_async(
        self, item: ProbeItem, result: ChatResult
    ) -> tuple[float | None, dict[str, Any]]:
        """worker 用这个：沙箱在线程里跑，不阻塞事件循环。"""
        code, how = self._prepare(item, result)
        if not code:
            return _grade_json(item, result, code, how, None)
        run = await run_async(
            code,
            list(item.data["tests"]),
            entry=item.data.get("entry"),
            setup=str(item.data.get("setup") or ""),
        )
        return _grade_json(item, result, code, how, run)


# ---------------- 报告汇总 ----------------

STATUS_KEYS = ("ok", "error", "timeout", "crash", "no_code")


def summarize(rows: list[tuple[str, float | None, dict[str, Any] | None]]) -> dict[str, Any]:
    """一个通道的代码题汇总。rows：(题目 ID, score, grade_json)，调用失败的 score 为 None。

    得分 = 各题通过率的平均（0 到 100）。置信区间、配对比较在 T5 补上（docs/11 · 11.6）。
    """
    by_item: dict[str, list[float]] = {}
    meta: dict[str, dict[str, Any]] = {}
    statuses = dict.fromkeys(STATUS_KEYS, 0)
    truncated = 0
    for probe_id, score, grade in rows:
        by_item.setdefault(probe_id, [])
        if score is None or grade is None:
            continue
        by_item[probe_id].append(score)
        meta.setdefault(
            probe_id, {"type": grade.get("type"), "difficulty": grade.get("difficulty")}
        )
        status = grade.get("status")
        if status in statuses:
            statuses[status] += 1
        truncated += bool(grade.get("truncated"))

    items = []
    for probe_id, scores in by_item.items():
        info = meta.get(probe_id, {})
        items.append(
            {
                "probe_id": probe_id,
                "type": info.get("type"),
                "difficulty": info.get("difficulty"),
                "samples": len(scores),
                "rate": round(sum(scores) / len(scores), 3) if scores else None,
            }
        )
    graded = [i for i in items if i["rate"] is not None]

    def mean_of(group: list[dict[str, Any]]) -> float | None:
        return round(100 * sum(i["rate"] for i in group) / len(group), 1) if group else None

    by_type = {t: mean_of([i for i in graded if i["type"] == t]) for t in TYPES}
    by_difficulty = {d: mean_of([i for i in graded if i["difficulty"] == d]) for d in DIFFICULTIES}
    return {
        "score": mean_of(graded),
        "items_graded": len(graded),
        "items_total": len(items),
        "samples": sum(i["samples"] for i in items),
        "by_type": {k: v for k, v in by_type.items() if v is not None},
        "by_difficulty": {k: v for k, v in by_difficulty.items() if v is not None},
        "statuses": statuses,
        "truncated": truncated,
        "items": items,
    }
