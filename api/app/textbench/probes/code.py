"""代码题探针（docs/11 · 11.5 第 2 类）：模型写代码，沙箱里跑隐藏测试。

默认全部通过才算做对（1 分），否则 0 分；题目写了 `scoring: partial` 时按通过的测试比例给分；
写了 `scoring: groups` 时按组给分：测试分成若干组，一组全部通过才得这组的分，得分 = 通过的组数 / 组数
（大任务用：只按条数给分时，错一两条边界只扣几分，拉不开差距）。

题目格式（suites/<题库>/code/*.yaml）：
    id          题目 ID
    type        spec / bugfix / modify / algo / stdlib / project（大任务）/ reasoning（推理题）
    difficulty  easy / medium / hard
    scoring     all（默认，全对才得分）/ partial（按通过比例给分）/ groups（按组给分）
    groups      scoring: groups 时必填：和 tests 一样长的列表，每条测试属于哪一组（组名）
    tags        标签列表（可选），档位可以按标签选题，例如 [quick]
    max_tokens  这道题的输出上限（可选），大任务要调高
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
from ..executor import ExecResult, get_executor, in_slot
from ..suite import ProbeItem
from .base import ModelInfo, output_budget, simple_request

CATEGORY = "code"
TYPES = ("spec", "bugfix", "modify", "algo", "stdlib", "project", "reasoning")
SCORINGS = ("all", "partial", "groups")
DIFFICULTIES = ("easy", "medium", "hard")
# 普通模型的上限
CODE_MAX_TOKENS = 8192
# 思考模型的上限：思考和正文算在一起。大任务常先想 2 到 3 万 token，32768 不够
# （2026-12-20 原厂 pro 有 6 道题把 32768 全用在思考上，一行代码都没写）
CODE_REASONING_MAX_TOKENS = 65536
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
    if data.get("scoring", "all") not in SCORINGS:
        raise ValueError(f"{item.probe_id} 的 scoring 应为 {' / '.join(SCORINGS)}")
    groups = data.get("groups")
    if data.get("scoring") == "groups":
        if (
            not isinstance(groups, list)
            or len(groups) != len(data["tests"])
            or not all(isinstance(g, str) and g for g in groups)
        ):
            raise ValueError(f"{item.probe_id} 的 groups 应为和 tests 一样长的组名列表")
    elif groups is not None:
        raise ValueError(f"{item.probe_id} 写了 groups，scoring 应为 groups")


def is_partial(item: ProbeItem) -> bool:
    """按比例或按组给分（不是全对才得分）。"""
    return item.data.get("scoring") in ("partial", "groups")


def group_results(item: ProbeItem, run: ExecResult) -> list[dict[str, Any]] | None:
    """按组给分的题：每组通过几条、共几条、是否整组通过；按组第一次出现的顺序。其他题返回 None。"""
    if item.data.get("scoring") != "groups":
        return None
    failed = set(run.failed) if run.status == "ok" else set(range(len(item.data["tests"])))
    order: dict[str, dict[str, Any]] = {}
    for index, name in enumerate(item.data["groups"]):
        group = order.setdefault(name, {"name": name, "passed": 0, "total": 0})
        group["total"] += 1
        if index not in failed:
            group["passed"] += 1
    for group in order.values():
        group["ok"] = group["passed"] == group["total"]
    return list(order.values())


def run_tests(item: ProbeItem, code: str) -> ExecResult:
    """跑隐藏测试。按比例给分的题如果整体超时或沙箱崩溃，再逐条单独跑，
    这样一条死循环的测试不会让其他测试的分数一起归零。"""
    executor = get_executor()
    tests = list(item.data["tests"])
    kwargs = {"entry": item.data.get("entry"), "setup": str(item.data.get("setup") or "")}
    run = executor.run(code, tests, **kwargs)
    if not is_partial(item) or run.status not in ("timeout", "crash") or len(tests) < 2:
        return run
    passed, failures, duration = 0, [], run.duration_ms
    for index, test in enumerate(tests):
        one = executor.run(code, [test], **kwargs)
        duration += one.duration_ms
        if one.all_passed:
            passed += 1
        else:
            error = one.error or (one.failures[0].get("error") if one.failures else None)
            failures.append({"index": index, "error": error or one.status})
    return ExecResult(
        status="ok",
        passed=passed,
        total=len(tests),
        failures=failures[:20],
        failed=[f["index"] for f in failures],
        error=f"整体运行{'超时' if run.status == 'timeout' else '异常退出'}，已逐条重跑",
        duration_ms=duration,
    )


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


def score_of(item: ProbeItem, run: ExecResult) -> float:
    groups = group_results(item, run)
    if groups is not None:
        if run.status != "ok" or not groups:
            return 0.0
        return round(sum(g["ok"] for g in groups) / len(groups), 4)
    if is_partial(item):
        if run.status != "ok" or not run.total:
            return 0.0
        return round(run.passed / run.total, 4)
    return 1.0 if run.all_passed else 0.0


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
        if result.finish_reason == "length" and not (result.content or "").strip():
            # 输出上限全用在思考上，正文一个字没写：照算 0 分，但和「写了但没有代码」分开统计
            grade.update(status="reasoning_exhausted", passed=0, total=len(item.data["tests"]))
            grade["truncated"] = False
            grade["error"] = "思考用完了输出上限，没写出代码"
            return 0.0, grade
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
    grade["scoring"] = item.data.get("scoring") or "all"
    groups = group_results(item, run)
    if groups is not None:
        grade["groups"] = groups
    return score_of(item, run), grade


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
            max_tokens=output_budget(
                model, item.data.get("max_tokens") or CODE_MAX_TOKENS, CODE_REASONING_MAX_TOKENS
            ),
        )

    def _prepare(self, item: ProbeItem, result: ChatResult) -> tuple[str, str]:
        return extract_code(result.content)

    def grade(self, item: ProbeItem, result: ChatResult) -> tuple[float | None, dict[str, Any]]:
        code, how = self._prepare(item, result)
        if not code:
            return _grade_json(item, result, code, how, None)
        return _grade_json(item, result, code, how, run_tests(item, code))

    async def grade_async(
        self, item: ProbeItem, result: ChatResult
    ) -> tuple[float | None, dict[str, Any]]:
        """worker 用这个：沙箱在线程里跑，不阻塞事件循环。"""
        code, how = self._prepare(item, result)
        if not code:
            return _grade_json(item, result, code, how, None)
        run = await in_slot(run_tests, item, code)
        return _grade_json(item, result, code, how, run)


# ---------------- 报告汇总 ----------------

STATUS_KEYS = (
    "ok",
    "error",
    "timeout",
    "crash",
    "no_code",
    "reasoning_exhausted",
    "upstream_timeout",
)


def summarize(rows: list[tuple[str, float | None, dict[str, Any] | None]]) -> dict[str, Any]:
    """一个通道的代码题汇总。rows：(题目 ID, score, grade_json)，调用失败的 score 为 None；
    上游超时的 score 为 0，照常计入。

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
