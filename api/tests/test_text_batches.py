"""文本测评端到端：建批次 → 领取 → 调用模拟中转站 → 判分 → 报告。"""

from __future__ import annotations

import asyncio
import itertools
import re
import shutil
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models.orm import Batch, TextJob
from app.textbench.probes.tools import ideal_results
from app.textbench.runner import claim_text_one, recover_stale_text, run_text_job
from app.textbench.suite import BUILTIN_DIR, get_suite

from .fakes_text import API_KEY, FakeTextRelay, RelayRouter, openai_stream

# 指纹相关的用例只用指纹题，避免每个用例都跑一遍代码题沙箱
FP_SUITE = "fp-only"
REF_HOST = "ref.test"


@pytest.fixture(autouse=True, scope="module")
def fingerprint_only_suite():
    root = Path(settings.data_dir) / "suites" / FP_SUITE
    root.mkdir(parents=True, exist_ok=True)
    shutil.copy(BUILTIN_DIR / "default" / "fingerprint.yaml", root / "fingerprint.yaml")
    (root / "suite.yaml").write_text(
        "name: 仅指纹\ntiers:\n  quick:\n    categories:\n"
        "      fingerprint: {count: all, samples: 1}\n",
        encoding="utf-8",
    )
    yield
    shutil.rmtree(root, ignore_errors=True)


TARGET_HOST = "target.test"


def prompt_of(body: dict) -> str:
    return "".join(m.get("content") or "" for m in body["messages"])


def make_responder(*, inject: int = 0, fixed_story: bool = False, fail_first: int = 0):
    """模拟一个 openai_chat 中转：prompt_tokens = 字符数 + inject；开放题按需每次不同。"""
    counter = itertools.count()
    failures = itertools.count()

    def respond(body: dict):
        if next(failures) < fail_first:
            return 429, {"error": {"message": "slow down"}}
        prompt = prompt_of(body)
        n = next(counter)
        text = "固定的故事" if fixed_story else f"故事 {n}"
        usage = {"prompt_tokens": len(prompt) + inject, "completion_tokens": 5}
        return 200, openai_stream(text, model=body["model"], usage=usage)

    return respond


async def setup_channels(client, *, with_reference: bool = True) -> dict[str, int]:
    ids: dict[str, int] = {}
    for key, host, is_ref in (("ref", REF_HOST, True), ("target", TARGET_HOST, False)):
        if key == "ref" and not with_reference:
            continue
        resp = await client.post(
            "/api/providers",
            json={
                "name": f"平台 {key}",
                "protocol": "openai_chat",
                "base_url": f"https://{host}",
                "api_key": API_KEY,
                "concurrency": 2,
            },
        )
        assert resp.status_code == 201, resp.text
        model = {
            "alias": f"ds-{key}",
            "upstream_model": "deepseek-chat",
            "canonical_model": "deepseek-v3",
            "price_input": 2,
            "price_output": 8,
        }
        if is_ref:
            model.update(is_reference=True, reference_tier="A")
        resp = await client.post(f"/api/providers/{resp.json()['id']}/models", json=model)
        assert resp.status_code == 201, resp.text
        ids[key] = resp.json()["id"]
    return ids


async def run_all(router: RelayRouter, session, max_rounds: int = 200) -> None:
    async with router.client() as http:
        for _ in range(max_rounds):
            claim = await claim_text_one(session, "w_test")
            if claim is None:
                return
            await run_text_job(claim, http, asyncio.Semaphore(1))
    raise AssertionError("队列没有跑完")


async def create(client, model_ids, **overrides):
    payload = {"name": "指纹测试", "model_ids": model_ids, "suite_id": FP_SUITE, "tier": "quick"}
    payload.update(overrides)
    return await client.post("/api/text/batches", json=payload)


async def test_targets_group_by_canonical_with_reference(admin_client):
    ids = await setup_channels(admin_client)
    groups = (await admin_client.get("/api/text/targets")).json()
    assert len(groups) == 1
    assert groups[0]["canonical_model"] == "deepseek-v3"
    assert groups[0]["reference"]["provider_model_id"] == ids["ref"]
    assert groups[0]["reference"]["tier"] == "A"


async def test_suites_endpoint(admin_client, tmp_path, monkeypatch):
    # 没有私有题库时列出内置题库（本地 data/ 里有正式题库时内置题库会被隐藏）
    monkeypatch.setattr(settings, "data_dir", str(tmp_path))
    suites = (await admin_client.get("/api/text/suites")).json()
    default = next(s for s in suites if s["id"] == "default")
    assert default["builtin"] is True
    assert {t["key"] for t in default["tiers"]} == {"quick", "full", "draw", "calibrate"}


async def test_batch_runs_only_selected_channels(admin_client):
    ids = await setup_channels(admin_client)
    # 只勾目标通道：不再自动带参照
    data = (await create(admin_client, [ids["target"]])).json()
    assert data["channels"] == 1
    assert data["references"] == 0
    assert data["job_count"] == 6 + 3
    # 勾上参照通道：它就是在跑原厂基准
    resp = await create(admin_client, [ids["target"], ids["ref"]])
    assert resp.status_code == 201, resp.text
    data = resp.json()
    # 两个通道 × (6 道分词题 + 缓存题 3 次)；模型不支持思考，思考题跳过
    assert data["channels"] == 2
    assert data["references"] == 1
    assert data["job_count"] == 2 * (6 + 3)
    assert data["estimated_cost"] > 0


async def test_fingerprint_detects_injected_prompt_and_cache(admin_client, session):
    ids = await setup_channels(admin_client)
    batch_id = (await create(admin_client, [ids["target"], ids["ref"]])).json()["batch_id"]
    router = RelayRouter(
        {
            REF_HOST: FakeTextRelay(responder=make_responder()),
            TARGET_HOST: FakeTextRelay(responder=make_responder(inject=7, fixed_story=True)),
        }
    )
    await run_all(router, session)

    report = (await admin_client.get(f"/api/text/batches/{batch_id}")).json()
    assert report["status"] == "done"
    assert report["finished_jobs"] == report["total_jobs"]
    channels = {c["provider_model_id"]: c for c in report["channels"]}

    target = channels[ids["target"]]
    assert target["compared_with"]["tier"] == "A"
    assert target["fingerprint"]["tokenizer"]["status"] == "offset"
    assert target["fingerprint"]["tokenizer"]["offset"] == 7
    assert target["fingerprint"]["cache"]["status"] == "suspect"
    assert target["fingerprint"]["level"] == "warn"
    assert target["perf"]["succeeded"] == 9
    assert target["perf"]["ttft_p50_ms"] is not None
    assert target["usage_check"]["status"] in ("ok", "warn")

    reference = channels[ids["ref"]]
    assert reference["is_reference"] is True
    assert reference["compared_with"] is None
    assert reference["fingerprint"]["tokenizer"]["status"] == "no_reference"
    assert reference["fingerprint"]["cache"]["status"] == "ok"


async def test_identical_channel_matches_reference(admin_client, session):
    ids = await setup_channels(admin_client)
    batch_id = (await create(admin_client, [ids["target"], ids["ref"]])).json()["batch_id"]
    router = RelayRouter(
        {
            REF_HOST: FakeTextRelay(responder=make_responder()),
            TARGET_HOST: FakeTextRelay(responder=make_responder()),
        }
    )
    await run_all(router, session)
    report = (await admin_client.get(f"/api/text/batches/{batch_id}")).json()
    target = next(c for c in report["channels"] if c["provider_model_id"] == ids["target"])
    assert target["fingerprint"]["tokenizer"]["status"] == "match"
    assert target["fingerprint"]["level"] == "ok"


async def test_rate_limit_is_retried(admin_client, session):
    ids = await setup_channels(admin_client, with_reference=False)
    batch_id = (await create(admin_client, [ids["target"]])).json()["batch_id"]
    router = RelayRouter({TARGET_HOST: FakeTextRelay(responder=make_responder(fail_first=2))})
    await run_all(router, session)

    session.expire_all()
    jobs = (await session.scalars(select(TextJob).where(TextJob.batch_id == batch_id))).all()
    assert all(j.status == "succeeded" for j in jobs)
    assert sum(j.retry_count for j in jobs) == 2
    assert (await session.get(Batch, batch_id)).status == "done"


async def test_auth_error_fails_without_retry(admin_client, session):
    ids = await setup_channels(admin_client, with_reference=False)
    batch_id = (await create(admin_client, [ids["target"]])).json()["batch_id"]
    router = RelayRouter({TARGET_HOST: FakeTextRelay(auth_value="Bearer other")})
    await run_all(router, session)

    session.expire_all()
    jobs = (await session.scalars(select(TextJob).where(TextJob.batch_id == batch_id))).all()
    assert {j.status for j in jobs} == {"failed"}
    assert {j.error_code for j in jobs} == {"PROVIDER_AUTH"}
    assert all(j.retry_count == 0 for j in jobs)
    assert (await session.get(Batch, batch_id)).status == "partial"
    report = (await admin_client.get(f"/api/text/batches/{batch_id}")).json()
    assert report["channels"][0]["perf"]["errors"] == {"PROVIDER_AUTH": 9}


async def test_suite_change_after_batch_stops_jobs(admin_client, session):
    ids = await setup_channels(admin_client, with_reference=False)
    batch_id = (await create(admin_client, [ids["target"]])).json()["batch_id"]
    batch = await session.get(Batch, batch_id)
    batch.suite_version = "000000000000"
    await session.commit()

    router = RelayRouter({TARGET_HOST: FakeTextRelay(responder=make_responder())})
    await run_all(router, session)
    session.expire_all()
    jobs = (await session.scalars(select(TextJob).where(TextJob.batch_id == batch_id))).all()
    assert {j.error_code for j in jobs} == {"SUITE_CHANGED"}


async def test_cancel_stops_pending_jobs(admin_client, session):
    ids = await setup_channels(admin_client, with_reference=False)
    batch_id = (await create(admin_client, [ids["target"]])).json()["batch_id"]
    resp = await admin_client.post(f"/api/text/batches/{batch_id}/cancel")
    assert resp.json()["cancelled"] == 9
    assert await claim_text_one(session, "w") is None


async def test_validation_errors(admin_client):
    ids = await setup_channels(admin_client)
    assert (await create(admin_client, [ids["target"]], tier="nope")).status_code == 422
    assert (
        await create(admin_client, [ids["target"], ids["ref"]], suite_id="nope")
    ).status_code == 422
    assert (await create(admin_client, [99999])).status_code == 422
    await admin_client.patch(f"/api/models/{ids['target']}", json={"enabled": False})
    resp = await create(admin_client, [ids["target"], ids["ref"]])
    assert resp.status_code == 422
    assert "已停用" in resp.json()["error"]["message"]


async def test_text_batches_are_separate_from_video(admin_client):
    ids = await setup_channels(admin_client)
    batch_id = (await create(admin_client, [ids["target"], ids["ref"]])).json()["batch_id"]
    assert (await admin_client.get("/api/batches")).json()["total"] == 0
    assert (await admin_client.get(f"/api/batches/{batch_id}")).status_code == 404
    listed = (await admin_client.get("/api/text/batches")).json()
    assert [b["id"] for b in listed["items"]] == [batch_id]
    assert (await admin_client.get("/api/text/batches/nope")).status_code == 404


async def test_claim_skips_saturated_and_recover_requeues(admin_client, session):
    ids = await setup_channels(admin_client, with_reference=False)
    await create(admin_client, [ids["target"]])
    claim = await claim_text_one(session, "w")
    assert claim is not None
    assert await claim_text_one(session, "w", {claim.provider_id}) is None
    assert await recover_stale_text() == 1


# ---------------- 代码题端到端 ----------------

SOLUTIONS = {
    item.data["entry"]: item.data["solution"]
    for item in get_suite("default").items["code"] + get_suite("default").items["contest"]
}


def code_responder(*, correct: bool):
    """模拟会写代码的模型：认出题目里的函数名，正确的通道返回参考答案，错误的通道返回空实现。"""

    def respond(body: dict):
        prompt = prompt_of(body)
        entry = next((n for n in SOLUTIONS if re.search(rf"(def |class |`){n}\b", prompt)), None)
        if entry is None:
            text = "故事"
        elif correct:
            text = f"好的：\n```python\n{SOLUTIONS[entry]}```"
        else:
            text = f"```python\ndef {entry}(*args, **kwargs):\n    return None\n```"
        usage = {"prompt_tokens": len(prompt), "completion_tokens": 50}
        return 200, openai_stream(text, model=body["model"], usage=usage)

    return respond


async def test_code_items_are_graded_in_sandbox(admin_client, session):
    ids = await setup_channels(admin_client)
    resp = await create(admin_client, [ids["target"], ids["ref"]], suite_id="default", tier="quick")
    assert resp.status_code == 201, resp.text
    batch_id = resp.json()["batch_id"]
    router = RelayRouter(
        {
            REF_HOST: FakeTextRelay(responder=code_responder(correct=True)),
            TARGET_HOST: FakeTextRelay(responder=code_responder(correct=False)),
        }
    )
    await run_all(router, session)

    jobs = (
        await session.scalars(
            select(TextJob).where(TextJob.batch_id == batch_id, TextJob.category == "code")
        )
    ).all()
    # 快速档：5 道代码题 × 2 次 × 2 个通道
    assert len(jobs) == 20
    assert all(j.status == "succeeded" for j in jobs)
    by_ref = {True: [], False: []}
    for job in jobs:
        by_ref[job.is_reference].append(job)
    assert all(j.score == 1.0 for j in by_ref[True]), [
        (j.probe_id, j.grade_json) for j in by_ref[True] if j.score != 1.0
    ]
    assert all(j.score == 0.0 for j in by_ref[False])
    sample = by_ref[False][0].grade_json
    assert sample["extract"] == "block"
    assert sample["passed"] < sample["total"]
    assert re.match(r"def \w+\(", by_ref[True][0].grade_json["code"])

    report = (await admin_client.get(f"/api/text/batches/{batch_id}")).json()
    scores = {c["provider_model_id"]: c["code"]["score"] for c in report["channels"]}
    assert scores == {ids["ref"]: 100.0, ids["target"]: 0.0}
    assert report["channels"][0]["code"]["items_graded"] == 5


async def test_contest_items_graded_as_own_category(admin_client, session):
    root = Path(settings.data_dir) / "suites" / "contest-only"
    root.mkdir(parents=True, exist_ok=True)
    shutil.copy(BUILTIN_DIR / "default" / "contest.yaml", root / "contest.yaml")
    (root / "suite.yaml").write_text(
        "name: 仅竞赛题\ntiers:\n  quick:\n    categories:\n      contest: {count: all, samples: 2}\n",
        encoding="utf-8",
    )
    try:
        ids = await setup_channels(admin_client)
        resp = await create(admin_client, [ids["target"], ids["ref"]], suite_id="contest-only")
        assert resp.status_code == 201, resp.text
        assert resp.json()["job_count"] == 2 * 2
        batch_id = resp.json()["batch_id"]
        router = RelayRouter(
            {
                REF_HOST: FakeTextRelay(responder=code_responder(correct=True)),
                TARGET_HOST: FakeTextRelay(responder=code_responder(correct=False)),
            }
        )
        await run_all(router, session)
    finally:
        shutil.rmtree(root, ignore_errors=True)

    jobs = (await session.scalars(select(TextJob).where(TextJob.batch_id == batch_id))).all()
    assert {j.category for j in jobs} == {"contest"}
    assert all(j.status == "succeeded" for j in jobs)
    report = (await admin_client.get(f"/api/text/batches/{batch_id}")).json()
    scores = {c["provider_model_id"]: c["contest"]["score"] for c in report["channels"]}
    assert scores == {ids["ref"]: 100.0, ids["target"]: 0.0}
    assert all("code" not in c for c in report["channels"])


TOOL_ITEMS = {item.data["prompt"]: item for item in get_suite("default").items["tools"]}


def tools_responder(*, correct: bool):
    """模拟 agent：认出题目，正确的通道每一轮都按标准答案回答；错误的通道从不调用工具。"""

    def respond(body: dict):
        first = next(m["content"] for m in body["messages"] if m["role"] == "user")
        entry = TOOL_ITEMS.get(first)
        usage = {"prompt_tokens": len(prompt_of(body)), "completion_tokens": 20}
        if entry is None or not correct:
            return 200, openai_stream("好的", model=body["model"], usage=usage)
        turn = sum(1 for m in body["messages"] if m["role"] == "assistant")
        result = ideal_results(entry)[turn]
        calls = [{"name": c.name, "arguments": c.arguments} for c in result.tool_calls]
        return 200, openai_stream(
            result.content,
            model=body["model"],
            usage=usage,
            tool_calls=calls,
            finish="tool_calls" if calls else "stop",
        )

    return respond


async def test_tool_items_multi_turn(admin_client, session):
    root = Path(settings.data_dir) / "suites" / "tools-only"
    root.mkdir(parents=True, exist_ok=True)
    shutil.copy(BUILTIN_DIR / "default" / "tools.yaml", root / "tools.yaml")
    (root / "suite.yaml").write_text(
        "name: 仅工具\ntiers:\n  quick:\n    categories:\n      tools: {count: all, samples: 1}\n",
        encoding="utf-8",
    )
    try:
        ids = await setup_channels(admin_client)
        resp = await create(admin_client, [ids["target"], ids["ref"]], suite_id="tools-only")
        assert resp.status_code == 201, resp.text
        assert resp.json()["job_count"] == 2 * 11
        batch_id = resp.json()["batch_id"]
        ref = FakeTextRelay(responder=tools_responder(correct=True))
        router = RelayRouter(
            {REF_HOST: ref, TARGET_HOST: FakeTextRelay(responder=tools_responder(correct=False))}
        )
        await run_all(router, session)
    finally:
        shutil.rmtree(root, ignore_errors=True)

    jobs = (await session.scalars(select(TextJob).where(TextJob.batch_id == batch_id))).all()
    assert all(j.status == "succeeded" for j in jobs)
    ref_jobs = {j.probe_id: j for j in jobs if j.is_reference}
    assert all(j.score == 1.0 for j in ref_jobs.values()), [
        (j.probe_id, j.grade_json["errors"]) for j in ref_jobs.values() if j.score != 1.0
    ]
    track = ref_jobs["tools/track-order"]
    assert track.grade_json["turns"] == 3
    assert track.usage_json["turns"] == 3
    assert [c["name"] for c in track.tool_calls_json] == ["lookup_order", "track_package"]
    # 场景题：工具结果按参数查表回填，模型回答后结束
    restock = ref_jobs["tools/restock-scenario"]
    assert restock.grade_json["turns"] == 3 and len(restock.tool_calls_json) == 5
    assert all(restock.grade_json["checks"].values())
    # 第三次请求里回填了两轮工具结果
    last = [b for b in ref.bodies() if "A1029" in b["messages"][0]["content"]][-1]
    assert [m["role"] for m in last["messages"]] == [
        "user",
        "assistant",
        "tool",
        "assistant",
        "tool",
    ]
    assert "杭州转运中心" in last["messages"][-1]["content"]

    report = (await admin_client.get(f"/api/text/batches/{batch_id}")).json()
    tools = {c["provider_model_id"]: c["tools"] for c in report["channels"]}
    assert tools[ids["ref"]]["score"] == 100.0
    # 从不调用工具、只会回「好的」的通道：8 道要调用工具的题没调用，2 道不需要工具的题回答不对
    assert tools[ids["target"]]["score"] == 0.0
    assert tools[ids["target"]]["failed_checks"] == {"format": 8, "answer": 2}
