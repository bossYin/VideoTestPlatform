from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters.base import ProviderError, SubmitRequest
from ..adapters.registry import build_adapter
from ..core.config import settings
from ..core.db import SessionLocal
from ..core.errors import AppError
from ..inspector.pipeline import run_inspection
from ..models.orm import Batch, Job, Provider, ProviderModel
from .downloader import fetch_asset
from .provider_config import to_config
from .references import resolve_refs

TERMINAL = {"succeeded", "failed", "timeout", "cancelled"}
ACTIVE = {"pending", "queued", "submitted", "running", "downloading"}
MAX_RETRIES = 2


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def log(message: str) -> None:
    print(f"[worker {time.strftime('%H:%M:%S')}] {message}", flush=True)


@dataclass
class Claim:
    job_id: str
    provider_id: int
    concurrency: int


async def claim_one(
    session: AsyncSession, worker_id: str, saturated: set[int] | None = None
) -> Claim | None:
    """领取最早的一条待办任务；已占满并发的平台跳过，避免一家平台堵住其他平台。"""
    query = (
        select(Job.id, Job.provider_id, Provider.concurrency)
        .join(Provider, Job.provider_id == Provider.id)
        .where(Job.status == "pending")
    )
    if saturated:
        query = query.where(Job.provider_id.not_in(saturated))
    row = (await session.execute(query.order_by(Job.created_at).limit(1))).first()
    if row is None:
        return None

    job_id, provider_id, concurrency = row
    result = await session.execute(
        update(Job)
        .where(Job.id == job_id, Job.status == "pending")
        .values(
            status="queued",
            worker_id=worker_id,
            claimed_at=utcnow(),
            updated_at=utcnow(),
        )
    )
    await session.commit()
    if result.rowcount != 1:
        return None
    return Claim(job_id=job_id, provider_id=provider_id, concurrency=concurrency)


async def recover_stale() -> int:
    """单 worker 假设：启动时把残留的在途任务放回队列。

    provider_task_id 保留，run_job 会直接续轮询而不是重新提交。
    """
    async with SessionLocal() as session:
        queued = await session.execute(
            update(Job)
            .where(Job.status == "queued")
            .values(status="pending", worker_id=None, claimed_at=None)
        )
        inflight = await session.execute(
            update(Job)
            .where(Job.status.in_(["submitted", "running"]))
            .values(status="pending", worker_id=None)
        )
        await session.commit()
        return int(queued.rowcount or 0) + int(inflight.rowcount or 0)


async def _refresh_batch(session: AsyncSession, batch_id: str) -> None:
    counts = dict(
        (
            await session.execute(
                select(Job.status, func.count())
                .where(Job.batch_id == batch_id)
                .group_by(Job.status)
            )
        ).all()
    )
    if any(counts.get(status, 0) for status in ACTIVE):
        return

    batch = await session.get(Batch, batch_id)
    if batch is None:
        return
    if batch.status == "cancelled":
        return
    bad = sum(counts.get(status, 0) for status in ("failed", "timeout", "cancelled"))
    batch.status = "done" if bad == 0 else "partial"
    await session.commit()


async def _finish_with_error(
    session: AsyncSession,
    job: Job,
    code: str,
    message: str,
    retryable: bool,
    status: str = "failed",
) -> None:
    if retryable and job.retry_count < MAX_RETRIES:
        job.retry_count += 1
        job.status = "pending"
        job.worker_id = None
        job.claimed_at = None
        job.error_code = code
        job.error_msg = message
        await session.commit()
        log(f"{job.id} 重试 {job.retry_count}/{MAX_RETRIES}：{code} {message}")
        return

    job.status = status
    job.error_code = code
    job.error_msg = message
    job.finished_at = utcnow()
    await session.commit()
    log(f"{job.id} {status}：{code} {message}")
    await _refresh_batch(session, job.batch_id)


async def run_job(claim: Claim, http: httpx.AsyncClient, sem: asyncio.Semaphore) -> None:
    async with sem:
        async with SessionLocal() as session:
            job = await session.get(Job, claim.job_id)
            if job is None or job.status in TERMINAL:
                return

            provider = await session.get(Provider, job.provider_id)
            model = await session.get(ProviderModel, job.provider_model_id)
            if provider is None or model is None:
                await _finish_with_error(
                    session, job, "INTERNAL", "平台或模型记录不存在", False
                )
                return

            adapter = build_adapter(to_config(provider), http)

            if not job.provider_task_id:
                if not job.idem_key:
                    job.idem_key = str(uuid.uuid4())
                    await session.commit()
                try:
                    references = await resolve_refs(
                        session,
                        job.refs_json,
                        video_as_data_url=adapter.video_ref_transport == "data_url",
                    )
                except AppError as exc:
                    await _finish_with_error(
                        session, job, "REFERENCE_INVALID", exc.message, False
                    )
                    return
                except OSError as exc:
                    await _finish_with_error(
                        session, job, "REFERENCE_INVALID", f"参考素材读取失败：{exc}", False
                    )
                    return
                request = SubmitRequest(
                    prompt=job.prompt,
                    upstream_model=model.upstream_model,
                    ratio=job.ratio,
                    duration=job.duration,
                    resolution=job.resolution or None,
                    seed=job.seed,
                    references=references,
                    input_mode=model.input_mode or "any",
                    idempotency_key=job.idem_key,
                )
                try:
                    result = await adapter.submit(request)
                except ProviderError as exc:
                    await _finish_with_error(
                        session, job, exc.code, exc.message, exc.retryable
                    )
                    return
                except Exception as exc:  # noqa: BLE001
                    await _finish_with_error(
                        session, job, "PROVIDER_ERROR", str(exc), True
                    )
                    return

                job.provider_task_id = result.task_id
                job.submitted_at = utcnow()
                job.last_poll_at = utcnow()
                job.status = "submitted"
                job.raw_request_json = adapter.last_request
                job.raw_response_json = result.raw
                await session.commit()
                log(f"{job.id} 已提交 task={result.task_id}")

            poll_values = settings.poll_seconds()
            submitted_at = _aware(job.submitted_at) or utcnow()
            deadline_at = submitted_at + timedelta(seconds=provider.timeout_s)
            delay_index = 0
            unknown_count = 0

            while True:
                await session.refresh(job)
                if job.status == "cancelled":
                    log(f"{job.id} 已取消")
                    return
                if utcnow() > deadline_at:
                    await _finish_with_error(
                        session,
                        job,
                        "PROVIDER_TIMEOUT",
                        f"超过 {provider.timeout_s}s 未完成",
                        False,
                        status="timeout",
                    )
                    return

                delay = poll_values[min(delay_index, len(poll_values) - 1)]
                delay_index += 1
                await asyncio.sleep(delay)

                try:
                    poll = await adapter.poll(job.provider_task_id or "")
                except ProviderError as exc:
                    job.last_poll_at = utcnow()
                    if not exc.retryable:
                        await _finish_with_error(
                            session, job, exc.code, exc.message, False
                        )
                        return
                    job.error_code = exc.code
                    job.error_msg = exc.message
                    await session.commit()
                    log(f"{job.id} 轮询暂时失败（{exc.code}），继续等待")
                    continue
                except Exception as exc:  # noqa: BLE001
                    message = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
                    job.last_poll_at = utcnow()
                    job.error_code = "PROVIDER_ERROR"
                    job.error_msg = message
                    await session.commit()
                    log(f"{job.id} 轮询异常（{message}），继续等待")
                    continue

                # 等待期间可能被用户取消，先读最新状态再写，避免覆盖 cancelled
                await session.refresh(job)
                if job.status == "cancelled":
                    log(f"{job.id} 已取消")
                    return
                job.last_poll_at = utcnow()
                job.raw_response_json = poll.raw

                if poll.state == "succeeded":
                    video_url = poll.video_url or adapter.result_url(
                        job.provider_task_id or "", poll.raw
                    )
                    if not video_url:
                        await _finish_with_error(
                            session,
                            job,
                            "PROVIDER_BAD_RESPONSE",
                            "成功响应缺少 video_url",
                            False,
                        )
                        return

                    # 生成耗时只算到上游报告完成为止，不含下载与检测
                    job.generated_at = utcnow()
                    submitted = _aware(job.submitted_at)
                    job.latency_ms = (
                        int((job.generated_at - submitted).total_seconds() * 1000)
                        if submitted
                        else None
                    )
                    job.status = "downloading"
                    job.error_code = None
                    job.error_msg = None
                    await session.commit()

                    asset = None
                    for attempt in range(3):
                        try:
                            asset = await fetch_asset(
                                http, session, job, video_url, adapter.download_headers()
                            )
                            break
                        except Exception as exc:  # noqa: BLE001
                            message = (
                                f"{type(exc).__name__}: {exc}"
                                if str(exc)
                                else type(exc).__name__
                            )
                            job.error_msg = message
                            await session.commit()
                            log(f"{job.id} 下载失败 {attempt + 1}/3：{message}")
                            if attempt < 2:
                                await asyncio.sleep(3)

                    if asset is None:
                        await _finish_with_error(
                            session,
                            job,
                            "ASSET_DOWNLOAD_FAILED",
                            job.error_msg or "视频下载失败",
                            False,
                        )
                        return

                    try:
                        await run_inspection(session, job, asset)
                    except Exception as exc:  # noqa: BLE001
                        log(f"{job.id} 检测失败：{type(exc).__name__}: {exc}")

                    await session.refresh(job)
                    if job.status == "cancelled":
                        log(f"{job.id} 已取消（视频已落盘）")
                        return
                    job.status = "succeeded"
                    job.finished_at = utcnow()
                    await session.commit()
                    log(
                        f"{job.id} 成功，耗时 {job.latency_ms} ms，"
                        f"{asset.width}x{asset.height} {asset.duration_ms} ms"
                    )
                    await _refresh_batch(session, job.batch_id)
                    return

                if poll.state == "failed":
                    job.status = "failed"
                    job.error_code = poll.error_code or "PROVIDER_FAILED"
                    job.error_msg = poll.error_message
                    job.finished_at = utcnow()
                    await session.commit()
                    log(f"{job.id} 上游失败：{job.error_msg}")
                    await _refresh_batch(session, job.batch_id)
                    return

                if poll.state == "unknown":
                    unknown_count += 1
                    if unknown_count >= 3:
                        await _finish_with_error(
                            session,
                            job,
                            "PROVIDER_BAD_STATE",
                            "连续 3 次未知状态",
                            False,
                        )
                        return
                else:
                    unknown_count = 0
                    job.status = "running"

                await session.commit()