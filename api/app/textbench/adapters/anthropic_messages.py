"""Anthropic Messages 协议（Claude 官方及兼容中转，部分国内厂商也提供此格式入口）。"""

from __future__ import annotations

import json
from typing import Any

from ...adapters.base import ProviderError
from .base import (
    ChatRequest,
    ChatResult,
    FinishReason,
    Message,
    Stopwatch,
    TextAdapter,
    ToolCall,
    Usage,
    iter_sse,
    parse_arguments,
)

DEFAULT_PATH = "/v1/messages"
API_VERSION = "2023-06-01"
MIN_THINKING_BUDGET = 1024
# 这个协议没有强度档位，换算成思考预算
EFFORT_BUDGETS = {
    "minimal": 1024,
    "low": 2048,
    "medium": 8192,
    "high": 16384,
    "xhigh": 32768,
    "max": 49152,
}

_FINISH: dict[str, FinishReason] = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "max_tokens": "length",
    "tool_use": "tool_calls",
    "refusal": "content_filter",
}


def _messages_out(messages: list[Message]) -> list[dict[str, Any]]:
    """工具结果在 Anthropic 里是 user 消息里的 tool_result 块；连续的合并成一条。"""
    out: list[dict[str, Any]] = []
    for msg in messages:
        if msg.role == "tool":
            block = {"type": "tool_result", "tool_use_id": msg.tool_call_id, "content": msg.content}
            last = out[-1] if out else None
            if (
                last
                and last["role"] == "user"
                and isinstance(last["content"], list)
                and all(b.get("type") == "tool_result" for b in last["content"])
            ):
                last["content"].append(block)
            else:
                out.append({"role": "user", "content": [block]})
            continue
        if msg.role == "assistant" and msg.tool_calls:
            blocks: list[dict[str, Any]] = []
            if msg.content:
                blocks.append({"type": "text", "text": msg.content})
            blocks.extend(
                {
                    "type": "tool_use",
                    "id": call.id,
                    "name": call.name,
                    "input": call.arguments or {},
                }
                for call in msg.tool_calls
            )
            out.append({"role": "assistant", "content": blocks})
            continue
        out.append({"role": msg.role, "content": msg.content})
    return out


def _tool_choice(value: str) -> dict[str, Any]:
    if value == "auto":
        return {"type": "auto"}
    if value == "none":
        return {"type": "none"}
    if value == "required":
        return {"type": "any"}
    return {"type": "tool", "name": value}


def parse_usage(data: dict[str, Any]) -> Usage:
    return Usage(
        prompt_tokens=data.get("input_tokens"),
        completion_tokens=data.get("output_tokens"),
        cached_tokens=data.get("cache_read_input_tokens"),
    )


class AnthropicMessagesAdapter(TextAdapter):
    protocol = "anthropic_messages"
    default_path = DEFAULT_PATH

    def headers(self) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "anthropic-version": str(self.extra.get("anthropic_version") or API_VERSION),
            **self.auth_headers("x-api-key", ""),
        }

    def build_body(self, req: ChatRequest) -> dict[str, Any]:
        max_tokens = req.max_tokens
        body: dict[str, Any] = {
            "model": req.model,
            "messages": _messages_out(req.messages),
            "stream": self.stream,
        }
        if req.system:
            body["system"] = req.system
        if req.temperature is not None:
            body["temperature"] = req.temperature
        effort = "" if req.reasoning_effort == "none" else req.reasoning_effort
        if req.reasoning or (req.reasoning is None and (effort or req.reasoning_budget)):
            # 思考预算：配了就用配的，其次按强度换算，都没有时取一半；至少 1024，且必须小于 max_tokens
            budget = (
                req.reasoning_budget
                or EFFORT_BUDGETS.get(effort)
                or max(MIN_THINKING_BUDGET, max_tokens // 2)
            )
            if max_tokens <= budget:
                max_tokens = budget + max_tokens
            body["thinking"] = {"type": "enabled", "budget_tokens": budget}
        body["max_tokens"] = max_tokens
        if req.tools:
            body["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": t.parameters}
                for t in req.tools
            ]
            body["tool_choice"] = _tool_choice(req.tool_choice)
        body.update(req.extra)
        return body

    def _read_json(self, data: dict[str, Any]) -> ChatResult:
        content: list[str] = []
        reasoning: list[str] = []
        calls: list[ToolCall] = []
        for block in data.get("content") or []:
            kind = block.get("type")
            if kind == "text":
                content.append(str(block.get("text") or ""))
            elif kind == "thinking":
                reasoning.append(str(block.get("thinking") or ""))
            elif kind == "tool_use":
                raw = json.dumps(block.get("input") or {}, ensure_ascii=False)
                calls.append(
                    ToolCall(
                        id=str(block.get("id") or ""),
                        name=str(block.get("name") or ""),
                        raw_arguments=raw,
                        arguments=block.get("input")
                        if isinstance(block.get("input"), dict)
                        else None,
                    )
                )
        usage = data.get("usage") or {}
        return ChatResult(
            content="".join(content),
            reasoning="".join(reasoning),
            tool_calls=calls,
            usage=parse_usage(usage),
            finish_reason=_FINISH.get(str(data.get("stop_reason") or ""), "other"),
            model=str(data.get("model") or ""),
            raw={"id": data.get("id"), "model": data.get("model"), "usage": usage},
        )

    async def _read_stream(self, response: Any, watch: Stopwatch) -> ChatResult:
        content: list[str] = []
        reasoning: list[str] = []
        # 按内容块 index 记录工具调用，参数是 JSON 片段
        blocks: dict[int, dict[str, str]] = {}
        usage: dict[str, Any] = {}
        stop = ""
        model = ""

        async for event, data in iter_sse(response):
            try:
                payload = json.loads(data)
            except ValueError:
                continue
            if not isinstance(payload, dict):
                continue
            kind = payload.get("type") or event
            if kind == "error":
                err = payload.get("error") or {}
                message = err.get("message") if isinstance(err, dict) else str(err)
                retryable = isinstance(err, dict) and err.get("type") == "overloaded_error"
                raise ProviderError("PROVIDER_ERROR", str(message), retryable=retryable)
            if kind == "message_start":
                message = payload.get("message") or {}
                model = str(message.get("model") or "")
                usage.update(message.get("usage") or {})
            elif kind == "content_block_start":
                block = payload.get("content_block") or {}
                if block.get("type") == "tool_use":
                    watch.mark_first()
                    blocks[int(payload.get("index") or 0)] = {
                        "id": str(block.get("id") or ""),
                        "name": str(block.get("name") or ""),
                        "args": "",
                    }
            elif kind == "content_block_delta":
                delta = payload.get("delta") or {}
                dtype = delta.get("type")
                if dtype == "text_delta" and delta.get("text"):
                    watch.mark_first()
                    content.append(delta["text"])
                elif dtype == "thinking_delta" and delta.get("thinking"):
                    watch.mark_first()
                    reasoning.append(delta["thinking"])
                elif dtype == "input_json_delta":
                    slot = blocks.get(int(payload.get("index") or 0))
                    if slot is not None:
                        slot["args"] += str(delta.get("partial_json") or "")
            elif kind == "message_delta":
                stop = str((payload.get("delta") or {}).get("stop_reason") or stop)
                usage.update(payload.get("usage") or {})
            elif kind == "message_stop":
                break

        calls = [
            ToolCall(
                id=slot["id"],
                name=slot["name"],
                raw_arguments=slot["args"],
                arguments=parse_arguments(slot["args"]),
            )
            for _, slot in sorted(blocks.items())
        ]
        return ChatResult(
            content="".join(content),
            reasoning="".join(reasoning),
            tool_calls=calls,
            usage=parse_usage(usage),
            finish_reason=_FINISH.get(stop, "other"),
            model=model,
            raw={"model": model, "usage": usage, "stop_reason": stop},
        )
