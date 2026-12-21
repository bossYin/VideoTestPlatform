"""调度器端到端：建批次 → 领取 → 提交 → 轮询 → 下载 → 检测，全程走模拟中转站。"""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import select

from app.models.orm import Asset, Batch, Inspection, Job
from app.services.runner import claim_one, recover_stale, run_job

from .fakes import API_KEY, FakeRelay
from .test_api import batch_payload, create_model, create_provider

pytestmark = pytest.mark.ffmpeg


async def make_batch(client, count: int = 1, providers: int = 1) -> tuple[str, list[int]]:
    targets, provider_ids = [], []
    for i in range(providers):
        provider = await create_provider(client, name=f"中转 {i}", api_key=API_KEY)
        model = await create_model(client, provider["id"])
        targets.append({"provider_id": provider["id"], "model_ids": [model["id"]]})
        provider_ids.append(provider["id"])
    payload = batch_payload(provider_ids[0], [], count=count, targets=targets)
    resp = await client.post("/api/batches", json=payload)
    assert resp.status_code == 201, resp.text
    return resp.json()["batch_id"], provider_ids


async def run_all(relay: FakeRelay, session, max_rounds: int = 10) -> None:
    """单 worker 循环：把队列里的任务全部跑完。"""
    async with relay.client() as http:
        for _ in range(max_rounds):
            claim = await claim_one(session, "w_test")
            if claim is None:
                return
            await run_job(claim, http, asyncio.Semaphore(1))
    raise AssertionError("队列没有跑完")


async def jobs_of(session, batch_id: str) -> list[Job]:
    session.expire_all()
    return list((await session.scalars(select(Job).where(Job.batch_id == batch_id))).all())


async def test_job_succeeds_end_to_end(admin_client, session, sample_video):
    batch_id, _ = await make_batch(admin_client, count=2)
    relay = FakeRelay(video_bytes=sample_video)

    await run_all(relay, session)

    jobs = await jobs_of(session, batch_id)
    assert [j.status for j in jobs] == ["succeeded", "succeeded"]
    for job in jobs:
        assert job.provider_task_id and job.latency_ms is not None
        asset = await session.scalar(
            select(Asset).where(Asset.job_id == job.id, Asset.kind == "video")
        )
        assert asset is not None
        assert (asset.width, asset.height) == (320, 180)
        assert 1900 <= asset.duration_ms <= 2100
        assert len(asset.sha256) == 64
        assert await session.scalar(select(Inspection).where(Inspection.job_id == job.id))

    batch = await session.get(Batch, batch_id)
    assert batch.status == "done"
    # 同一轮内两条任务各自提交，不应共用上游任务
    assert len(relay.tasks) == 2


async def test_upstream_failure_marks_job_failed_and_batch_partial(
    admin_client, session, sample_video
):
    batch_id, _ = await make_batch(admin_client)
    relay = FakeRelay(video_bytes=sample_video, states=["running", "failed"])

    await run_all(relay, session)

    [job] = await jobs_of(session, batch_id)
    assert job.status == "failed"
    assert job.error_code == "InternalError"
    assert (await session.get(Batch, batch_id)).status == "partial"


async def test_retryable_submit_error_is_retried(admin_client, session, sample_video):
    batch_id, _ = await make_batch(admin_client)
    relay = FakeRelay(video_bytes=sample_video, submit_errors=[429])

    await run_all(relay, session)

    [job] = await jobs_of(session, batch_id)
    assert job.status == "succeeded"
    assert job.retry_count == 1


async def test_non_retryable_error_fails_immediately(admin_client, session, sample_video):
    batch_id, _ = await make_batch(admin_client)
    relay = FakeRelay(video_bytes=sample_video, submit_errors=[401, 401, 401])

    await run_all(relay, session)

    [job] = await jobs_of(session, batch_id)
    assert job.status == "failed"
    assert job.error_code == "PROVIDER_AUTH"
    assert job.retry_count == 0


async def test_claim_skips_saturated_provider(admin_client, session):
    batch_id, (p1, p2) = await make_batch(admin_client, providers=2)
    claim = await claim_one(session, "w_test", saturated={p1})
    assert claim is not None and claim.provider_id == p2
    # 只剩被占满的平台时，不领取
    assert await claim_one(session, "w_test", saturated={p1}) is None


async def test_recover_stale_requeues_inflight_jobs_and_keeps_task_id(admin_client, session):
    batch_id, _ = await make_batch(admin_client, count=2)
    jobs = await jobs_of(session, batch_id)
    jobs[0].status, jobs[0].provider_task_id = "running", "task-keep"
    jobs[1].status = "queued"
    await session.commit()

    assert await recover_stale() == 2

    jobs = await jobs_of(session, batch_id)
    assert {j.status for j in jobs} == {"pending"}
    assert "task-keep" in {j.provider_task_id for j in jobs}


def test_store_result_keeps_per_turn_usage():
    from app.textbench.adapters.base import ChatResult, Usage
    from app.textbench.runner import _store_result

    class Job:
        pass

    job = Job()
    _store_result(
        job,
        [
            ChatResult(usage=Usage(prompt_tokens=100, cached_tokens=0)),
            ChatResult(content="好", usage=Usage(prompt_tokens=150, cached_tokens=128)),
        ],
    )
    assert job.usage_json["turns"] == 2
    assert job.usage_json["cached_tokens"] == 128
    assert job.usage_json["per_turn"] == [
        {"prompt_tokens": 100, "cached_tokens": 0},
        {"prompt_tokens": 150, "cached_tokens": 128},
    ]

    single = Job()
    _store_result(single, [ChatResult(usage=Usage(prompt_tokens=10))])
    assert "per_turn" not in single.usage_json
