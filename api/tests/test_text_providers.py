"""文本平台的管理接口：协议登记、按模态筛选、鉴权默认值、连通测试。"""

from __future__ import annotations

import httpx

from app.routers import providers as providers_router

from .fakes_text import API_KEY, BASE_URL, FakeTextRelay, openai_stream
from .test_api import create_provider


async def create_text_provider(client: httpx.AsyncClient, **overrides) -> dict:
    payload = {
        "name": "文本中转",
        "protocol": "openai_chat",
        "base_url": BASE_URL,
        "api_key": API_KEY,
    }
    payload.update(overrides)
    resp = await client.post("/api/providers", json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()


def use_relay(monkeypatch, relay: FakeTextRelay) -> None:
    """让连通测试接口里新建的 httpx 客户端走模拟中转站。"""
    real = httpx.AsyncClient
    monkeypatch.setattr(
        providers_router.httpx,
        "AsyncClient",
        lambda **_: real(transport=httpx.MockTransport(relay.handler)),
    )


async def test_text_protocols_are_listed(admin_client):
    protocols = {p["key"]: p for p in (await admin_client.get("/api/providers/protocols")).json()}
    assert protocols["openai_chat"]["modality"] == "text"
    assert protocols["anthropic_messages"]["default_auth_header"] == "x-api-key"
    assert protocols["ark"]["modality"] == "video"


async def test_filter_providers_by_modality(admin_client):
    await create_provider(admin_client)
    await create_text_provider(admin_client)

    everything = (await admin_client.get("/api/providers")).json()
    video = (await admin_client.get("/api/providers?modality=video")).json()
    text = (await admin_client.get("/api/providers?modality=text")).json()

    assert len(everything) == 2
    assert [p["protocol"] for p in video] == ["ark"]
    assert [p["protocol"] for p in text] == ["openai_chat"]
    assert text[0]["modality"] == "text"
    assert text[0]["task_path"] == "/v1/chat/completions"


async def test_anthropic_defaults_to_x_api_key(admin_client):
    provider = await create_text_provider(admin_client, protocol="anthropic_messages")
    assert provider["auth_header"] == "x-api-key"
    assert provider["auth_prefix"] == ""


async def test_text_options_are_saved(admin_client):
    provider = await create_text_provider(
        admin_client, stream=False, reasoning_on={"thinking": {"type": "enabled"}}
    )
    assert provider["stream"] is False
    assert provider["reasoning_on"] == {"thinking": {"type": "enabled"}}

    resp = await admin_client.patch(f"/api/providers/{provider['id']}", json={"stream": True})
    assert resp.json()["stream"] is True
    assert resp.json()["reasoning_on"] == {"thinking": {"type": "enabled"}}


async def test_cannot_switch_between_video_and_text(admin_client):
    provider = await create_text_provider(admin_client)
    resp = await admin_client.patch(f"/api/providers/{provider['id']}", json={"protocol": "ark"})
    assert resp.status_code == 422

    resp = await admin_client.patch(
        f"/api/providers/{provider['id']}", json={"protocol": "anthropic_messages"}
    )
    assert resp.status_code == 200


async def test_probe_text_provider_lists_models(admin_client, monkeypatch):
    relay = FakeTextRelay(models=["deepseek-chat", "deepseek-reasoner"])
    use_relay(monkeypatch, relay)
    provider = await create_text_provider(admin_client)

    resp = await admin_client.post(f"/api/providers/{provider['id']}/probe")
    assert resp.status_code == 200, resp.text
    assert resp.json()["ok"] is True
    assert resp.json()["models"] == ["deepseek-chat", "deepseek-reasoner"]


async def test_probe_text_provider_falls_back_to_first_model(admin_client, monkeypatch):
    relay = FakeTextRelay(models=None, responses=[(200, openai_stream("hi"))])
    use_relay(monkeypatch, relay)
    provider = await create_text_provider(admin_client)
    resp = await admin_client.post(
        f"/api/providers/{provider['id']}/models",
        json={"alias": "ds", "upstream_model": "deepseek-chat"},
    )
    assert resp.status_code == 201, resp.text

    resp = await admin_client.post(f"/api/providers/{provider['id']}/probe")
    assert resp.json()["ok"] is True
    assert relay.bodies()[0]["model"] == "deepseek-chat"


async def test_probe_text_provider_bad_key(admin_client, monkeypatch):
    relay = FakeTextRelay(auth_value="Bearer someone-else")
    use_relay(monkeypatch, relay)
    provider = await create_text_provider(admin_client)
    resp = await admin_client.post(f"/api/providers/{provider['id']}/probe")
    assert resp.status_code == 502
    assert resp.json()["error"]["code"] == "PROVIDER_AUTH"
