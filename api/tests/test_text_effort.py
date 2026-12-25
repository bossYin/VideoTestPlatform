"""思考强度和思考预算：三种协议的请求体、模型配置，以及建批次时写进请求。"""

from __future__ import annotations

from types import SimpleNamespace

from sqlalchemy import select

from app.models.orm import ProviderModel, TextJob
from app.textbench.adapters.anthropic_messages import AnthropicMessagesAdapter
from app.textbench.adapters.base import ChatRequest, Message
from app.textbench.adapters.openai_chat import OpenAIChatAdapter
from app.textbench.adapters.openai_responses import OpenAIResponsesAdapter
from app.textbench.probes.base import apply_effort, request_from_json, request_to_json
from app.textbench.suite import ProbeItem

from .test_text_batches import create, setup_channels


def req(**extra) -> ChatRequest:
    return ChatRequest(model="m", messages=[Message("user", "hi")], max_tokens=4096, **extra)


def body(cls, request: ChatRequest) -> dict:
    return cls(SimpleNamespace(extra={}), None).build_body(request)


def test_request_bodies():
    high = req(reasoning_effort="high")
    assert body(OpenAIChatAdapter, high)["reasoning_effort"] == "high"
    assert body(OpenAIResponsesAdapter, high)["reasoning"] == {"effort": "high"}
    out = body(AnthropicMessagesAdapter, high)
    assert out["thinking"] == {"type": "enabled", "budget_tokens": 16384}
    assert out["max_tokens"] == 16384 + 4096
    # 预算优先于强度
    out = body(AnthropicMessagesAdapter, req(reasoning_effort="low", reasoning_budget=3000))
    assert out["thinking"]["budget_tokens"] == 3000 and out["max_tokens"] == 4096
    # 没设、不思考、题目明确关闭思考时都不带
    for r in (req(), req(reasoning_effort="high", reasoning=False)):
        assert "reasoning_effort" not in body(OpenAIChatAdapter, r)
        assert "reasoning" not in body(OpenAIResponsesAdapter, r)
        assert "thinking" not in body(AnthropicMessagesAdapter, r)
    assert "thinking" not in body(AnthropicMessagesAdapter, req(reasoning_effort="none"))


def test_apply_effort():
    model = SimpleNamespace(reasoning_effort="low", reasoning_budget=2048)

    def use(category="code", **data):
        request = apply_effort(ProbeItem("x", category, data), model, req())
        return request.reasoning_effort, request.reasoning_budget

    assert use() == ("low", 2048)
    assert use(reasoning_effort="max") == ("max", 2048)
    assert use("fingerprint", kind="reasoning") == ("low", 2048)
    assert use("fingerprint", kind="tokenizer") == ("", None)
    saved = request_to_json(apply_effort(ProbeItem("x", "code", {}), model, req()))
    assert request_from_json(saved).reasoning_effort == "low"
    assert "reasoning_effort" not in request_to_json(req())


async def test_model_setting_reaches_requests(admin_client, session):
    ids = await setup_channels(admin_client)
    url = f"/api/models/{ids['target']}"
    resp = await admin_client.patch(
        url, json={"supports_reasoning": False, "reasoning_effort": "high"}
    )
    assert resp.status_code == 422 and "支持思考" in resp.json()["error"]["message"]
    assert (await admin_client.patch(url, json={"reasoning_effort": "huge"})).status_code == 422
    saved = {"supports_reasoning": True, "reasoning_effort": "high", "reasoning_budget": 4096}
    resp = await admin_client.patch(url, json=saved)
    assert resp.status_code == 200, resp.text
    assert resp.json()["reasoning_effort"] == "high" and resp.json()["reasoning_budget"] == 4096

    resp = await create(admin_client, [ids["target"], ids["ref"]], suite_id="default")
    assert resp.status_code == 201, resp.text
    batch = resp.json()["batch_id"]
    jobs = (await session.scalars(select(TextJob).where(TextJob.batch_id == batch))).all()
    for job in jobs:
        kind = job.probe_id.split("/")[1]
        expected = job.provider_model_id == ids["target"] and (
            job.category != "fingerprint" or "reason" in kind
        )
        assert (job.request_json.get("reasoning_effort") == "high") is expected, job.probe_id
    report = (await admin_client.get(f"/api/text/batches/{batch}")).json()
    efforts = {c["provider_model_id"]: c["reasoning_effort"] for c in report["channels"]}
    assert efforts == {ids["target"]: "high", ids["ref"]: ""}

    # 可以清空
    resp = await admin_client.patch(url, json={"reasoning_effort": None, "reasoning_budget": None})
    assert resp.json()["reasoning_effort"] is None
    model = await session.get(ProviderModel, ids["target"], populate_existing=True)
    assert model.reasoning_budget is None
