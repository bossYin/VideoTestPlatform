"""OpenAI Chat Completions 协议（DeepSeek、GLM、GPT 及绝大多数中转）。"""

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

DEFAULT_PATH = "/v1/chat/completions"

_FINISH: dict[str, FinishReason] = {
    "stop": "stop",
    "length": "length",
    "tool_calls": "tool_calls",
    "function_call": "tool_calls",
    "content_filter": "content_filter",
}


def _message_out(msg: Message) -> dict[str, Any]:
    if msg.role == "tool":
        return {"role": "tool", "tool_call_id": msg.tool_call_id, "content": msg.content}
    out: dict[str, Any] = {"role": msg.role, "content": msg.content}
    if msg.tool_calls:
        out["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": call.raw_arguments},
            }
            for call in msg.tool_calls
        ]
    return out


def _tool_choice(value: str) -> Any:
    if value in ("auto", "none", "required"):
        return value
    return {"type": "function", "function": {"name": value}}


def parse_usage(data: dict[str, Any] | None) -> Usage:
    if not isinstance(data, dict):
        return Usage()
    completion = data.get("completion_tokens_details") or {}
    prompt = data.get("prompt_tokens_details") or {}
    cached = prompt.get("cached_tokens")
    if cached is None:
        # DeepSeek 的字段名
        cached = data.get("prompt_cache_hit_tokens")
    return Usage(
        prompt_tokens=data.get("prompt_tokens"),
        completion_tokens=data.get("completion_tokens"),
        reasoning_tokens=completion.get("reasoning_tokens"),
        cached_tokens=cached,
    )


class OpenAIChatAdapter(TextAdapter):
    protocol = "openai_chat"
    default_path = DEFAULT_PATH

    def headers(self) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            **self.auth_headers("Authorization", "Bearer"),
        }

    def build_body(self, req: ChatRequest) -> dict[str, Any]:
        messages: list[dict[str, Any]] = []
        if req.system:
            messages.append({"role": "system", "content": req.system})
        messages.extend(_message_out(m) for m in req.messages)
        body: dict[str, Any] = {
            "model": req.model,
            "messages": messages,
            "max_tokens": req.max_tokens,
            "stream": self.stream,
        }
        if self.stream:
            body["stream_options"] = {"include_usage": True}
        if req.temperature is not None:
            body["temperature"] = req.temperature
        if req.tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.parameters,
                    },
                }
                for t in req.tools
            ]
            body["tool_choice"] = _tool_choice(req.tool_choice)
        if req.reasoning_effort and req.reasoning is not False:
            body["reasoning_effort"] = req.reasoning_effort
        # 各家开关思考的参数不同（GLM 用 thinking.type，部分中转用 enable_thinking），
        # 由平台配置给出请求体片段，不在代码里写死
        if req.reasoning is not None:
            fragment = self.extra.get("reasoning_on" if req.reasoning else "reasoning_off")
            if isinstance(fragment, dict):
                body.update(fragment)
        body.update(req.extra)
        return body

    def _read_json(self, data: dict[str, Any]) -> ChatResult:
        choice = (data.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        calls = [
            ToolCall(
                id=str(c.get("id") or ""),
                name=str((c.get("function") or {}).get("name") or ""),
                raw_arguments=str((c.get("function") or {}).get("arguments") or ""),
                arguments=parse_arguments(str((c.get("function") or {}).get("arguments") or "")),
            )
            for c in message.get("tool_calls") or []
        ]
        return ChatResult(
            content=str(message.get("content") or ""),
            reasoning=str(message.get("reasoning_content") or message.get("reasoning") or ""),
            tool_calls=calls,
            usage=parse_usage(data.get("usage")),
            finish_reason=_FINISH.get(str(choice.get("finish_reason") or ""), "other"),
            model=str(data.get("model") or ""),
            raw={"id": data.get("id"), "model": data.get("model"), "usage": data.get("usage")},
        )

    async def _read_stream(self, response: Any, watch: Stopwatch) -> ChatResult:
        content: list[str] = []
        reasoning: list[str] = []
        # 工具调用按 index 分片到达，参数是 JSON 字符串的片段
        calls: dict[int, dict[str, str]] = {}
        finish = ""
        model = ""
        usage: dict[str, Any] | None = None
        chunks = 0

        async for _event, data in iter_sse(response):
            if data.strip() == "[DONE]":
                break
            try:
                chunk = json.loads(data)
            except ValueError:
                continue
            if not isinstance(chunk, dict):
                continue
            if chunk.get("error"):
                err = chunk["error"]
                message = err.get("message") if isinstance(err, dict) else str(err)
                raise ProviderError("PROVIDER_ERROR", str(message), retryable=True)
            chunks += 1
            model = model or str(chunk.get("model") or "")
            if chunk.get("usage"):
                usage = chunk["usage"]
            for choice in chunk.get("choices") or []:
                delta = choice.get("delta") or {}
                piece = delta.get("content")
                think = delta.get("reasoning_content") or delta.get("reasoning")
                if piece or think or delta.get("tool_calls"):
                    watch.mark_first()
                if piece:
                    content.append(piece)
                if think:
                    reasoning.append(think)
                for part in delta.get("tool_calls") or []:
                    slot = calls.setdefault(
                        int(part.get("index") or 0), {"id": "", "name": "", "args": ""}
                    )
                    fn = part.get("function") or {}
                    slot["id"] = slot["id"] or str(part.get("id") or "")
                    slot["name"] += str(fn.get("name") or "")
                    slot["args"] += str(fn.get("arguments") or "")
                if choice.get("finish_reason"):
                    finish = str(choice["finish_reason"])

        tool_calls = [
            ToolCall(
                id=slot["id"],
                name=slot["name"],
                raw_arguments=slot["args"],
                arguments=parse_arguments(slot["args"]),
            )
            for _, slot in sorted(calls.items())
        ]
        return ChatResult(
            content="".join(content),
            reasoning="".join(reasoning),
            tool_calls=tool_calls,
            usage=parse_usage(usage),
            finish_reason=_FINISH.get(finish, "other"),
            model=model,
            raw={"model": model, "usage": usage, "chunks": chunks, "finish_reason": finish},
        )
