"""工具调用探针：参数核对、Schema 检查、判分、多轮回填、默认题库自检。"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.textbench.adapters.base import ChatResult, ToolCall
from app.textbench.probes.tools import (
    ToolsProbe,
    ideal_results,
    match_args,
    match_value,
    schema_errors,
    self_check,
    summarize,
    validate_item,
)
from app.textbench.suite import ProbeItem, get_suite

PROBE = ToolsProbe()
MODEL = SimpleNamespace(
    upstream_model="m", supports_tools=True, supports_reasoning=False, context_window=None
)


def call(name: str, args: dict | None = None, raw: str | None = None, cid: str = "c1") -> ToolCall:
    """raw 给了而 args 没给，表示参数不是合法 JSON。"""
    if raw is None:
        return ToolCall(
            name=name, arguments=args or {}, raw_arguments=json.dumps(args or {}), id=cid
        )
    return ToolCall(name=name, arguments=args, raw_arguments=raw, id=cid)


def turn(*calls: ToolCall, content: str = "") -> ChatResult:
    return ChatResult(content=content, tool_calls=list(calls), finish_reason="tool_calls")


def answer(text: str) -> ChatResult:
    return ChatResult(content=text, finish_reason="stop")


def item(data: dict) -> ProbeItem:
    base = {
        "prompt": "p",
        "tools": [
            {
                "name": "get_weather",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "city": {"type": "string"},
                        "unit": {"type": "string", "enum": ["celsius", "fahrenheit"]},
                    },
                    "required": ["city"],
                    "additionalProperties": False,
                },
            },
            {
                "name": "search",
                "parameters": {"type": "object", "properties": {"q": {"type": "string"}}},
            },
        ],
    }
    return ProbeItem(probe_id="tools/x", category="tools", data={**base, **data})


SINGLE = item(
    {
        "type": "single",
        "turns": [
            {"calls": [{"tool": "get_weather", "args": {"city": {"any": ["杭州", "Hangzhou"]}}}]}
        ],
    }
)


# ---------------- 核对规则 ----------------


@pytest.mark.parametrize(
    ("actual", "expected", "ok"),
    [
        ("Hangzhou ", "hangzhou", True),
        ("上海", {"any": ["杭州", "Hangzhou"]}, False),
        ("parse_config(", {"contains": "parse_config"}, True),
        (3, {"range": [1, 4]}, True),
        (5, {"range": [1, 4]}, False),
        (2.0, 2, True),
        (True, 1, False),
        (["frontend", "bug"], {"items": ["bug", "frontend"]}, True),
        (["bug"], {"items": ["bug", "frontend"]}, False),
        ({"email": "a@x", "extra": 1}, {"email": "a@x"}, True),
        ([1, 2], [1, 2], True),
    ],
)
def test_match_value(actual, expected, ok):
    assert match_value(actual, expected) is ok


def test_match_args_absent():
    assert match_args({"a": 1}, {"due": {"absent": True}}) == []
    assert match_args({"due": "x"}, {"due": {"absent": True}}) == ["due"]
    assert match_args({}, {"opt": {"any": [False, {"absent": True}]}}) == []
    assert match_args({"opt": True}, {"opt": {"any": [False, {"absent": True}]}}) == ["opt"]
    assert match_args({}, {"city": "x"}) == ["city"]


def test_schema_errors():
    schema = SINGLE.data["tools"][0]["parameters"]
    assert schema_errors({"city": "x", "unit": "celsius"}, schema) == []
    assert set(schema_errors({"unit": "kelvin", "extra": 1}, schema)) == {
        "$.unit 不在可选值里",
        "$.city 缺失",
        "$.extra 不在定义里",
    }
    assert schema_errors({"n": 1.0}, {"properties": {"n": {"type": "integer"}}}) == []
    assert schema_errors({"n": "1"}, {"properties": {"n": {"type": "integer"}}}) == [
        "$.n 应为 integer"
    ]
    assert schema_errors([1, "a"], {"type": "array", "items": {"type": "number"}}) == [
        "$[1] 应为 number"
    ]


# ---------------- 判分 ----------------


def test_build_skips_models_without_tools():
    assert PROBE.build(SINGLE, MODEL).tools[0].name == "get_weather"
    no_tools = SimpleNamespace(**{**vars(MODEL), "supports_tools": False})
    assert PROBE.build(SINGLE, no_tools) is None


def test_single_pass():
    score, grade = PROBE.grade(
        SINGLE, turn(call("get_weather", {"city": "杭州", "unit": "celsius"}))
    )
    assert score == 1.0
    assert grade["errors"] == []
    assert grade["checks"] == {"format": True, "tool": True, "schema": True, "args": True}


@pytest.mark.parametrize(
    ("result", "failed", "message"),
    [
        (answer("杭州 20 度"), "format", "没有调用工具"),
        (turn(call("search", {"q": "杭州天气"})), "tool", "没有调用 get_weather"),
        (turn(call("get_weather", None, raw='{"city": 杭州')), "format", "不是合法 JSON"),
        (turn(call("get_weather", {"city": "上海"})), "args", "参数值不对 get_weather：city"),
        (turn(call("get_weather", {"city": "杭州", "unit": "K"})), "schema", "不符合参数定义"),
        (
            turn(call("get_weather", {"city": "杭州"}), call("search", {"q": "x"}, cid="c2")),
            "tool",
            "多余的调用：search",
        ),
    ],
)
def test_single_failures(result, failed, message):
    score, grade = PROBE.grade(SINGLE, result)
    assert score == 0.0
    assert grade["checks"][failed] is False
    assert any(message in e for e in grade["errors"]), grade["errors"]


def test_parallel_order_insensitive():
    data = item(
        {
            "type": "parallel",
            "turns": [
                {
                    "calls": [
                        {"tool": "get_weather", "args": {"city": "a"}},
                        {"tool": "get_weather", "args": {"city": "b"}},
                    ]
                }
            ],
        }
    )
    both = turn(
        call("get_weather", {"city": "b"}, cid="1"), call("get_weather", {"city": "a"}, cid="2")
    )
    assert PROBE.grade(data, both)[0] == 1.0
    one = turn(call("get_weather", {"city": "a"}))
    score, grade = PROBE.grade(data, one)
    assert score == 0.0 and "没有调用 get_weather" in grade["errors"][0]


def test_no_tool():
    data = item({"type": "no_tool", "answer": {"any": ["幂等"]}})
    assert PROBE.grade(data, answer("幂等就是多次执行结果相同"))[0] == 1.0
    score, grade = PROBE.grade(data, turn(call("search", {"q": "幂等"})))
    assert score == 0.0
    assert grade["checks"]["no_call"] is False


MULTI = item(
    {
        "type": "multi_turn",
        "turns": [
            {"calls": [{"tool": "search", "args": {"q": "A1"}}], "results": [{"carrier": "SF"}]},
            {"calls": [{"tool": "get_weather", "args": {"city": "SF"}}], "results": ["晴 20 度"]},
        ],
        "answer": {"contains": ["20"]},
    }
)


def test_follow_up_appends_tool_results():
    request = PROBE.build(MULTI, MODEL)
    first = turn(call("search", {"q": "A1"}, cid="abc"))
    nxt = PROBE.follow_up(MULTI, request, [first])
    assert [m.role for m in nxt.messages] == ["user", "assistant", "tool"]
    assert nxt.messages[1].tool_calls[0].id == "abc"
    assert nxt.messages[2].tool_call_id == "abc"
    assert json.loads(nxt.messages[2].content) == {"carrier": "SF"}
    second = turn(call("get_weather", {"city": "SF"}, cid="d"))
    final = PROBE.follow_up(MULTI, nxt, [first, second])
    assert final.messages[-1].content == "晴 20 度"
    # 最终回答之后不再继续
    assert PROBE.follow_up(MULTI, final, [first, second, answer("20 度")]) is None


def test_follow_up_stops_after_wrong_call():
    request = PROBE.build(MULTI, MODEL)
    assert PROBE.follow_up(MULTI, request, [turn(call("search", {"q": "B2"}))]) is None


def test_follow_up_fills_missing_call_ids():
    request = PROBE.build(MULTI, MODEL)
    nxt = PROBE.follow_up(MULTI, request, [turn(call("search", {"q": "A1"}, cid=""))])
    assert nxt.messages[2].tool_call_id == nxt.messages[1].tool_calls[0].id != ""


def test_multi_turn_grading():
    first = turn(call("search", {"q": "A1"}))
    second = turn(call("get_weather", {"city": "SF"}))
    score, grade = PROBE.grade_turns(MULTI, [first, second, answer("现在 20 度")])
    assert score == 1.0 and grade["turns"] == 3
    score, grade = PROBE.grade_turns(MULTI, [first, second, answer("不知道")])
    assert score == 0.0 and grade["checks"]["answer"] is False
    score, grade = PROBE.grade_turns(MULTI, [first, turn(call("get_weather", {"city": "LA"}))])
    assert score == 0.0 and grade["errors"][0].startswith("第 2 轮")
    score, grade = PROBE.grade_turns(MULTI, [first])
    assert score == 0.0
    # 该回答时又调用工具：就算同时写了正确的回答也判错
    extra = ChatResult(
        content="现在 20 度", tool_calls=[call("search", {"q": "A1"})], finish_reason="tool_calls"
    )
    score, grade = PROBE.grade_turns(MULTI, [first, second, extra])
    assert score == 0.0 and grade["checks"]["tool"] is False
    assert grade["checks"]["answer"] is True and "又调用了 search" in grade["errors"][0]


def test_validate_item_errors():
    with pytest.raises(ValueError, match="type"):
        validate_item(item({"type": "x"}))
    with pytest.raises(ValueError, match="未定义的工具"):
        validate_item(item({"type": "single", "turns": [{"calls": [{"tool": "nope"}]}]}))
    with pytest.raises(ValueError, match="一一对应"):
        validate_item(
            MULTI.__class__(
                MULTI.probe_id,
                "tools",
                {
                    **MULTI.data,
                    "turns": [{"calls": [{"tool": "search"}]}, {"calls": [{"tool": "search"}]}],
                },
            )
        )
    with pytest.raises(ValueError, match="不应写 turns"):
        validate_item(item({"type": "no_tool", "turns": [{"calls": [{"tool": "search"}]}]}))


# ---------------- 默认题库 ----------------


def test_default_suite_tools_self_check():
    items = get_suite("default").items["tools"]
    assert {i.data["type"] for i in items} == {
        "single",
        "choose",
        "args",
        "parallel",
        "multi_turn",
        "no_tool",
    }
    for entry in items:
        assert self_check(entry) == [], entry.probe_id


def test_default_suite_lazy_answers_fail():
    """什么工具都不调、只回一句话的模型，除了不该调用工具的题，都不能得分。"""
    for entry in get_suite("default").items["tools"]:
        score, _ = PROBE.grade_turns(entry, [answer("好的")])
        if entry.data["type"] != "no_tool":
            assert score == 0.0, entry.probe_id


def test_ideal_results_shape():
    entry = next(
        i for i in get_suite("default").items["tools"] if i.probe_id == "tools/track-order"
    )
    results = ideal_results(entry)
    assert len(results) == 3
    assert results[1].tool_calls[0].arguments == {"carrier": "SF", "tracking_no": "SF20481733"}


def test_summarize():
    rows = [
        ("tools/a", 1.0, {"type": "single", "checks": {"tool": True}}),
        ("tools/a", 0.0, {"type": "single", "checks": {"tool": False}}),
        ("tools/b", 1.0, {"type": "no_tool", "checks": {"no_call": True}}),
        ("tools/c", None, None),
    ]
    data = summarize(rows)
    assert data["score"] == 75.0
    assert data["by_type"] == {"single": 50.0, "no_tool": 100.0}
    assert data["failed_checks"] == {"tool": 1}
    assert data["items_graded"] == 2 and data["items_total"] == 3
