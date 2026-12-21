"""代码题探针：代码提取、建请求、沙箱判分、题目格式检查。"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from app.textbench.adapters.base import ChatResult
from app.textbench.executor import get_executor
from app.textbench.probes import get_probe
from app.textbench.probes.code import (
    CODE_MAX_TOKENS,
    CODE_REASONING_MAX_TOKENS,
    TYPES,
    CodeProbe,
    extract_code,
    self_check,
    summarize,
    validate_item,
)
from app.textbench.suite import BUILTIN_DIR, ProbeItem, SuiteError, load_suite


@dataclass
class FakeModel:
    upstream_model: str = "vendor/chat-model"
    supports_tools: bool = True
    supports_reasoning: bool = True
    context_window: int | None = None


probe = CodeProbe()

ITEM = ProbeItem(
    "code/add",
    "code",
    {
        "id": "add",
        "type": "spec",
        "difficulty": "easy",
        "entry": "add",
        "prompt": "实现 add(a, b)，返回两数之和。",
        "tests": ["assert add(1, 2) == 3", "assert add(-1, 1) == 0"],
    },
)

GOOD = "def add(a, b):\n    return a + b\n"
BAD = "def add(a, b):\n    return abs(a) + b\n"


def answer(text: str, finish: str = "stop") -> ChatResult:
    return ChatResult(content=text, finish_reason=finish)


# ---------------- 代码提取 ----------------


def test_extract_last_python_block():
    text = "先看思路：\n```python\nx = 1\n```\n最终版本：\n```python\n" + GOOD + "```\n说明"
    assert extract_code(text) == (GOOD.strip("\n"), "block")


def test_extract_prefers_python_over_other_languages():
    text = "```python\n" + GOOD + "```\n运行：\n```bash\npython main.py\n```"
    code, how = extract_code(text)
    assert code.startswith("def add") and how == "block"


def test_extract_untagged_block():
    assert extract_code("```\n" + GOOD + "```") == (GOOD.strip("\n"), "block")


def test_extract_unclosed_block_when_truncated():
    code, how = extract_code("```python\ndef add(a, b):\n    return a +")
    assert how == "unclosed"
    assert code.startswith("def add")


def test_extract_whole_answer_without_fence():
    assert extract_code(GOOD) == (GOOD.strip(), "whole")


def test_extract_empty():
    assert extract_code("  \n") == ("", "none")


# ---------------- 建请求与判分 ----------------


def test_build_appends_instruction_and_uses_large_max_tokens():
    request = probe.build(ITEM, FakeModel())
    assert request is not None
    assert request.model == "vendor/chat-model"
    # 思考模型的思考也算在输出上限里，代码题放宽到 65536
    assert request.max_tokens == CODE_REASONING_MAX_TOKENS == 65536
    plain = probe.build(ITEM, FakeModel(supports_reasoning=False))
    assert plain is not None and plain.max_tokens == CODE_MAX_TOKENS
    content = request.messages[0].content
    assert content.startswith("实现 add(a, b)")
    assert "只返回一个 ```python 代码块" in content
    assert request.temperature is None  # 用模型默认温度，和平时调用一致


def test_registered_in_probes():
    assert isinstance(get_probe("code"), CodeProbe)


def test_grade_correct_answer():
    score, grade = probe.grade(ITEM, answer(f"```python\n{GOOD}```"))
    assert score == 1.0
    assert grade["status"] == "ok"
    assert (grade["passed"], grade["total"]) == (2, 2)
    assert grade["type"] == "spec" and grade["difficulty"] == "easy"
    assert grade["code"].startswith("def add")


def test_grade_wrong_answer_records_failures():
    score, grade = probe.grade(ITEM, answer(f"```python\n{BAD}```"))
    assert score == 0.0
    assert grade["passed"] == 1
    assert grade["failures"][0]["index"] == 1


def test_grade_no_code():
    score, grade = probe.grade(ITEM, answer(""))
    assert score == 0.0
    assert grade["status"] == "no_code"


def test_grade_marks_reasoning_exhausted():
    # 输出上限全用在思考上、正文为空：照算 0 分，单独记一类，不算普通截断
    score, grade = probe.grade(ITEM, answer("", "length"))
    assert score == 0.0
    assert grade["status"] == "reasoning_exhausted" and grade["truncated"] is False
    summary = summarize([("code/a", score, grade)])
    assert summary["statuses"]["reasoning_exhausted"] == 1 and summary["truncated"] == 0


def test_grade_marks_truncated_answers():
    score, grade = probe.grade(ITEM, answer("```python\ndef add(a, b):\n    return (a +", "length"))
    assert score == 0.0
    assert grade["truncated"] is True
    assert grade["extract"] == "unclosed"


async def test_grade_async_matches_sync():
    score, grade = await probe.grade_async(ITEM, answer(f"```python\n{GOOD}```"))
    assert score == 1.0 and grade["passed"] == 2


async def test_grade_async_no_code():
    score, grade = await probe.grade_async(ITEM, answer(""))
    assert score == 0.0 and grade["status"] == "no_code"


# ---------------- 题目格式 ----------------


@pytest.mark.parametrize(
    "data, message",
    [
        ({"id": "x", "tests": ["assert 1"]}, "缺少 prompt"),
        ({"id": "x", "prompt": "p"}, "tests"),
        ({"id": "x", "prompt": "p", "tests": []}, "tests"),
        ({"id": "x", "prompt": "p", "tests": [1]}, "tests"),
        ({"id": "x", "prompt": "p", "tests": ["a"], "type": "quiz"}, "type"),
        ({"id": "x", "prompt": "p", "tests": ["a"], "difficulty": "x"}, "difficulty"),
        ({"id": "x", "prompt": "p", "tests": ["a"], "scoring": "most"}, "scoring"),
    ],
)
def test_validate_item_rejects_bad_items(data, message):
    with pytest.raises(ValueError, match=message):
        validate_item(ProbeItem("code/x", "code", data))


def test_suite_loader_reports_bad_code_item(tmp_path):
    (tmp_path / "suite.yaml").write_text(
        "tiers:\n  quick:\n    categories:\n      code: {count: all, samples: 1}\n",
        encoding="utf-8",
    )
    (tmp_path / "code").mkdir()
    (tmp_path / "code" / "a.yaml").write_text(
        "items:\n  - id: a\n    prompt: p\n", encoding="utf-8"
    )
    with pytest.raises(SuiteError, match="a.yaml"):
        load_suite(tmp_path)


# ---------------- 默认题库自检 ----------------

DEFAULT = load_suite(BUILTIN_DIR / "default", builtin=True)
CODE_ITEMS = DEFAULT.items.get("code", [])


def test_default_suite_has_code_items_of_every_type():
    assert len(CODE_ITEMS) >= 10
    assert {i.data["type"] for i in CODE_ITEMS} == set(TYPES)
    assert {i.data["difficulty"] for i in CODE_ITEMS} == {"easy", "medium", "hard"}


@pytest.mark.parametrize("item", CODE_ITEMS, ids=lambda i: i.probe_id)
def test_default_code_solution_passes_hidden_tests(item):
    result = self_check(item)
    assert result is not None, "默认题库的每道代码题都要有参考答案"
    assert result.all_passed, (result.failures, result.error)


@pytest.mark.parametrize("item", CODE_ITEMS, ids=lambda i: i.probe_id)
def test_default_code_tests_reject_empty_solution(item):
    """隐藏测试不能被一个什么都不做的实现蒙混过去。"""
    entry = item.data.get("entry")
    stub = f"def {entry}(*args, **kwargs):\n    return None\n" if entry else "pass\n"
    result = get_executor().run(stub, list(item.data["tests"]), setup=item.data.get("setup") or "")
    assert not result.all_passed


def test_self_check_without_solution():
    assert self_check(ProbeItem("code/x", "code", {"prompt": "p", "tests": ["pass"]})) is None


def test_quick_and_full_tiers_include_code():
    quick = [(i, n) for i, n in DEFAULT.select("quick") if i.category == "code"]
    full = [(i, n) for i, n in DEFAULT.select("full") if i.category == "code"]
    assert len(quick) == 5 and all(n == 2 for _, n in quick)
    # 快速档按题型轮流抽，5 道题是 5 种不同的题型
    assert len({i.data["type"] for i, _ in quick}) == 5
    assert len(full) == len(CODE_ITEMS) and all(n == 4 for _, n in full)


# ---------------- 按比例给分、按标签选题 ----------------

PARTIAL = ProbeItem(
    "code/add-partial",
    "code",
    {
        **ITEM.data,
        "id": "add-partial",
        "scoring": "partial",
        "tests": [
            "assert add(1, 2) == 3",
            "assert add(-1, 1) == 0",
            "assert add(-2, -2) == -4",
            "assert add(0, 0) == 0",
        ],
    },
)


def test_partial_scoring_uses_pass_ratio():
    score, grade = probe.grade(PARTIAL, answer("```python\n" + BAD + "```"))
    assert score == 0.5 and grade["scoring"] == "partial"
    assert grade["passed"] == 2 and grade["total"] == 4
    score, _ = probe.grade(ITEM, answer("```python\n" + BAD + "```"))
    assert score == 0.0


GROUPED = ProbeItem(
    "code/add-groups",
    "code",
    {
        **PARTIAL.data,
        "id": "add-groups",
        "scoring": "groups",
        "groups": ["基本", "负数", "负零", "基本"],
    },
)


def test_group_scoring_needs_whole_group():
    # BAD 错了第 2、3 条：「基本」组整组通过，「负数」「负零」组各错一条，得 1 / 3
    score, grade = probe.grade(GROUPED, answer("```python\n" + BAD + "```"))
    assert score == round(1 / 3, 4) and grade["scoring"] == "groups"
    assert grade["passed"] == 2 and grade["total"] == 4
    assert [(g["name"], g["passed"], g["total"], g["ok"]) for g in grade["groups"]] == [
        ("基本", 2, 2, True),
        ("负数", 0, 1, False),
        ("负零", 0, 1, False),
    ]
    score, grade = probe.grade(GROUPED, answer("```python\n" + GOOD + "```"))
    assert score == 1.0 and all(g["ok"] for g in grade["groups"])
    # 代码跑不起来时每组都不通过
    score, grade = probe.grade(GROUPED, answer("```python\ndef add(a, b):\n    return (\n```"))
    assert score == 0.0 and not any(g["ok"] for g in grade["groups"])


@pytest.mark.parametrize(
    "groups, scoring",
    [
        (["a", "b"], "groups"),
        (None, "groups"),
        (["a", "a", "b", ""], "groups"),
        (["a"] * 4, "partial"),
    ],
)
def test_group_scoring_validates_groups(groups, scoring):
    data = {**PARTIAL.data, "scoring": scoring}
    if groups is not None:
        data["groups"] = groups
    with pytest.raises(ValueError, match="groups"):
        validate_item(ProbeItem("code/x", "code", data))


def test_group_scoring_reruns_after_timeout(monkeypatch):
    from app.textbench.executor.subprocess import SubprocessExecutor
    from app.textbench.probes import code as code_module

    monkeypatch.setattr(code_module, "get_executor", lambda: SubprocessExecutor(timeout_s=2))
    slow = "def add(a, b):\n    while a == 0 and b == 0:\n        pass\n    return a + b\n"
    score, grade = probe.grade(GROUPED, answer("```python\n" + slow + "```"))
    # 第 4 条（「基本」组）超时，其他组都过
    assert score == round(2 / 3, 4) and grade["groups"][0]["ok"] is False


def test_partial_scoring_reruns_tests_one_by_one_after_timeout(monkeypatch):
    from app.textbench.executor.subprocess import SubprocessExecutor
    from app.textbench.probes import code as code_module

    monkeypatch.setattr(code_module, "get_executor", lambda: SubprocessExecutor(timeout_s=2))
    slow = "def add(a, b):\n    while a == 0 and b == 0:\n        pass\n    return a + b\n"
    score, grade = probe.grade(PARTIAL, answer("```python\n" + slow + "```"))
    assert score == 0.75 and grade["status"] == "ok"
    assert "逐条重跑" in grade["error"] and grade["failures"][0]["index"] == 3
    # 全对才得分的题不重跑，超时就是 0 分
    plain = ProbeItem("code/x", "code", {**PARTIAL.data, "scoring": "all"})
    score, grade = probe.grade(plain, answer("```python\n" + slow + "```"))
    assert score == 0.0 and grade["status"] == "timeout"


def test_tier_selects_code_items_by_tag(tmp_path):
    (tmp_path / "suite.yaml").write_text(
        "tiers:\n"
        "  quick:\n    categories:\n      code: {tags: [quick], samples: 1}\n"
        "  full:\n    categories:\n      code: {tags: [big, puzzle], count: 1, samples: 1}\n",
        encoding="utf-8",
    )
    (tmp_path / "code").mkdir()
    body = "    prompt: p\n    tests: ['assert True']\n"
    (tmp_path / "code" / "a.yaml").write_text(
        "items:\n"
        f"  - id: a\n    tags: [quick]\n{body}"
        f"  - id: b\n    tags: [big]\n{body}"
        f"  - id: c\n    tags: [puzzle, quick]\n{body}"
        f"  - id: d\n{body}",
        encoding="utf-8",
    )
    suite = load_suite(tmp_path)
    assert [i.probe_id for i, _ in suite.select("quick")] == ["code/a", "code/c"]
    assert [i.probe_id for i, _ in suite.select("full")] == ["code/b"]
    # 校准档跟着完整档的标签走，而且不受完整档 count 限制
    assert [i.probe_id for i, _ in suite.select("calibrate")] == ["code/b", "code/c"]


def test_calibrate_tier_runs_all_code_without_full_tags(tmp_path):
    (tmp_path / "suite.yaml").write_text(
        "tiers:\n  full:\n    categories:\n      code: {count: 1, samples: 1}\n", encoding="utf-8"
    )
    (tmp_path / "code").mkdir()
    body = "    prompt: p\n    tests: ['assert True']\n"
    (tmp_path / "code" / "a.yaml").write_text(
        f"items:\n  - id: a\n{body}  - id: b\n    tags: [big]\n{body}", encoding="utf-8"
    )
    suite = load_suite(tmp_path)
    assert [i.probe_id for i, _ in suite.select("calibrate")] == ["code/a", "code/b"]


def test_tier_tags_must_be_strings(tmp_path):
    (tmp_path / "suite.yaml").write_text(
        "tiers:\n  quick:\n    categories:\n      code: {tags: [], samples: 1}\n", encoding="utf-8"
    )
    with pytest.raises(SuiteError, match="tags"):
        load_suite(tmp_path)


# ---------------- 报告汇总 ----------------


def test_summarize_scores_by_item_type_and_difficulty():
    spec = {"type": "spec", "difficulty": "easy", "status": "ok"}
    algo = {"type": "algo", "difficulty": "hard", "status": "ok"}
    rows = [
        ("code/a", 1.0, spec),
        ("code/a", 0.0, {**spec, "status": "timeout"}),
        ("code/b", 1.0, algo),
        ("code/b", 1.0, {**algo, "truncated": True}),
        ("code/c", None, None),
    ]
    summary = summarize(rows)
    assert summary["score"] == 75.0  # (0.5 + 1.0) / 2
    assert summary["items_graded"] == 2 and summary["items_total"] == 3
    assert summary["by_type"] == {"spec": 50.0, "algo": 100.0}
    assert summary["by_difficulty"] == {"easy": 50.0, "hard": 100.0}
    assert summary["statuses"]["timeout"] == 1 and summary["statuses"]["ok"] == 3
    assert summary["truncated"] == 1
    c = next(i for i in summary["items"] if i["probe_id"] == "code/c")
    assert c["rate"] is None and c["samples"] == 0


def test_summarize_empty():
    assert summarize([])["score"] is None
