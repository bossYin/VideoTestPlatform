"""工具调用探针（docs/11 · 11.5 第 3 类）：agent 场景下调对工具、传对参数、用好工具结果。

题目格式（suites/<题库>/tools.yaml）：
    id          题目 ID
    type        single（单个工具）/ choose（多个工具里选对）/ args（复杂参数）
                / parallel（一轮里调多个）/ multi_turn（拿到结果后继续）/ no_tool（不该调用）
    system      系统提示词（可选）
    prompt      用户的话
    tools       工具定义列表：name、description、parameters（JSON Schema）
    turns       预期的调用，每一轮一项（no_tool 题不写）：
                  calls   这一轮应该出现的调用 [{tool, args}]，顺序不限
                  results 每个调用回填的工具结果（和 calls 一一对应；最后一轮可以不写）
                args 里只写要核对的参数，写法见 match_value
    answer      最终回答的要求（可选）：contains（都要出现）/ any（出现一个即可）/ not（不能出现）
                写了 answer 的题，最后一轮之后只能回答，再调用任何工具都判错

判分：每道题 0 或 1。所有检查都通过才算做对，grade_json 里记下每一项检查的结果。

场景题（type: scenario）不按剧本逐轮比对，而是模拟一个环境，让模型自己决定调什么、按什么顺序调：
    responses   每个工具的返回：{工具名: [{when: 参数核对写法, result: 返回值}, ...]}
                按顺序找第一条 when 符合的（不写 when 表示兜底）；都不符合时返回「没有找到」。
                调了不存在的工具、参数不是合法 JSON 或不符合定义时，返回对应的错误，模型可以改了再调。
    max_steps   最多请求模型几次（默认 10，上限 16）；模型不再调用工具、直接回答时结束
    checks      检查点列表，每项有 name，再写下面一种：
                  called      {tool, args, after, times}：调用过符合的（after 也是 {tool, args}：要在它之后的轮次；
                              times：符合的调用恰好这么多次）
                  not_called  {tool, args}：没有调用过符合的（不写 args 表示这个工具一次都不能调）
                  answer      最终回答的要求，写法同上
    solution    参考做法（可选，只用来自检）：{steps: [[{tool, args}, ...], ...], answer: "最终回答"}
场景题自动多一个检查点「调用都符合工具定义」。得分 = 通过的检查点 / 检查点总数；
一个 called 检查点都没通过时，not_called 和「调用都符合工具定义」也不给分（什么都不做不能白拿分）。
"""

from __future__ import annotations

import json
import math
from dataclasses import replace
from typing import Any

from ..adapters.base import ChatRequest, ChatResult, Message, Tool, ToolCall
from ..suite import ProbeItem
from .base import ModelInfo, output_budget

CATEGORY = "tools"
TYPES = ("single", "choose", "args", "parallel", "multi_turn", "no_tool", "scenario")
TOOLS_MAX_TOKENS = 4096
# 多轮题最多来回几次，防止模型一直调用工具
MAX_TURNS = 4
CHECKS = ("format", "tool", "schema", "args", "no_call", "answer")
# 场景题：默认和最多请求模型几次
SCENARIO_STEPS = 10
SCENARIO_MAX_STEPS = 16
SCENARIO_KINDS = ("called", "not_called", "answer")
VALID_CALLS = "调用都符合工具定义"
NOT_FOUND = {"error": "没有找到符合条件的数据"}


# ---------------- 参数核对 ----------------


def _norm(value: Any) -> Any:
    if isinstance(value, str):
        return " ".join(value.split()).casefold()
    return value


def match_value(actual: Any, expected: Any) -> bool:
    """核对一个参数值。expected 的写法：

    普通值            相等即可；字符串不区分大小写、忽略多余空白；数字 1 和 1.0 视为相等
    {any: [...]}      等于其中任意一个
    {contains: "x"}   字符串里包含 x（不区分大小写）
    {range: [a, b]}   数字在 a 到 b 之间（含端点）
    {items: [...]}    列表，元素逐个核对，顺序不限
    {absent: true}    不应该传这个参数（在 match_args 里处理）
    嵌套的 dict       逐个键核对
    """
    if isinstance(expected, dict) and len(expected) == 1:
        ((key, spec),) = expected.items()
        if key == "any":
            return any(match_value(actual, option) for option in spec)
        if key == "contains":
            return isinstance(actual, str) and _norm(str(spec)) in _norm(actual)
        if key == "range":
            return (
                isinstance(actual, (int, float))
                and not isinstance(actual, bool)
                and spec[0] <= actual <= spec[1]
            )
        if key == "items":
            if not isinstance(actual, list) or len(actual) != len(spec):
                return False
            remaining = list(actual)
            for want in spec:
                hit = next((i for i, got in enumerate(remaining) if match_value(got, want)), None)
                if hit is None:
                    return False
                remaining.pop(hit)
            return True
    if isinstance(expected, dict):
        return isinstance(actual, dict) and match_args(actual, expected) == []
    if isinstance(expected, bool) or isinstance(actual, bool):
        return actual is expected
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        return math.isclose(actual, expected, rel_tol=1e-9, abs_tol=1e-9)
    if isinstance(expected, list):
        return (
            isinstance(actual, list)
            and len(actual) == len(expected)
            and all(match_value(a, e) for a, e in zip(actual, expected, strict=True))
        )
    return _norm(actual) == _norm(expected)


def match_args(actual: dict[str, Any], expected: dict[str, Any]) -> list[str]:
    """返回不符合预期的参数名列表。"""
    wrong = []
    for key, want in expected.items():
        if isinstance(want, dict) and want.get("absent"):
            if key in actual:
                wrong.append(key)
            continue
        if key not in actual:
            if not _allows_absent(want):
                wrong.append(key)
        elif not match_value(actual[key], want):
            wrong.append(key)
    return wrong


def _allows_absent(want: Any) -> bool:
    """{any: [false, {absent: true}]} 这种写法：不传也算对。"""
    return isinstance(want, dict) and any(
        isinstance(o, dict) and o.get("absent") for o in want.get("any") or []
    )


# ---------------- JSON Schema（只实现工具定义里常用的部分） ----------------

_TYPES: dict[str, Any] = {
    "object": dict,
    "array": list,
    "string": str,
    "boolean": bool,
    "null": type(None),
}


def schema_errors(value: Any, schema: dict[str, Any], path: str = "$") -> list[str]:
    """支持 type、properties、required、additionalProperties: false、enum、items、minimum、maximum。"""
    errors: list[str] = []
    kind = schema.get("type")
    kinds = kind if isinstance(kind, list) else [kind] if kind else []
    if kinds and not any(_is_type(value, k) for k in kinds):
        return [f"{path} 应为 {'/'.join(kinds)}"]
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path} 不在可选值里")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path} 小于 {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path} 大于 {schema['maximum']}")
    if isinstance(value, dict):
        props = schema.get("properties") or {}
        for key in schema.get("required") or []:
            if key not in value:
                errors.append(f"{path}.{key} 缺失")
        for key, sub in value.items():
            if key in props:
                errors.extend(schema_errors(sub, props[key], f"{path}.{key}"))
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}.{key} 不在定义里")
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        for i, sub in enumerate(value):
            errors.extend(schema_errors(sub, schema["items"], f"{path}[{i}]"))
    return errors


def _is_type(value: Any, kind: str) -> bool:
    if kind == "integer":
        return (
            isinstance(value, int)
            and not isinstance(value, bool)
            or (isinstance(value, float) and value.is_integer())
        )
    if kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    expected = _TYPES.get(kind)
    return expected is None or isinstance(value, expected)


# ---------------- 题目 ----------------


def validate_item(item: ProbeItem) -> None:
    data = item.data
    pid = item.probe_id
    if not str(data.get("prompt") or "").strip():
        raise ValueError(f"{pid} 缺少 prompt")
    if data.get("type") not in TYPES:
        raise ValueError(f"{pid} 的 type 应为 {' / '.join(TYPES)}")
    tools = data.get("tools")
    if not isinstance(tools, list) or not tools:
        raise ValueError(f"{pid} 缺少 tools")
    names = set()
    for tool in tools:
        if not isinstance(tool, dict) or not tool.get("name"):
            raise ValueError(f"{pid} 的工具定义缺少 name")
        if not isinstance(tool.get("parameters", {}), dict):
            raise ValueError(f"{pid} 的工具 {tool['name']} 的 parameters 应为 JSON Schema")
        names.add(tool["name"])
    if data["type"] == "scenario":
        _validate_scenario(pid, data, names)
        return
    turns = data.get("turns") or []
    if data["type"] == "no_tool":
        if turns:
            raise ValueError(f"{pid} 是 no_tool 题，不应写 turns")
        return
    if not isinstance(turns, list) or not turns:
        raise ValueError(f"{pid} 缺少 turns")
    if len(turns) > MAX_TURNS:
        raise ValueError(f"{pid} 的 turns 最多 {MAX_TURNS} 轮")
    for index, turn in enumerate(turns):
        calls = turn.get("calls") if isinstance(turn, dict) else None
        if not isinstance(calls, list) or not calls:
            raise ValueError(f"{pid} 第 {index + 1} 轮缺少 calls")
        for call in calls:
            if call.get("tool") not in names:
                raise ValueError(f"{pid} 第 {index + 1} 轮调用了未定义的工具 {call.get('tool')}")
        results = turn.get("results")
        last = index == len(turns) - 1
        if not last and (not isinstance(results, list) or len(results) != len(calls)):
            raise ValueError(f"{pid} 第 {index + 1} 轮的 results 要和 calls 一一对应")
    if data.get("answer") is not None and not isinstance(data.get("answer"), dict):
        raise ValueError(f"{pid} 的 answer 格式错误")


def _validate_scenario(pid: str, data: dict[str, Any], names: set[str]) -> None:
    if data.get("turns"):
        raise ValueError(f"{pid} 是场景题，不写 turns，用 responses 和 checks")
    steps = data.get("max_steps", SCENARIO_STEPS)
    if not isinstance(steps, int) or not 1 <= steps <= SCENARIO_MAX_STEPS:
        raise ValueError(f"{pid} 的 max_steps 应为 1 到 {SCENARIO_MAX_STEPS}")
    responses = data.get("responses") or {}
    if not isinstance(responses, dict):
        raise ValueError(f"{pid} 的 responses 应为 {{工具名: [...]}}")
    for tool, entries in responses.items():
        if tool not in names:
            raise ValueError(f"{pid} 的 responses 里有未定义的工具 {tool}")
        if not isinstance(entries, list) or not all(
            isinstance(e, dict) and "result" in e for e in entries
        ):
            raise ValueError(f"{pid} 的 responses.{tool} 应为 [{{when, result}}, ...]")
    checks = data.get("checks")
    if not isinstance(checks, list) or not checks:
        raise ValueError(f"{pid} 缺少 checks")
    seen: set[str] = set()
    for check in checks:
        name = check.get("name") if isinstance(check, dict) else None
        if not name or name in seen or name == VALID_CALLS:
            raise ValueError(f"{pid} 的检查点缺少 name 或重名：{name}")
        seen.add(name)
        kinds = [k for k in SCENARIO_KINDS if k in check]
        if len(kinds) != 1:
            raise ValueError(f"{pid} 的检查点「{name}」要写 called / not_called / answer 中的一种")
        spec = check[kinds[0]]
        if not isinstance(spec, dict):
            raise ValueError(f"{pid} 的检查点「{name}」格式错误")
        if "times" in spec and (not isinstance(spec["times"], int) or spec["times"] < 1):
            raise ValueError(f"{pid} 的检查点「{name}」的 times 应为正整数")
        if kinds[0] != "answer":
            for part in (spec, spec.get("after")):
                if part is not None and part.get("tool") not in names:
                    raise ValueError(f"{pid} 的检查点「{name}」用了未定义的工具 {part.get('tool')}")


def _tools(item: ProbeItem) -> list[Tool]:
    return [
        Tool(
            name=str(t["name"]),
            description=str(t.get("description") or ""),
            parameters=t.get("parameters") or {"type": "object", "properties": {}},
        )
        for t in item.data["tools"]
    ]


def _schemas(item: ProbeItem) -> dict[str, dict[str, Any]]:
    return {t["name"]: t.get("parameters") or {} for t in item.data["tools"]}


def _result_text(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _pair_calls(
    actual: list[ToolCall], expected: list[dict[str, Any]]
) -> list[tuple[dict[str, Any], ToolCall | None]]:
    """把实际调用和预期调用配对：先按工具名，同名多个时优先参数完全符合的。"""
    remaining = list(actual)
    pairs: list[tuple[dict[str, Any], ToolCall | None]] = []
    for want in expected:
        same = [c for c in remaining if c.name == want["tool"]]
        best = next(
            (
                c
                for c in same
                if c.arguments is not None and not match_args(c.arguments, want.get("args") or {})
            ),
            same[0] if same else None,
        )
        if best is not None:
            remaining.remove(best)
        pairs.append((want, best))
    return pairs


def check_turn(item: ProbeItem, turn: dict[str, Any], result: ChatResult) -> dict[str, Any]:
    """检查一轮的调用。返回 {ok, checks, errors, calls}。"""
    schemas = _schemas(item)
    calls = result.tool_calls
    checks: dict[str, bool] = {}
    errors: list[str] = []
    expected = turn["calls"]
    if not calls:
        checks["format"] = False
        errors.append("没有调用工具")
        return {"ok": False, "checks": checks, "errors": errors}
    bad_json = [c.name for c in calls if c.arguments is None]
    checks["format"] = not bad_json
    if bad_json:
        errors.append(f"参数不是合法 JSON：{', '.join(bad_json)}")

    pairs = _pair_calls(calls, expected)
    missing = [want["tool"] for want, got in pairs if got is None]
    extra = len(calls) - sum(1 for _, got in pairs if got is not None)
    checks["tool"] = not missing and extra == 0
    if missing:
        errors.append(f"没有调用 {', '.join(missing)}")
    if extra:
        names = sorted({c.name for c in calls} - {w["tool"] for w in expected}) or ["重复调用"]
        errors.append(f"多余的调用：{', '.join(names)}")

    schema_bad: list[str] = []
    args_bad: list[str] = []
    for want, got in pairs:
        if got is None or got.arguments is None:
            continue
        problems = schema_errors(got.arguments, schemas.get(got.name) or {})
        if problems:
            schema_bad.append(f"{got.name}：{'；'.join(problems[:3])}")
        wrong = match_args(got.arguments, want.get("args") or {})
        if wrong:
            args_bad.append(f"{got.name}：{', '.join(wrong)}")
    checks["schema"] = not schema_bad
    checks["args"] = not args_bad
    errors.extend(f"不符合参数定义 {s}" for s in schema_bad)
    errors.extend(f"参数值不对 {s}" for s in args_bad)
    return {"ok": all(checks.values()), "checks": checks, "errors": errors}


def check_answer(spec: dict[str, Any] | None, content: str) -> list[str]:
    if not spec:
        return []
    text = _norm(content or "")
    errors = []
    for want in spec.get("contains") or []:
        if _norm(str(want)) not in text:
            errors.append(f"最终回答里没有「{want}」")
    options = spec.get("any") or []
    if options and not any(_norm(str(o)) in text for o in options):
        errors.append(f"最终回答里没有「{' / '.join(map(str, options))}」中的任何一个")
    for bad in spec.get("not") or []:
        if _norm(str(bad)) in text:
            errors.append(f"最终回答里不应出现「{bad}」")
    if not text.strip():
        errors.append("没有最终回答")
    return errors


def _call_json(call: ToolCall) -> dict[str, Any]:
    return {
        "name": call.name,
        "arguments": call.arguments,
        "raw_arguments": call.raw_arguments[:2000],
    }


# ---------------- 场景题 ----------------


def _lookup(item: ProbeItem, call: ToolCall) -> tuple[Any, bool]:
    """返回（结果, 是否来自题目写好的 responses）。"""
    schemas = _schemas(item)
    if call.name not in schemas:
        return {"error": f"没有名为 {call.name} 的工具"}, False
    if call.arguments is None:
        return {"error": "参数不是合法的 JSON"}, False
    problems = schema_errors(call.arguments, schemas[call.name])
    if problems:
        return {"error": f"参数不符合定义：{'；'.join(problems[:3])}"}, False
    for entry in (item.data.get("responses") or {}).get(call.name) or []:
        when = entry.get("when")
        if when is None or not match_args(call.arguments, when):
            return entry["result"], True
    return NOT_FOUND, False


def respond(item: ProbeItem, call: ToolCall) -> Any:
    """场景题：按 responses 给一个调用返回结果。"""
    return _lookup(item, call)[0]


def _matches(call: ToolCall, spec: dict[str, Any]) -> bool:
    return (
        call.name == spec.get("tool")
        and call.arguments is not None
        and not match_args(call.arguments, spec.get("args") or {})
    )


def _steps_of(results: list[ChatResult], spec: dict[str, Any]) -> list[int]:
    return [i for i, r in enumerate(results) for c in r.tool_calls if _matches(c, spec)]


def _scenario_check(check: dict[str, Any], results: list[ChatResult]) -> str | None:
    """返回错误说明，通过时返回 None。"""
    if "answer" in check:
        final = results[-1] if results and not results[-1].tool_calls else None
        if final is None:
            return "没有最终回答"
        problems = check_answer(check["answer"], final.content)
        return "；".join(problems) or None
    if "not_called" in check:
        spec = check["not_called"]
        return f"不应调用 {spec['tool']}" if _steps_of(results, spec) else None
    spec = check["called"]
    steps = _steps_of(results, spec)
    if not steps:
        return f"没有按要求调用 {spec['tool']}"
    times = spec.get("times")
    if times is not None and len(steps) != times:
        return f"{spec['tool']} 应调用 {times} 次，实际 {len(steps)} 次"
    after = spec.get("after")
    if after:
        before = _steps_of(results, after)
        if not before or max(steps) <= min(before):
            return f"{spec['tool']} 要在 {after['tool']} 之后调用"
    return None


def grade_scenario(item: ProbeItem, results: list[ChatResult]) -> tuple[float, dict[str, Any]]:
    schemas = _schemas(item)
    calls = [c for r in results for c in r.tool_calls]
    invalid = [
        c.name
        for c in calls
        if c.name not in schemas
        or c.arguments is None
        or schema_errors(c.arguments, schemas[c.name])
    ]
    checks: dict[str, bool] = {}
    errors: list[str] = []
    for check in item.data["checks"]:
        problem = _scenario_check(check, results)
        checks[check["name"]] = problem is None
        if problem:
            errors.append(f"{check['name']}：{problem}")
    checks[VALID_CALLS] = not invalid
    if invalid:
        errors.append(f"{VALID_CALLS}：{', '.join(dict.fromkeys(invalid))} 的调用不合法")
    # 该做的一件都没做（比如什么工具都不调），「没做不该做的事」和「调用都合法」不给分
    required = [c["name"] for c in item.data["checks"] if "called" in c]
    if required and not any(checks[name] for name in required):
        for check in item.data["checks"]:
            if "not_called" in check:
                checks[check["name"]] = False
        checks[VALID_CALLS] = False
        errors.append("该做的调用一个都没有做，其余检查点不计分")
    if results and results[-1].tool_calls:
        errors.append(f"请求了 {len(results)} 次还在调用工具，没有结束")
    score = sum(checks.values()) / len(checks)
    return round(score, 4), {"checks": checks, "errors": errors}


class ToolsProbe:
    category = CATEGORY

    def build(self, item: ProbeItem, model: ModelInfo) -> ChatRequest | None:
        if not getattr(model, "supports_tools", True):
            return None
        data = item.data
        return ChatRequest(
            model=model.upstream_model,
            system=str(data.get("system") or ""),
            messages=[Message("user", str(data["prompt"]))],
            tools=_tools(item),
            tool_choice="auto",
            max_tokens=output_budget(model, data.get("max_tokens") or TOOLS_MAX_TOKENS),
            temperature=data.get("temperature"),
        )

    def follow_up(
        self, item: ProbeItem, request: ChatRequest, results: list[ChatResult]
    ) -> ChatRequest | None:
        """上一轮调用正确、而且题目还有下一轮时，把工具结果回填给模型，继续对话。"""
        if item.data.get("type") == "scenario":
            return self._scenario_follow_up(item, request, results)
        turns = item.data.get("turns") or []
        index = len(results) - 1
        if index >= len(turns) or index >= MAX_TURNS - 1:
            return None
        turn = turns[index]
        last = results[-1]
        if not check_turn(item, turn, last)["ok"]:
            return None
        answers = turn.get("results")
        needs_more = index + 1 < len(turns) or item.data.get("answer")
        if not answers or not needs_more:
            return None
        messages = list(request.messages)
        calls = [
            ToolCall(
                name=c.name,
                arguments=c.arguments,
                raw_arguments=c.raw_arguments,
                id=c.id or f"call_{index}_{i}",
            )
            for i, c in enumerate(last.tool_calls)
        ]
        messages.append(Message("assistant", last.content, tool_calls=calls))
        for want, got in _pair_calls(calls, turn["calls"]):
            position = turn["calls"].index(want)
            assert got is not None
            messages.append(Message("tool", _result_text(answers[position]), tool_call_id=got.id))
        return ChatRequest(
            model=request.model,
            system=request.system,
            messages=messages,
            tools=request.tools,
            tool_choice=request.tool_choice,
            max_tokens=request.max_tokens,
            temperature=request.temperature,
            reasoning=request.reasoning,
            reasoning_effort=request.reasoning_effort,
            reasoning_budget=request.reasoning_budget,
            extra=request.extra,
        )

    def _scenario_follow_up(
        self, item: ProbeItem, request: ChatRequest, results: list[ChatResult]
    ) -> ChatRequest | None:
        last = results[-1]
        steps = item.data.get("max_steps", SCENARIO_STEPS)
        if not last.tool_calls or len(results) >= steps:
            return None
        index = len(results) - 1
        calls = [
            ToolCall(
                name=c.name,
                arguments=c.arguments,
                raw_arguments=c.raw_arguments,
                id=c.id or f"call_{index}_{i}",
            )
            for i, c in enumerate(last.tool_calls)
        ]
        messages = [*request.messages, Message("assistant", last.content, tool_calls=calls)]
        messages += [
            Message("tool", _result_text(respond(item, c)), tool_call_id=c.id) for c in calls
        ]
        return replace(request, messages=messages)

    def grade(self, item: ProbeItem, result: ChatResult) -> tuple[float | None, dict[str, Any]]:
        return self.grade_turns(item, [result])

    def grade_turns(
        self, item: ProbeItem, results: list[ChatResult]
    ) -> tuple[float | None, dict[str, Any]]:
        data = item.data
        kind = data.get("type")
        grade: dict[str, Any] = {
            "type": kind,
            "turns": len(results),
            "calls": [[_call_json(c) for c in r.tool_calls] for r in results],
            "answer": (results[-1].content or "")[:2000],
            "truncated": any(r.finish_reason == "length" for r in results),
        }
        if kind == "scenario":
            score, extra = grade_scenario(item, results)
            return score, {**grade, **extra}
        checks: dict[str, bool] = {}
        errors: list[str] = []

        if kind == "no_tool":
            called = [c.name for r in results for c in r.tool_calls]
            checks["no_call"] = not called
            if called:
                errors.append(f"不需要工具，却调用了 {', '.join(called)}")
            answer_errors = check_answer(data.get("answer"), results[-1].content)
            checks["answer"] = not answer_errors
            errors.extend(answer_errors)
        else:
            turns = data["turns"]
            for index, turn in enumerate(turns):
                if index >= len(results):
                    errors.append(f"第 {index} 轮之后没有继续")
                    checks["tool"] = False
                    break
                outcome = check_turn(item, turn, results[index])
                for key, ok in outcome["checks"].items():
                    checks[key] = checks.get(key, True) and ok
                prefix = f"第 {index + 1} 轮：" if len(turns) > 1 else ""
                errors.extend(prefix + e for e in outcome["errors"])
                if not outcome["ok"]:
                    break
            else:
                if data.get("answer"):
                    final = results[len(turns)] if len(results) > len(turns) else None
                    if final is None:
                        answer_errors = ["没有拿到最终回答"]
                    else:
                        # 预期的调用都做完了，该回答时再调用工具（哪怕同时写了回答）也算错：
                        # 比如「没过期就不用续费」却去续费了。
                        extra = [c.name for c in final.tool_calls]
                        if extra:
                            checks["tool"] = False
                            errors.append(f"拿到结果后又调用了 {', '.join(extra)}")
                        answer_errors = check_answer(data["answer"], final.content)
                    checks["answer"] = not answer_errors
                    errors.extend(answer_errors)

        grade["checks"] = checks
        grade["errors"] = errors
        ok = bool(checks) and all(checks.values())
        return (1.0 if ok else 0.0), grade


# ---------------- 自检 ----------------


def ideal_value(expected: Any) -> Any:
    """按核对规则造一个「标准答案」参数值，用来自检题目：预期值本身要符合工具定义。"""
    if isinstance(expected, dict) and len(expected) == 1:
        ((key, spec),) = expected.items()
        if key == "any":
            return ideal_value(
                next(o for o in spec if not (isinstance(o, dict) and o.get("absent")))
            )
        if key == "contains":
            return str(spec)
        if key == "range":
            return spec[0]
        if key == "items":
            return [ideal_value(v) for v in spec]
    if isinstance(expected, dict):
        return ideal_args(expected)
    if isinstance(expected, list):
        return [ideal_value(v) for v in expected]
    return expected


def ideal_args(expected: dict[str, Any]) -> dict[str, Any]:
    return {
        key: ideal_value(want)
        for key, want in expected.items()
        if not (isinstance(want, dict) and want.get("absent"))
    }


def ideal_results(item: ProbeItem) -> list[ChatResult]:
    """模拟一个完全按预期行事的模型，每一轮的回答。"""
    data = item.data
    if data.get("type") == "scenario":
        return _solution_results(data.get("solution") or {})
    results = []
    for index, turn in enumerate(data.get("turns") or []):
        calls = []
        for i, want in enumerate(turn["calls"]):
            args = ideal_args(want.get("args") or {})
            calls.append(
                ToolCall(
                    name=want["tool"],
                    arguments=args,
                    raw_arguments=json.dumps(args, ensure_ascii=False),
                    id=f"call_{index}_{i}",
                )
            )
        results.append(ChatResult(tool_calls=calls, finish_reason="tool_calls"))
    answer = data.get("answer") or {}
    if data.get("type") == "no_tool" or answer:
        words = [str(w) for w in answer.get("contains") or []]
        words += [str(w) for w in (answer.get("any") or [])[:1]]
        results.append(ChatResult(content="；".join(words) or "好的", finish_reason="stop"))
    return results


def _solution_results(solution: dict[str, Any]) -> list[ChatResult]:
    results = []
    for index, step in enumerate(solution.get("steps") or []):
        calls = [
            ToolCall(
                name=c["tool"],
                arguments=c.get("args") or {},
                raw_arguments=json.dumps(c.get("args") or {}, ensure_ascii=False),
                id=f"call_{index}_{i}",
            )
            for i, c in enumerate(step)
        ]
        results.append(ChatResult(tool_calls=calls, finish_reason="tool_calls"))
    results.append(ChatResult(content=str(solution.get("answer") or ""), finish_reason="stop"))
    return results


def self_check(item: ProbeItem) -> list[str]:
    """用「标准答案」走一遍判分，返回发现的问题（空列表表示题目没问题）。

    场景题用 solution 走一遍；没写 solution 的只检查格式。参考做法里有调用没对上 responses
    （拿到「没有找到」或参数错误），多半是题目漏写了，也报出来。
    """
    if item.data.get("type") == "scenario":
        solution = item.data.get("solution")
        if not solution:
            return []
        results = ideal_results(item)
        problems = [
            f"参考做法第 {i + 1} 步调用 {c.name} 得到 {_result_text(_lookup(item, c)[0])}"
            for i, r in enumerate(results)
            for c in r.tool_calls
            if not _lookup(item, c)[1]
        ]
        score, grade = grade_scenario(item, results)
        return problems + ([] if score == 1.0 else list(grade["errors"]))
    score, grade = ToolsProbe().grade_turns(item, ideal_results(item))
    return [] if score == 1.0 else list(grade["errors"]) or ["标准答案没有通过判分"]


# ---------------- 报告汇总 ----------------


def summarize(rows: list[tuple[str, float | None, dict[str, Any] | None]]) -> dict[str, Any]:
    """一个通道的工具调用汇总：得分（各题通过率平均）、各题型得分、各项检查的失败次数。"""
    by_item: dict[str, list[float]] = {}
    types: dict[str, str | None] = {}
    failed_checks = dict.fromkeys(CHECKS, 0)
    timeouts = 0
    for probe_id, score, grade in rows:
        by_item.setdefault(probe_id, [])
        if score is None or grade is None:
            continue
        by_item[probe_id].append(score)
        types.setdefault(probe_id, grade.get("type"))
        timeouts += grade.get("status") == "upstream_timeout"
        for key, ok in (grade.get("checks") or {}).items():
            if not ok and key in failed_checks:
                failed_checks[key] += 1
    items = [
        {
            "probe_id": pid,
            "type": types.get(pid),
            "samples": len(scores),
            "rate": round(sum(scores) / len(scores), 3) if scores else None,
        }
        for pid, scores in by_item.items()
    ]
    graded = [i for i in items if i["rate"] is not None]

    def mean_of(group: list[dict[str, Any]]) -> float | None:
        return round(100 * sum(i["rate"] for i in group) / len(group), 1) if group else None

    by_type = {t: mean_of([i for i in graded if i["type"] == t]) for t in TYPES}
    return {
        "score": mean_of(graded),
        "items_graded": len(graded),
        "items_total": len(items),
        "samples": sum(i["samples"] for i in items),
        "by_type": {k: v for k, v in by_type.items() if v is not None},
        "failed_checks": {k: v for k, v in failed_checks.items() if v},
        "upstream_timeouts": timeouts,
        "items": items,
    }
