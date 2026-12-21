"""竞赛题探针：单独成类别、输出上限比代码题高、题目格式检查。"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from app.textbench import stats
from app.textbench.probes import VALIDATORS, get_probe
from app.textbench.probes.code import CODE_REASONING_MAX_TOKENS
from app.textbench.probes.contest import (
    CONTEST_MAX_TOKENS,
    CONTEST_REASONING_MAX_TOKENS,
    ContestProbe,
    validate_item,
)
from app.textbench.suite import BUILTIN_DIR, ProbeItem, load_suite


@dataclass
class FakeModel:
    upstream_model: str = "vendor/chat-model"
    supports_tools: bool = True
    supports_reasoning: bool = True
    context_window: int | None = None


DEFAULT = load_suite(BUILTIN_DIR / "default", builtin=True)
ITEMS = DEFAULT.items["contest"]


def test_registered_as_own_category():
    assert isinstance(get_probe("contest"), ContestProbe)
    assert VALIDATORS["contest"] is validate_item
    assert ITEMS and all(i.category == "contest" for i in ITEMS)


def test_output_budget_is_larger_than_code():
    item = ITEMS[0]
    request = get_probe("contest").build(item, FakeModel())
    assert request is not None
    # 难题常常想 4 万 token 以上，竞赛题的上限是代码题的两倍
    assert request.max_tokens == CONTEST_REASONING_MAX_TOKENS == 131072 > CODE_REASONING_MAX_TOKENS
    plain = get_probe("contest").build(item, FakeModel(supports_reasoning=False))
    assert plain is not None and plain.max_tokens == CONTEST_MAX_TOKENS
    assert "只返回一个 ```python 代码块" in request.messages[0].content


def test_validate_type():
    base = {"prompt": "p", "tests": ["assert True"], "type": "contest"}
    validate_item(ProbeItem("contest/a", "contest", base))
    validate_item(ProbeItem("contest/a", "contest", {**base, "type": None}))
    with pytest.raises(ValueError, match="contest"):
        validate_item(ProbeItem("contest/a", "contest", {**base, "type": "spec"}))
    with pytest.raises(ValueError, match="tests"):
        validate_item(ProbeItem("contest/a", "contest", {**base, "tests": []}))


def test_default_contest_solution_passes_and_empty_fails():
    probe = get_probe("contest")
    for item in ITEMS:
        assert probe.grade(item, _answer(item.data["solution"]))[0] == 1.0
        assert (
            probe.grade(item, _answer(f"def {item.data['entry']}(*a, **k):\n    return None\n"))[0]
            == 0.0
        )


def test_contest_has_weight_in_composite():
    assert stats.WEIGHTS["contest"] == pytest.approx(0.2)


def _answer(code: str):
    from app.textbench.adapters.base import ChatResult

    return ChatResult(content=f"```python\n{code}```", finish_reason="stop")
