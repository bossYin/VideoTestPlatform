"""OpenAI Responses 协议（POST /v1/responses）。

公司自有中转 MR 以及越来越多的网关用这个格式。与 Chat Completions 的主要差别：
输入是 input 条目数组，系统提示放在 instructions；工具调用和工具结果是独立的条目
（function_call / function_call_output）；流式事件按类型区分（response.output_text.delta 等）。
"""

from __future__ import annotations

import json
from typing import Any

import httpx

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

DEFAULT_PATH = "/v1/responses"


def _input_items(messages: list[Message]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for msg in messages:
        if msg.role == "tool":
            items.append(
                {"type": "function_call_output", "call_id": msg.tool_call_id, "output": msg.content}
            )
            continue
        if msg.content or msg.role == "user":
            items.append({"role": msg.role, "content": msg.content})
        for call in msg.tool_calls:
            items.append(
                {
                    "type": "function_call",
                    "call_id": call.id,
                    "name": call.name,
                    "arguments": call.raw_arguments,
                }
            )
    return items


def _tool_choice(value: str) -> Any:
    if value in ("auto", "none", "required"):
        return value
    return {"type": "function", "name": value}


def parse_usage(data: dict[str, Any] | None) -> Usage:
    if not isinstance(data, dict):
        return Usage()
    return Usage(
        prompt_tokens=data.get("input_tokens"),
        completion_tokens=data.get("output_tokens"),
        reasoning_tokens=(data.get("output_tokens_details") or {}).get("reasoning_tokens"),
        cached_tokens=(data.get("input_tokens_details") or {}).get("cached_tokens"),
    )


def _finish(response: dict[str, Any], has_tool_calls: bool) -> FinishReason:
    status = response.get("status")
    if status == "incomplete":
        reason = (response.get("incomplete_details") or {}).get("reason")
        if reason == "max_output_tokens":
            return "length"
        if reason == "content_filter":
            return "content_filter"
        return "other"
    if status == "completed":
        return "tool_calls" if has_tool_calls else "stop"
    return "other"


def _error_message(error: Any) -> str:
    if isinstance(error, dict):
        return str(error.get("message") or error.get("code") or error)
    return str(error)


def _reasoning_text(item: dict[str, Any]) -> str:
    """思考内容：优先取完整的 content（reasoning_text），没有时取摘要。"""
    parts = [
        str(p.get("text") or "")
        for p in item.get("content") or []
        if isinstance(p, dict) and p.get("type") == "reasoning_text"
    ]
    if not parts:
        parts = [str(p.get("text") or "") for p in item.get("summary") or [] if isinstance(p, dict)]
    return "".join(parts)


class OpenAIResponsesAdapter(TextAdapter):
    protocol = "openai_responses"
    default_path = DEFAULT_PATH

    def headers(self) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            **self.auth_headers("Authorization", "Bearer"),
        }

    def build_body(self, req: ChatRequest) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": req.model,
            "input": _input_items(req.messages),
            "max_output_tokens": req.max_tokens,
            "stream": self.stream,
            # 不让上游保存对话，测评请求互相独立
            "store": False,
        }
        if req.system:
            body["instructions"] = req.system
        if req.temperature is not None:
            body["temperature"] = req.temperature
        if req.tools:
            body["tools"] = [
                {
                    "type": "function",
                    "name": t.name,
                    "description": t.description,
                    "parameters": t.parameters,
                }
                for t in req.tools
            ]
            body["tool_choice"] = _tool_choice(req.tool_choice)
        if req.reasoning_effort and req.reasoning is not False:
            body["reasoning"] = {"effort": req.reasoning_effort}
        # 与 openai_chat 一致：思考开关的参数由平台配置给出，例如 {"reasoning": {"effort": "high"}}
        if req.reasoning is not None:
            fragment = self.extra.get("reasoning_on" if req.reasoning else "reasoning_off")
            if isinstance(fragment, dict):
                body.update(fragment)
        body.update(req.extra)
        return body

    def _from_response(self, data: dict[str, Any]) -> ChatResult:
        content: list[str] = []
        reasoning: list[str] = []
        calls: list[ToolCall] = []
        for item in data.get("output") or []:
            if not isinstance(item, dict):
                continue
            kind = item.get("type")
            if kind == "message":
                for part in item.get("content") or []:
                    if isinstance(part, dict) and part.get("type") == "output_text":
                        content.append(str(part.get("text") or ""))
            elif kind == "reasoning":
                reasoning.append(_reasoning_text(item))
            elif kind == "function_call":
                raw = str(item.get("arguments") or "")
                calls.append(
                    ToolCall(
                        id=str(item.get("call_id") or item.get("id") or ""),
                        name=str(item.get("name") or ""),
                        raw_arguments=raw,
                        arguments=parse_arguments(raw),
                    )
                )
        if not content and isinstance(data.get("output_text"), str):
            content.append(data["output_text"])
        return ChatResult(
            content="".join(content),
            reasoning="".join(reasoning),
            tool_calls=calls,
            usage=parse_usage(data.get("usage")),
            finish_reason=_finish(data, bool(calls)),
            model=str(data.get("model") or ""),
            raw={
                "id": data.get("id"),
                "model": data.get("model"),
                "status": data.get("status"),
                "usage": data.get("usage"),
            },
        )

    def _read_json(self, data: dict[str, Any]) -> ChatResult:
        if data.get("status") == "failed":
            raise ProviderError("PROVIDER_ERROR", _error_message(data.get("error")), retryable=True)
        return self._from_response(data)

    async def _read_stream(self, response: httpx.Response, watch: Stopwatch) -> ChatResult:
        content: list[str] = []
        reasoning: list[str] = []
        # 按 output_index 记录工具调用；参数以 delta 分片到达，done 事件给出完整值
        calls: dict[int, dict[str, str]] = {}
        final: dict[str, Any] | None = None

        async for event, data in iter_sse(response):
            if data.strip() == "[DONE]":
                break
            try:
                payload = json.loads(data)
            except ValueError:
                continue
            if not isinstance(payload, dict):
                continue
            kind = payload.get("type") or event

            if kind == "error":
                raise ProviderError(
                    "PROVIDER_ERROR",
                    _error_message(payload.get("error") or payload),
                    retryable=True,
                )
            if kind == "response.failed":
                error = (payload.get("response") or {}).get("error")
                raise ProviderError("PROVIDER_ERROR", _error_message(error), retryable=True)
            if kind == "response.output_text.delta":
                if payload.get("delta"):
                    watch.mark_first()
                    content.append(str(payload["delta"]))
            elif kind in ("response.reasoning_text.delta", "response.reasoning_summary_text.delta"):
                if payload.get("delta"):
                    watch.mark_first()
                    reasoning.append(str(payload["delta"]))
            elif kind in ("response.output_item.added", "response.output_item.done"):
                item = payload.get("item") or {}
                if item.get("type") == "function_call":
                    watch.mark_first()
                    slot = calls.setdefault(
                        int(payload.get("output_index") or 0), {"id": "", "name": "", "args": ""}
                    )
                    slot["id"] = str(item.get("call_id") or slot["id"])
                    slot["name"] = str(item.get("name") or slot["name"])
                    if kind.endswith(".done") and item.get("arguments") is not None:
                        slot["args"] = str(item["arguments"])
            elif kind == "response.function_call_arguments.delta":
                slot = calls.setdefault(
                    int(payload.get("output_index") or 0), {"id": "", "name": "", "args": ""}
                )
                slot["args"] += str(payload.get("delta") or "")
            elif kind in ("response.completed", "response.incomplete"):
                final = payload.get("response") or {}
                break

        tool_calls = [
            ToolCall(
                id=slot["id"],
                name=slot["name"],
                raw_arguments=slot["args"],
                arguments=parse_arguments(slot["args"]),
            )
            for _, slot in sorted(calls.items())
        ]
        final = final or {}
        # 个别网关不发 delta、只在最终事件里给全量输出，此时以最终结果为准
        if not content and not tool_calls and final.get("output"):
            result = self._from_response(final)
            watch.mark_first()
            return result
        return ChatResult(
            content="".join(content),
            reasoning="".join(reasoning),
            tool_calls=tool_calls,
            usage=parse_usage(final.get("usage")),
            finish_reason=_finish(final, bool(tool_calls)),
            model=str(final.get("model") or ""),
            raw={
                "id": final.get("id"),
                "model": final.get("model"),
                "status": final.get("status"),
                "usage": final.get("usage"),
            },
        )
