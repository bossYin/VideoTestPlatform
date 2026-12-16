"""适配器测试：请求体拼装、错误归一化、与模拟中转站的往返。"""

from __future__ import annotations

import httpx
import pytest

from app.adapters.ark import extract_error
from app.adapters.base import ProviderConfig, ProviderError, Reference, SubmitRequest
from app.adapters.openai_video import OpenAIVideoAdapter, size_for
from app.adapters.registry import build_adapter, capabilities

from .fakes import API_KEY, BASE_URL, VIDEO_URL, FakeRelay


def make_config(protocol: str = "ark", key: str = API_KEY, **extra) -> ProviderConfig:
    return ProviderConfig(
        id=1, name="fake", base_url=BASE_URL, api_key=key, protocol=protocol, extra=extra
    )


def make_request(**kwargs) -> SubmitRequest:
    params = {"prompt": "a cat", "upstream_model": "seedance-fake", "duration": 5}
    params.update(kwargs)
    return SubmitRequest(**params)


# ---------------- 错误归一化 ----------------


@pytest.mark.parametrize(
    ("status", "body", "code", "retryable"),
    [
        (
            400,
            {"error": {"code": "SensitiveContentDetected", "message": "x"}},
            "PROVIDER_MODERATION",
            False,
        ),
        (
            429,
            {"error": {"code": "RateLimitExceeded", "message": "x"}},
            "PROVIDER_RATE_LIMIT",
            True,
        ),
        (401, {"error": {"message": "bad key"}}, "PROVIDER_AUTH", False),
        (402, {}, "PROVIDER_QUOTA", False),
        (413, {}, "PROVIDER_PARAMETER", False),
        (429, {}, "PROVIDER_RATE_LIMIT", True),
        (502, {}, "PROVIDER_ERROR", True),
        (418, {}, "HTTP_418", False),
    ],
)
def test_extract_error_maps_upstream_errors(status, body, code, retryable):
    resp = httpx.Response(status, json=body)
    got_code, message, got_retryable = extract_error(resp)
    assert (got_code, got_retryable) == (code, retryable)
    assert isinstance(message, str)


def test_extract_error_handles_non_json_body():
    resp = httpx.Response(500, text="<html>gateway down</html>")
    code, message, retryable = extract_error(resp)
    assert code == "PROVIDER_ERROR" and retryable
    assert "gateway down" in message


# ---------------- 鉴权头 ----------------


def test_default_auth_header_is_bearer():
    adapter = build_adapter(make_config(), http=None)
    assert adapter.headers()["Authorization"] == f"Bearer {API_KEY}"


def test_custom_auth_header_and_empty_prefix():
    adapter = build_adapter(make_config(auth_header="X-Api-Key", auth_prefix=""), http=None)
    headers = adapter.headers()
    assert headers["X-Api-Key"] == API_KEY
    assert "Authorization" not in headers


def test_unknown_protocol_is_rejected():
    with pytest.raises(ValueError):
        build_adapter(make_config(protocol="nope"), http=None)


def test_capabilities_override_protocol_defaults():
    assert capabilities("baidu_vod", {})["supports_image_ref"] is False
    assert capabilities("baidu_vod", {"supports_image_ref": True})["supports_image_ref"] is True


# ---------------- 方舟兼容协议 ----------------


async def test_ark_submit_and_poll_roundtrip():
    relay = FakeRelay()
    async with relay.client() as http:
        adapter = build_adapter(make_config(), http)
        ref = Reference(
            kind="image", role="reference_image", url="data:image/png;base64," + "A" * 500
        )
        result = await adapter.submit(make_request(references=[ref], seed=7, resolution="720p"))

        body = relay.tasks[result.task_id].body
        assert body["model"] == "seedance-fake"
        assert body["seed"] == 7 and body["resolution"] == "720p"
        assert body["content"][1]["image_url"]["url"].startswith("data:image/png")
        # 落库的请求体要把 data URL 截断，不能把整张图写进数据库
        stored = adapter.last_request["content"][1]["image_url"]["url"]
        assert len(stored) < 100 and "chars" in stored

        states = [(await adapter.poll(result.task_id)).state for _ in range(3)]
        assert states == ["queued", "running", "succeeded"]
        final = await adapter.poll(result.task_id)
        assert final.video_url == VIDEO_URL
        assert final.usage["total_tokens"] == 108900


async def test_ark_poll_failed_task_reports_upstream_error():
    relay = FakeRelay(
        states=["failed"],
        fail_error={"code": "OutputVideoSensitiveContentDetected", "message": "nope"},
    )
    async with relay.client() as http:
        adapter = build_adapter(make_config(), http)
        task = await adapter.submit(make_request())
        poll = await adapter.poll(task.task_id)
    assert poll.state == "failed"
    assert poll.error_code == "OutputVideoSensitiveContentDetected"


async def test_ark_submit_rate_limit_is_retryable():
    relay = FakeRelay(submit_errors=[429])
    async with relay.client() as http:
        adapter = build_adapter(make_config(), http)
        with pytest.raises(ProviderError) as info:
            await adapter.submit(make_request())
    assert info.value.code == "PROVIDER_RATE_LIMIT"
    assert info.value.retryable


async def test_ark_probe_ok_and_bad_key():
    relay = FakeRelay()
    async with relay.client() as http:
        ok = await build_adapter(make_config(), http).probe()
        assert ok["ok"] is True
        with pytest.raises(ProviderError) as info:
            await build_adapter(make_config(key="wrong-key-123"), http).probe()  # gitleaks:allow
    assert info.value.code == "PROVIDER_AUTH"


async def test_baidu_uses_fixed_path_even_if_task_path_configured():
    adapter = build_adapter(make_config(protocol="baidu_vod", task_path="/custom"), http=None)
    assert adapter.task_path() == "/async/seedance/api/v3/contents/generations/tasks"


# ---------------- OpenAI 视频协议 ----------------


@pytest.mark.parametrize(
    ("ratio", "resolution", "expected"),
    [
        ("16:9", "720p", "1280x720"),
        ("9:16", "720p", "720x1280"),
        ("1:1", "1080p", "1080x1080"),
        ("21:9", "480p", "1120x480"),
        ("16:9", None, None),
        ("bad", "720p", None),
        ("0:9", "720p", None),
    ],
)
def test_size_for(ratio, resolution, expected):
    assert size_for(ratio, resolution) == expected


def test_openai_text_mode_body():
    adapter = OpenAIVideoAdapter(make_config("openai_video"), http=None)
    body = adapter._build_body(make_request(ratio="16:9", resolution="720p", duration=8))
    assert body == {"model": "seedance-fake", "prompt": "a cat", "seconds": "8", "size": "1280x720"}


def test_openai_image_mode_uses_first_frame():
    adapter = OpenAIVideoAdapter(make_config("openai_video"), http=None)
    ref = Reference(kind="image", role="first_frame", url="https://img.test/a.png")
    body = adapter._build_body(make_request(references=[ref]))
    assert body["input_reference"] == {"image_url": "https://img.test/a.png"}


def test_openai_image_mode_rejects_last_frame():
    adapter = OpenAIVideoAdapter(make_config("openai_video"), http=None)
    refs = [
        Reference(kind="image", role="first_frame", url="https://img.test/a.png"),
        Reference(kind="image", role="last_frame", url="https://img.test/b.png"),
    ]
    with pytest.raises(ProviderError):
        adapter._build_body(make_request(references=refs))


def test_openai_reference_mode_body():
    adapter = OpenAIVideoAdapter(make_config("openai_video"), http=None)
    refs = [
        Reference(kind="image", role="reference_image", url="https://img.test/a.png"),
        Reference(kind="video", role="reference_video", url="https://vid.test/a.mp4"),
    ]
    body = adapter._build_body(make_request(references=refs, duration=7, ratio="9:16"))
    assert body["duration"] == "7s" and body["aspect_ratio"] == "9:16"
    assert body["reference_image_urls"] == ["https://img.test/a.png"]
    assert body["reference_video_urls"] == ["https://vid.test/a.mp4"]
    assert "seconds" not in body


async def test_openai_submit_sends_idempotency_key_and_polls():
    relay = FakeRelay(states=["running", "succeeded"])
    async with relay.client() as http:
        adapter = build_adapter(make_config("openai_video"), http)
        task = await adapter.submit(make_request(idempotency_key="idem-123"))
        assert relay.requests[-1].headers["Idempotency-Key"] == "idem-123"
        assert (await adapter.poll(task.task_id)).state == "running"
        done = await adapter.poll(task.task_id)
    assert done.state == "succeeded"
    assert done.video_url == f"{BASE_URL}/v1/videos/{task.task_id}/content"
    # 下载成片要带鉴权，但不带 JSON 的 Content-Type
    headers = adapter.download_headers()
    assert headers["Authorization"] == f"Bearer {API_KEY}" and "Content-Type" not in headers


async def test_openai_probe_lists_models():
    relay = FakeRelay()
    async with relay.client() as http:
        result = await build_adapter(make_config("openai_video"), http).probe()
    assert result["ok"] and result["models"] == ["seedance-fake", "sora-fake"]
