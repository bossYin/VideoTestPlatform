"""openai_responses 适配器：input 条目构造、事件流解析、工具调用、截断与错误。"""

from __future__ import annotations

import pytest

from app.adapters.base import ProviderConfig, ProviderError
from app.textbench.adapters.base import ChatRequest, Message, Tool, ToolCall
from app.textbench.adapters.openai_responses import OpenAIResponsesAdapter
from tests.fakes_text import (
    API_KEY,
    BASE_URL,
    FakeTextRelay,
    responses_payload,
    responses_stream,
    sse,
)

WEATHER = Tool(
    name="get_weather",
    description="查询天气",
    parameters={"type": "object", "properties": {"city": {"type": "string"}}},
)


def make(relay: FakeTextRelay, **extra) -> OpenAIResponsesAdapter:
    config = ProviderConfig(
        id=1, name="t", base_url=BASE_URL, api_key=API_KEY, protocol="openai_responses", extra=extra
    )
    return OpenAIResponsesAdapter(config, relay.client())


async def test_stream_text_reasoning_and_usage():
    usage = {
        "input_tokens": 30,
        "input_tokens_details": {"cached_tokens": 10},
        "output_tokens": 9,
        "output_tokens_details": {"reasoning_tokens": 4},
    }
    relay = FakeTextRelay(
        responses=[(200, responses_stream("你好，世界", reasoning="想一想", usage=usage))]
    )
    result = await make(relay).chat(
        ChatRequest(
            model="deepseek/deepseek-flash", system="你是助手", messages=[Message("user", "hi")]
        )
    )
    assert result.content == "你好，世界"
    assert result.reasoning == "想一想"
    assert result.finish_reason == "stop"
    assert result.model == "deepseek/deepseek-flash"
    assert (result.usage.prompt_tokens, result.usage.completion_tokens) == (30, 9)
    assert (result.usage.cached_tokens, result.usage.reasoning_tokens) == (10, 4)
    assert result.ttft_ms is not None

    assert relay.requests[0].url.path == "/v1/responses"
    body = relay.bodies()[0]
    assert body["instructions"] == "你是助手"
    assert body["input"] == [{"role": "user", "content": "hi"}]
    assert body["max_output_tokens"] == 1024
    assert body["store"] is False
    assert body["stream"] is True


async def test_stream_function_call():
    relay = FakeTextRelay(
        responses=[
            (
                200,
                responses_stream(
                    "", tool_calls=[{"name": "get_weather", "arguments": {"city": "杭州"}}]
                ),
            )
        ]
    )
    result = await make(relay).chat(
        ChatRequest(
            model="m",
            messages=[Message("user", "杭州天气")],
            tools=[WEATHER],
            tool_choice="get_weather",
        )
    )
    assert result.finish_reason == "tool_calls"
    call = result.tool_calls[0]
    assert (call.id, call.name, call.arguments) == ("call_0", "get_weather", {"city": "杭州"})
    body = relay.bodies()[0]
    assert body["tools"][0] == {
        "type": "function",
        "name": "get_weather",
        "description": "查询天气",
        "parameters": WEATHER.parameters,
    }
    assert body["tool_choice"] == {"type": "function", "name": "get_weather"}


async def test_tool_round_trip_items():
    relay = FakeTextRelay(responses=[(200, responses_stream("杭州晴"))])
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
        )
    )
    assert relay.bodies()[0]["input"] == [
        {"role": "user", "content": "杭州天气"},
        {
            "type": "function_call",
            "call_id": "c1",
            "name": "get_weather",
            "arguments": '{"city":"杭州"}',
        },
        {"type": "function_call_output", "call_id": "c1", "output": "晴 25 度"},
    ]


async def test_gateway_without_deltas_uses_final_response():
    relay = FakeTextRelay(responses=[(200, responses_stream("一次性给出", deltas=False))])
    result = await make(relay).chat(ChatRequest(model="m", messages=[Message("user", "x")]))
    assert result.content == "一次性给出"
    assert result.finish_reason == "stop"


async def test_incomplete_max_tokens_is_length():
    relay = FakeTextRelay(
        responses=[
            (
                200,
                responses_stream(
                    "被截", status="incomplete", incomplete_reason="max_output_tokens"
                ),
            )
        ]
    )
    result = await make(relay).chat(ChatRequest(model="m", messages=[Message("user", "x")]))
    assert result.finish_reason == "length"


async def test_non_stream_response():
    relay = FakeTextRelay(
        responses=[
            (
                200,
                responses_payload("ok", reasoning="r", tool_calls=[{"name": "f", "arguments": {}}]),
            )
        ]
    )
    result = await make(relay, stream=False).chat(
        ChatRequest(model="m", messages=[Message("user", "x")])
    )
    assert result.content == "ok"
    assert result.reasoning == "r"
    assert result.tool_calls[0].arguments == {}
    assert result.finish_reason == "tool_calls"
    assert result.ttft_ms is None
    assert relay.bodies()[0]["stream"] is False


async def test_failed_response_raises():
    relay = FakeTextRelay(
        responses=[
            (
                200,
                sse(
                    [
                        (
                            "response.failed",
                            {
                                "type": "response.failed",
                                "response": {
                                    "status": "failed",
                                    "error": {"message": "model overloaded"},
                                },
                            },
                        )
                    ]
                ),
            )
        ]
    )
    with pytest.raises(ProviderError, match="overloaded"):
        await make(relay).chat(ChatRequest(model="m", messages=[Message("user", "x")]))


async def test_reasoning_switch_from_config():
    relay = FakeTextRelay(responses=[(200, responses_stream("ok"))])
    adapter = make(relay, reasoning_on={"reasoning": {"effort": "high"}})
    await adapter.chat(ChatRequest(model="m", messages=[Message("user", "x")], reasoning=True))
    assert relay.bodies()[0]["reasoning"] == {"effort": "high"}


async def test_http_error_normalized():
    relay = FakeTextRelay(responses=[(429, {"error": {"message": "slow down"}})])
    with pytest.raises(ProviderError) as exc:
        await make(relay).chat(ChatRequest(model="m", messages=[Message("user", "x")]))
    assert exc.value.code == "PROVIDER_RATE_LIMIT"
    assert exc.value.retryable is True


async def test_probe_models_path_and_fallback():
    relay = FakeTextRelay(models=["deepseek/deepseek-flash"])
    result = await make(relay).probe()
    assert result["models"] == ["deepseek/deepseek-flash"]
    assert relay.requests[0].url.path == "/v1/models"

    relay = FakeTextRelay(models=None, responses=[(200, responses_stream("hi"))])
    adapter = make(relay, task_path="/mr/v1/responses")
    assert (await adapter.probe(model="deepseek/deepseek-flash"))["ok"] is True
    assert relay.requests[0].url.path == "/mr/v1/models"
    assert relay.bodies()[0]["max_output_tokens"] == 16


async def test_base_url_ending_with_v1_is_not_doubled():
    relay = FakeTextRelay(models=["m"], responses=[(200, responses_stream("ok"))])
    config = ProviderConfig(
        id=1, name="t", base_url=BASE_URL + "/v1/", api_key=API_KEY, protocol="openai_responses"
    )
    adapter = OpenAIResponsesAdapter(config, relay.client())
    await adapter.probe()
    await adapter.chat(ChatRequest(model="m", messages=[Message("user", "x")]))
    assert [r.url.path for r in relay.requests] == ["/v1/models", "/v1/responses"]


async def test_probe_html_200_is_not_success():
    """地址填错时网关常返回网页控制台（200 + HTML），不能当作连通成功。"""
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, text="<!doctype html><html></html>", headers={"content-type": "text/html"}
        )

    config = ProviderConfig(
        id=1, name="t", base_url=BASE_URL, api_key=API_KEY, protocol="openai_responses"
    )
    adapter = OpenAIResponsesAdapter(
        config, httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    result = await adapter.probe()
    assert result["ok"] is False
    assert result["code"] == "UNEXPECTED_RESPONSE"
    assert "text/html" in result["message"]
