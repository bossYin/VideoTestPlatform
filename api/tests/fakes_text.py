"""模拟文本模型中转站：按协议返回流式（SSE）或非流式响应。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import httpx

BASE_URL = "https://text-relay.test"
API_KEY = "text-key-0000000000"  # gitleaks:allow


def sse(events: list[tuple[str, Any]]) -> bytes:
    """events: [(event 名, data)]；event 名为空时不写 event 行。data 为 dict 时转 JSON。"""
    lines: list[str] = []
    for name, data in events:
        if name:
            lines.append(f"event: {name}")
        text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
        lines.append(f"data: {text}")
        lines.append("")
    return ("\n".join(lines) + "\n").encode()


def openai_stream(
    text: str,
    *,
    model: str = "deepseek-chat",
    reasoning: str = "",
    tool_calls: list[dict[str, Any]] | None = None,
    usage: dict[str, Any] | None = None,
    finish: str | None = "stop",
    pieces: int = 3,
) -> bytes:
    events: list[tuple[str, Any]] = []

    def chunk(delta: dict[str, Any], finish_reason: str | None = None) -> None:
        events.append(
            (
                "",
                {
                    "id": "c-1",
                    "model": model,
                    "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
                },
            )
        )

    chunk({"role": "assistant", "content": ""})
    if reasoning:
        chunk({"reasoning_content": reasoning})
    step = max(1, len(text) // pieces) if text else 1
    for i in range(0, len(text), step):
        chunk({"content": text[i : i + step]})
    for index, call in enumerate(tool_calls or []):
        args = json.dumps(call["arguments"], ensure_ascii=False)
        half = len(args) // 2
        chunk(
            {
                "tool_calls": [
                    {
                        "index": index,
                        "id": f"call_{index}",
                        "type": "function",
                        "function": {"name": call["name"], "arguments": args[:half]},
                    }
                ]
            }
        )
        chunk({"tool_calls": [{"index": index, "function": {"arguments": args[half:]}}]})
    chunk({}, finish)
    events.append(("", {"id": "c-1", "model": model, "choices": [], "usage": usage or {}}))
    events.append(("", "[DONE]"))
    return sse(events)


def anthropic_stream(
    text: str,
    *,
    model: str = "claude-sonnet-5-5",
    thinking: str = "",
    tool_calls: list[dict[str, Any]] | None = None,
    input_tokens: int = 12,
    output_tokens: int = 7,
    stop: str = "end_turn",
) -> bytes:
    events: list[tuple[str, Any]] = [
        (
            "message_start",
            {
                "type": "message_start",
                "message": {
                    "id": "msg_1",
                    "model": model,
                    "usage": {"input_tokens": input_tokens, "output_tokens": 1},
                },
            },
        ),
        ("ping", {"type": "ping"}),
    ]
    index = 0
    if thinking:
        events += [
            (
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": index,
                    "content_block": {"type": "thinking"},
                },
            ),
            (
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": index,
                    "delta": {"type": "thinking_delta", "thinking": thinking},
                },
            ),
            ("content_block_stop", {"type": "content_block_stop", "index": index}),
        ]
        index += 1
    if text:
        events.append(
            (
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": index,
                    "content_block": {"type": "text", "text": ""},
                },
            )
        )
        for i in range(0, len(text), max(1, len(text) // 3)):
            events.append(
                (
                    "content_block_delta",
                    {
                        "type": "content_block_delta",
                        "index": index,
                        "delta": {
                            "type": "text_delta",
                            "text": text[i : i + max(1, len(text) // 3)],
                        },
                    },
                )
            )
        events.append(("content_block_stop", {"type": "content_block_stop", "index": index}))
        index += 1
    for call in tool_calls or []:
        args = json.dumps(call["arguments"], ensure_ascii=False)
        half = len(args) // 2
        events += [
            (
                "content_block_start",
                {
                    "type": "content_block_start",
                    "index": index,
                    "content_block": {
                        "type": "tool_use",
                        "id": f"toolu_{index}",
                        "name": call["name"],
                        "input": {},
                    },
                },
            ),
            (
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": index,
                    "delta": {"type": "input_json_delta", "partial_json": args[:half]},
                },
            ),
            (
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": index,
                    "delta": {"type": "input_json_delta", "partial_json": args[half:]},
                },
            ),
            ("content_block_stop", {"type": "content_block_stop", "index": index}),
        ]
        index += 1
    events += [
        (
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": stop},
                "usage": {"output_tokens": output_tokens},
            },
        ),
        ("message_stop", {"type": "message_stop"}),
    ]
    return sse(events)


@dataclass
class FakeTextRelay:
    """记录收到的请求，按 responses 顺序回放；用完后重复最后一个。"""

    # 每项是 (状态码, 响应体 bytes 或 dict)
    responses: list[tuple[int, Any]] = field(default_factory=list)
    models: list[str] | None = field(default_factory=lambda: ["deepseek-chat"])
    # 鉴权方式：校验哪个请求头、期望的值
    auth_header: str = "Authorization"
    auth_value: str = f"Bearer {API_KEY}"
    requests: list[httpx.Request] = field(default_factory=list)
    # 动态响应：给定请求体返回 (状态码, 响应体)；设置后优先于 responses
    responder: Any = None

    def bodies(self) -> list[dict[str, Any]]:
        return [json.loads(r.content) for r in self.requests if r.method == "POST"]

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.headers.get(self.auth_header) != self.auth_value:
            return httpx.Response(
                401, json={"error": {"message": "invalid api key", "type": "auth"}}
            )
        if request.method == "GET" and request.url.path.endswith("/models"):
            if self.models is None:
                return httpx.Response(404, json={"error": {"message": "not found"}})
            return httpx.Response(200, json={"data": [{"id": m} for m in self.models]})
        if request.method != "POST":
            return httpx.Response(404, json={"error": {"message": "not found"}})
        if self.responder is not None:
            status, body = self.responder(json.loads(request.content))
            if isinstance(body, bytes):
                return httpx.Response(
                    status, content=body, headers={"content-type": "text/event-stream"}
                )
            return httpx.Response(status, json=body)
        index = min(len(self.bodies()) - 1, len(self.responses) - 1)
        status, body = self.responses[index]
        if isinstance(body, bytes):
            return httpx.Response(
                status, content=body, headers={"content-type": "text/event-stream"}
            )
        return httpx.Response(status, json=body)

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))


def responses_payload(
    text: str,
    *,
    model: str = "vendor/chat-model",
    reasoning: str = "",
    tool_calls: list[dict[str, Any]] | None = None,
    usage: dict[str, Any] | None = None,
    status: str = "completed",
    incomplete_reason: str | None = None,
) -> dict[str, Any]:
    """非流式 Responses 响应体，也用作流式最终事件里的 response。"""
    output: list[dict[str, Any]] = []
    if reasoning:
        output.append(
            {
                "type": "reasoning",
                "id": "rs_1",
                "summary": [{"type": "summary_text", "text": reasoning}],
            }
        )
    if text:
        output.append(
            {
                "type": "message",
                "id": "msg_1",
                "role": "assistant",
                "content": [{"type": "output_text", "text": text, "annotations": []}],
            }
        )
    for index, call in enumerate(tool_calls or []):
        output.append(
            {
                "type": "function_call",
                "id": f"fc_{index}",
                "call_id": f"call_{index}",
                "name": call["name"],
                "arguments": json.dumps(call["arguments"], ensure_ascii=False),
            }
        )
    data: dict[str, Any] = {
        "id": "resp_1",
        "object": "response",
        "model": model,
        "status": status,
        "output": output,
        "usage": usage
        or {
            "input_tokens": 12,
            "input_tokens_details": {"cached_tokens": 0},
            "output_tokens": 6,
            "output_tokens_details": {"reasoning_tokens": 0},
        },
    }
    if incomplete_reason:
        data["incomplete_details"] = {"reason": incomplete_reason}
    return data


def responses_stream(text: str, *, deltas: bool = True, **kwargs: Any) -> bytes:
    """流式 Responses 事件。deltas=False 模拟只在最终事件里给全量输出的网关。"""
    final = responses_payload(text, **kwargs)
    events: list[tuple[str, Any]] = [
        (
            "response.created",
            {
                "type": "response.created",
                "response": {**final, "status": "in_progress", "output": []},
            },
        )
    ]
    if deltas:
        for index, item in enumerate(final["output"]):
            if item["type"] == "reasoning":
                events.append(
                    (
                        "response.reasoning_summary_text.delta",
                        {
                            "type": "response.reasoning_summary_text.delta",
                            "output_index": index,
                            "delta": item["summary"][0]["text"],
                        },
                    )
                )
            elif item["type"] == "message":
                full = item["content"][0]["text"]
                step = max(1, len(full) // 3)
                for i in range(0, len(full), step):
                    events.append(
                        (
                            "response.output_text.delta",
                            {
                                "type": "response.output_text.delta",
                                "output_index": index,
                                "delta": full[i : i + step],
                            },
                        )
                    )
            elif item["type"] == "function_call":
                added = {**item, "arguments": ""}
                half = len(item["arguments"]) // 2
                events += [
                    (
                        "response.output_item.added",
                        {
                            "type": "response.output_item.added",
                            "output_index": index,
                            "item": added,
                        },
                    ),
                    (
                        "response.function_call_arguments.delta",
                        {
                            "type": "response.function_call_arguments.delta",
                            "output_index": index,
                            "delta": item["arguments"][:half],
                        },
                    ),
                    (
                        "response.function_call_arguments.delta",
                        {
                            "type": "response.function_call_arguments.delta",
                            "output_index": index,
                            "delta": item["arguments"][half:],
                        },
                    ),
                    (
                        "response.output_item.done",
                        {"type": "response.output_item.done", "output_index": index, "item": item},
                    ),
                ]
    done = "response.incomplete" if final["status"] == "incomplete" else "response.completed"
    events.append((done, {"type": done, "response": final}))
    return sse(events)


class RelayRouter:
    """按域名把请求分给不同的模拟中转站，模拟 worker 用一个 httpx 客户端访问多个平台。"""

    def __init__(self, relays: dict[str, FakeTextRelay]) -> None:
        self.relays = relays

    def handler(self, request: httpx.Request) -> httpx.Response:
        return self.relays[request.url.host].handler(request)

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))
