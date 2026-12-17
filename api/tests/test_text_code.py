"""代码题探针：代码提取、建请求、沙箱判分、题目格式检查。"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from app.textbench.adapters.base import ChatResult
from app.textbench.probes import get_probe
from app.textbench.probes.code import CODE_MAX_TOKENS, CodeProbe, extract_code, validate_item
from app.textbench.suite import ProbeItem, SuiteError, load_suite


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
    assert request.max_tokens == CODE_MAX_TOKENS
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
