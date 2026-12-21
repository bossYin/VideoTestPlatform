"""openai_chat 适配器：请求体构造、流式与非流式解析、错误归一化、连通测试。"""

from __future__ import annotations

import pytest

from app.adapters.base import ProviderConfig, ProviderError
from app.textbench.adapters.base import ChatRequest, Message, Tool, ToolCall
from app.textbench.adapters.openai_chat import OpenAIChatAdapter
from tests.fakes_text import API_KEY, BASE_URL, FakeTextRelay, openai_stream


def make(relay: FakeTextRelay, **extra) -> OpenAIChatAdapter:
    config = ProviderConfig(
        id=1, name="t", base_url=BASE_URL, api_key=API_KEY, protocol="openai_chat", extra=extra
    )
    return OpenAIChatAdapter(config, relay.client())


WEATHER = Tool(
    name="get_weather",
    description="查询天气",
    parameters={"type": "object", "properties": {"city": {"type": "string"}}},
)


async def test_stream_text_usage_and_timing():
    relay = FakeTextRelay(
        responses=[
            (
                200,
                openai_stream(
                    "你好，世界",
                    reasoning="先想一想",
                    usage={
                        "prompt_tokens": 11,
                        "completion_tokens": 5,
                        "completion_tokens_details": {"reasoning_tokens": 3},
                        "prompt_cache_hit_tokens": 4,
                    },
                ),
            )
        ]
    )
    result = await make(relay).chat(
        ChatRequest(model="deepseek-chat", system="你是助手", messages=[Message("user", "hi")])
    )

    assert result.content == "你好，世界"
    assert result.reasoning == "先想一想"
    assert result.finish_reason == "stop"
    assert result.model == "deepseek-chat"
    assert result.usage.prompt_tokens == 11
    assert result.usage.completion_tokens == 5
    assert result.usage.reasoning_tokens == 3
    assert result.usage.cached_tokens == 4
    assert result.ttft_ms is not None and result.ttft_ms <= result.latency_ms

    body = relay.bodies()[0]
    assert body["stream"] is True
    assert body["stream_options"] == {"include_usage": True}
    assert body["messages"][0] == {"role": "system", "content": "你是助手"}
    assert str(relay.requests[0].url) == BASE_URL + "/v1/chat/completions"


async def test_stream_tool_call_fragments_are_joined():
    relay = FakeTextRelay(
        responses=[
            (
                200,
                openai_stream(
                    "",
                    tool_calls=[{"name": "get_weather", "arguments": {"city": "杭州"}}],
                    finish="tool_calls",
                ),
            )
        ]
    )
    result = await make(relay).chat(
        ChatRequest(
            model="m",
            messages=[Message("user", "杭州天气")],
            tools=[WEATHER],
            tool_choice="required",
        )
    )

    assert result.finish_reason == "tool_calls"
    assert len(result.tool_calls) == 1
    call = result.tool_calls[0]
    assert call.name == "get_weather"
    assert call.id == "call_0"
    assert call.arguments == {"city": "杭州"}

    body = relay.bodies()[0]
    assert body["tool_choice"] == "required"
    assert body["tools"][0]["function"]["name"] == "get_weather"


async def test_tool_round_trip_messages():
    relay = FakeTextRelay(responses=[(200, openai_stream("杭州晴"))])
    call = ToolCall(
        name="get_weather", arguments={"city": "杭州"}, raw_arguments='{"city":"杭州"}', id="c1"
    )
    await make(relay).chat(
        ChatRequest(
            model="m",
            messages=[
                Message("user", "杭州天气"),
                Message("assistant", "", tool_calls=[call]),
                Message("tool", "晴 25 度", tool_call_id="c1"),
            ],
            tools=[WEATHER],
            tool_choice="get_weather",
        )
    )
    body = relay.bodies()[0]
    assert body["messages"][1]["tool_calls"][0]["function"]["arguments"] == '{"city":"杭州"}'
    assert body["messages"][2] == {"role": "tool", "tool_call_id": "c1", "content": "晴 25 度"}
    assert body["tool_choice"] == {"type": "function", "function": {"name": "get_weather"}}


async def test_invalid_tool_arguments_kept_raw():
    relay = FakeTextRelay(
        responses=[
            (
                200,
                {
                    "model": "m",
                    "choices": [
                        {
                            "message": {
                                "content": None,
                                "tool_calls": [
                                    {"id": "x", "function": {"name": "f", "arguments": "{city:"}}
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 2},
                },
            )
        ]
    )
    result = await make(relay, stream=False).chat(
        ChatRequest(model="m", messages=[Message("user", "x")])
    )
    assert result.tool_calls[0].arguments is None
    assert result.tool_calls[0].raw_arguments == "{city:"
    assert result.ttft_ms is None
    assert relay.bodies()[0]["stream"] is False
    assert "stream_options" not in relay.bodies()[0]


async def test_reasoning_switch_comes_from_provider_config():
    relay = FakeTextRelay(responses=[(200, openai_stream("ok"))])
    adapter = make(relay, reasoning_on={"thinking": {"type": "enabled"}})
    await adapter.chat(ChatRequest(model="glm", messages=[Message("user", "x")], reasoning=True))
    await adapter.chat(ChatRequest(model="glm", messages=[Message("user", "x")], reasoning=False))
    on, off = relay.bodies()
    assert on["thinking"] == {"type": "enabled"}
    assert "thinking" not in off


async def test_custom_path_and_auth_header():
    relay = FakeTextRelay(
        responses=[(200, openai_stream("ok"))], auth_header="api-key", auth_value=API_KEY
    )
    adapter = make(
        relay, task_path="/openai/v2/chat/completions", auth_header="api-key", auth_prefix=""
    )
    await adapter.chat(ChatRequest(model="m", messages=[Message("user", "x")]))
    assert relay.requests[0].url.path == "/openai/v2/chat/completions"


@pytest.mark.parametrize(
    ("status", "code", "retryable"),
    [
        (401, "PROVIDER_AUTH", False),
        (402, "PROVIDER_QUOTA", False),
        (429, "PROVIDER_RATE_LIMIT", True),
        (500, "PROVIDER_ERROR", True),
        (400, "PROVIDER_PARAMETER", False),
    ],
)
async def test_http_errors_are_normalized(status, code, retryable):
    relay = FakeTextRelay(responses=[(status, {"error": {"message": "boom"}})])
    with pytest.raises(ProviderError) as exc:
        await make(relay).chat(ChatRequest(model="m", messages=[Message("user", "x")]))
    assert exc.value.code == code
    assert exc.value.retryable is retryable


async def test_error_inside_stream_raises():
    from tests.fakes_text import sse

    relay = FakeTextRelay(
        responses=[(200, sse([("", {"error": {"message": "upstream overloaded"}})]))]
    )
    with pytest.raises(ProviderError, match="overloaded"):
        await make(relay).chat(ChatRequest(model="m", messages=[Message("user", "x")]))


async def test_probe_lists_models():
    relay = FakeTextRelay(models=["deepseek-chat", "deepseek-reasoner"])
    result = await make(relay).probe()
    assert result["ok"] is True
    assert result["models"] == ["deepseek-chat", "deepseek-reasoner"]
    assert relay.requests[0].url.path == "/v1/models"


async def test_probe_falls_back_to_tiny_chat_when_no_models_endpoint():
    relay = FakeTextRelay(models=None, responses=[(200, openai_stream("hi"))])
    result = await make(relay).probe(model="deepseek-chat")
    assert result["ok"] is True
    assert relay.bodies()[0]["max_tokens"] == 16


async def test_probe_bad_key_raises_auth():
    relay = FakeTextRelay(auth_value="Bearer other")
    with pytest.raises(ProviderError) as exc:
        await make(relay).probe()
    assert exc.value.code == "PROVIDER_AUTH"


@pytest.mark.parametrize(("tokens", "expected"), [(64, "length"), (40, "other")])
async def test_missing_finish_reason_at_cap_counts_as_length(tokens, expected):
    # 有的中转输出到上限时不给结束原因：输出 token 到了上限才按截断算
    relay = FakeTextRelay(
        responses=[(200, openai_stream("半截", finish=None, usage={"completion_tokens": tokens}))]
    )
    result = await make(relay).chat(
        ChatRequest(model="deepseek-chat", messages=[Message("user", "hi")], max_tokens=64)
    )
    assert result.finish_reason == expected
