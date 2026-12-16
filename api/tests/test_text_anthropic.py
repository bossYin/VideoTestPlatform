"""anthropic_messages 适配器：请求体构造、事件流解析、思考与工具调用、连通测试。"""

from __future__ import annotations

import pytest

from app.adapters.base import ProviderConfig, ProviderError
from app.textbench.adapters.anthropic_messages import AnthropicMessagesAdapter
from app.textbench.adapters.base import ChatRequest, Message, Tool, ToolCall
from tests.fakes_text import API_KEY, BASE_URL, FakeTextRelay, anthropic_stream, sse


def relay_for(**kwargs) -> FakeTextRelay:
    return FakeTextRelay(auth_header="x-api-key", auth_value=API_KEY, **kwargs)


def make(relay: FakeTextRelay, **extra) -> AnthropicMessagesAdapter:
    config = ProviderConfig(
        id=1,
        name="t",
        base_url=BASE_URL,
        api_key=API_KEY,
        protocol="anthropic_messages",
        extra=extra,
    )
    return AnthropicMessagesAdapter(config, relay.client())


async def test_stream_text_thinking_and_usage():
    relay = relay_for(
        responses=[
            (200, anthropic_stream("你好，世界", thinking="想想", input_tokens=20, output_tokens=9))
        ]
    )
    result = await make(relay).chat(
        ChatRequest(
            model="claude", system="你是助手", messages=[Message("user", "hi")], reasoning=True
        )
    )
    assert result.content == "你好，世界"
    assert result.reasoning == "想想"
    assert result.finish_reason == "stop"
    assert result.usage.prompt_tokens == 20
    assert result.usage.completion_tokens == 9
    assert result.ttft_ms is not None

    request = relay.requests[0]
    assert request.url.path == "/v1/messages"
    assert request.headers["anthropic-version"] == "2023-06-01"
    assert "authorization" not in request.headers
    body = relay.bodies()[0]
    assert body["system"] == "你是助手"
    budget = body["thinking"]["budget_tokens"]
    assert budget >= 1024 and body["max_tokens"] > budget


async def test_stream_tool_use():
    relay = relay_for(
        responses=[
            (
                200,
                anthropic_stream(
                    "我查一下",
                    tool_calls=[{"name": "get_weather", "arguments": {"city": "杭州"}}],
                    stop="tool_use",
                ),
            )
        ]
    )
    tool = Tool(
        "get_weather", "查询天气", {"type": "object", "properties": {"city": {"type": "string"}}}
    )
    result = await make(relay).chat(
        ChatRequest(
            model="claude",
            messages=[Message("user", "杭州天气")],
            tools=[tool],
            tool_choice="required",
        )
    )
    assert result.finish_reason == "tool_calls"
    assert result.content == "我查一下"
    assert result.tool_calls[0].name == "get_weather"
    assert result.tool_calls[0].arguments == {"city": "杭州"}
    body = relay.bodies()[0]
    assert body["tools"][0]["input_schema"]["type"] == "object"
    assert body["tool_choice"] == {"type": "any"}


async def test_tool_results_become_user_blocks():
    relay = relay_for(responses=[(200, anthropic_stream("晴"))])
    calls = [
        ToolCall(name="a", arguments={"x": 1}, raw_arguments='{"x":1}', id="t1"),
        ToolCall(name="b", arguments={}, raw_arguments="{}", id="t2"),
    ]
    await make(relay).chat(
        ChatRequest(
            model="claude",
            messages=[
                Message("user", "q"),
                Message("assistant", "好的", tool_calls=calls),
                Message("tool", "r1", tool_call_id="t1"),
                Message("tool", "r2", tool_call_id="t2"),
            ],
        )
    )
    messages = relay.bodies()[0]["messages"]
    assert len(messages) == 3
    assert [b["type"] for b in messages[1]["content"]] == ["text", "tool_use", "tool_use"]
    assert messages[2]["role"] == "user"
    assert [b["tool_use_id"] for b in messages[2]["content"]] == ["t1", "t2"]


async def test_non_stream_response():
    relay = relay_for(
        responses=[
            (
                200,
                {
                    "id": "msg",
                    "model": "claude",
                    "content": [{"type": "text", "text": "ok"}],
                    "stop_reason": "max_tokens",
                    "usage": {"input_tokens": 5, "output_tokens": 8, "cache_read_input_tokens": 2},
                },
            )
        ]
    )
    result = await make(relay, stream=False).chat(
        ChatRequest(model="claude", messages=[Message("user", "x")])
    )
    assert result.content == "ok"
    assert result.finish_reason == "length"
    assert result.usage.cached_tokens == 2


async def test_bearer_auth_override_for_relays():
    relay = FakeTextRelay(responses=[(200, anthropic_stream("ok"))])
    adapter = make(relay, auth_header="Authorization", auth_prefix="Bearer")
    result = await adapter.chat(ChatRequest(model="claude", messages=[Message("user", "x")]))
    assert result.content == "ok"


async def test_overloaded_error_event_is_retryable():
    relay = relay_for(
        responses=[
            (
                200,
                sse(
                    [
                        (
                            "error",
                            {
                                "type": "error",
                                "error": {"type": "overloaded_error", "message": "busy"},
                            },
                        )
                    ]
                ),
            )
        ]
    )
    with pytest.raises(ProviderError) as exc:
        await make(relay).chat(ChatRequest(model="claude", messages=[Message("user", "x")]))
    assert exc.value.retryable is True


async def test_probe_models_and_fallback():
    relay = relay_for(models=["claude-a"])
    assert (await make(relay).probe())["models"] == ["claude-a"]

    relay = relay_for(models=None, responses=[(200, anthropic_stream("hi"))])
    result = await make(relay).probe(model="claude")
    assert result["ok"] is True

    relay = relay_for(models=None)
    result = await make(relay).probe()
    assert result["ok"] is False
