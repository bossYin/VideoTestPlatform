"""探针的公共部分：请求的序列化、判分接口。

探针分三步：
    build   按题目和模型生成要发出的请求（可能因模型能力跳过）
    grade   单次回答的判分或特征提取，结果写入 text_jobs.score / grade_json
    compare 汇总一个通道的全部回答，和参照比较（各类别自己实现）
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, Protocol

from ..adapters.base import ChatRequest, ChatResult, Message, Tool, ToolCall
from ..suite import ProbeItem

DEFAULT_MAX_TOKENS = 1024


class ModelInfo(Protocol):
    upstream_model: str
    supports_tools: bool
    supports_reasoning: bool
    context_window: int | None


def request_to_json(req: ChatRequest) -> dict[str, Any]:
    data = asdict(req)
    # 空字段不存，便于在报告里阅读
    return {k: v for k, v in data.items() if v not in (None, "", [], {})}


def request_from_json(data: dict[str, Any]) -> ChatRequest:
    messages = []
    for m in data.get("messages") or []:
        calls = [ToolCall(**c) for c in m.get("tool_calls") or []]
        messages.append(Message(**{**m, "tool_calls": calls}))
    tools = [Tool(**t) for t in data.get("tools") or []]
    fields = {k: v for k, v in data.items() if k not in ("messages", "tools")}
    return ChatRequest(messages=messages, tools=tools, **fields)


def simple_request(item: ProbeItem, model: ModelInfo, **overrides: Any) -> ChatRequest:
    """单轮问答：prompt 必填，system / max_tokens / temperature / reasoning 可在题目里写。"""
    data = item.data
    return ChatRequest(
        model=model.upstream_model,
        system=str(data.get("system") or ""),
        messages=[Message("user", str(data["prompt"]))],
        max_tokens=int(overrides.get("max_tokens") or data.get("max_tokens") or DEFAULT_MAX_TOKENS),
        temperature=overrides.get("temperature", data.get("temperature")),
        reasoning=overrides.get("reasoning", data.get("reasoning")),
    )


class Probe(Protocol):
    category: str

    def build(self, item: ProbeItem, model: ModelInfo) -> ChatRequest | None:
        """返回 None 表示该模型跳过这道题（例如不支持思考的模型不发思考题）。"""

    def grade(self, item: ProbeItem, result: ChatResult) -> tuple[float | None, dict[str, Any]]:
        """返回 (score, grade_json)。score 为 None 表示这类题不逐题判对错。"""
