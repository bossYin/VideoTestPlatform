"""文本任务的执行（docs/11 · 11.9）。

和视频共用 worker 进程与平台并发上限：worker 每一轮先后尝试领取视频任务和文本任务，
同一个平台上视频和文本的在途任务一起计数。
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters.base import ProviderError
from ..core.db import SessionLocal
from ..models.orm import Batch, Provider, ProviderModel, TextJob
from ..services.provider_config import to_config
from .adapters import build_text_adapter
from .adapters.base import ChatResult
from .probes import get_probe
from .probes.base import request_from_json
from .suite import ProbeItem, Suite, SuiteError, get_suite
from .timeouts import SCORED, UPSTREAM_TIMEOUT, hit_limit, timeout_grade

log = logging.getLogger(__name__)

ACTIVE = {"pending", "queued", "running"}
MAX_RETRIES = 2


def utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass
class TextClaim:
    job_id: str
    provider_id: int
    concurrency: int


async def claim_text_one(
    session: AsyncSession, worker_id: str, saturated: set[int] | None = None
) -> TextClaim | None:
    query = (
        select(TextJob.id, TextJob.provider_id, Provider.concurrency)
        .join(Provider, TextJob.provider_id == Provider.id)
        .where(TextJob.status == "pending")
    )
    if saturated:
        query = query.where(TextJob.provider_id.not_in(saturated))
    row = (await session.execute(query.order_by(TextJob.created_at).limit(1))).first()
    if row is None:
        return None
    job_id, provider_id, concurrency = row
    result = await session.execute(
        update(TextJob)
        .where(TextJob.id == job_id, TextJob.status == "pending")
        .values(status="queued", worker_id=worker_id, claimed_at=utcnow())
    )
    await session.commit()
    if result.rowcount != 1:
        return None
    return TextClaim(job_id=job_id, provider_id=provider_id, concurrency=concurrency)


async def recover_stale_text() -> int:
    """单 worker 假设：启动时把残留的在途文本任务放回队列（文本调用可以直接重发）。"""
    async with SessionLocal() as session:
        result = await session.execute(
            update(TextJob)
            .where(TextJob.status.in_(["queued", "running"]))
            .values(status="pending", worker_id=None, claimed_at=None)
        )
        await session.commit()
        return int(result.rowcount or 0)


async def refresh_text_batch(session: AsyncSession, batch_id: str) -> None:
    counts = dict(
        (
            await session.execute(
                select(TextJob.status, func.count())
                .where(TextJob.batch_id == batch_id)
                .group_by(TextJob.status)
            )
        ).all()
    )
    if any(counts.get(status, 0) for status in ACTIVE):
        return
    batch = await session.get(Batch, batch_id)
    if batch is None or batch.status == "cancelled":
        return
    batch.status = "done" if not counts.get("failed") else "partial"
    await session.commit()
    # 批次结束时算一次报告，写入榜单成绩（text_scores）
    from .service import batch_report

    try:
        await batch_report(session, batch)
    except Exception:  # noqa: BLE001 - 成绩写入失败不影响任务本身，打开报告时还会补算
        log.exception("批次 %s 的榜单成绩计算失败", batch_id)
        await session.rollback()


def _find_item(suite: Suite, probe_id: str) -> ProbeItem | None:
    for items in suite.items.values():
        for item in items:
            if item.probe_id == probe_id:
                return item
    return None


def _total(values: list[int | None]) -> int | None:
    """多轮用量相加；每一轮都没报时保持为空（区分「没报」和「报了 0」）。"""
    known = [v for v in values if v is not None]
    return sum(known) if known else None


def _store_result(job: TextJob, results: list[ChatResult]) -> None:
    """多轮题（工具调用）：回答取最后一轮，工具调用和用量、耗时累加，首字延迟取第一轮。"""
    last = results[-1]
    job.content = last.content
    job.reasoning = "\n\n".join(r.reasoning for r in results if r.reasoning) or None
    job.tool_calls_json = [
        {"id": c.id, "name": c.name, "arguments": c.arguments, "raw_arguments": c.raw_arguments}
        for r in results
        for c in r.tool_calls
    ] or None
    job.usage_json = {
        key: _total([getattr(r.usage, key) for r in results])
        for key in ("prompt_tokens", "completion_tokens", "reasoning_tokens", "cached_tokens")
    }
    if len(results) > 1:
        job.usage_json["turns"] = len(results)
        # 每轮的输入用量：第 2 轮起会重发前面的对话，用来算会话内的缓存命中率
        job.usage_json["per_turn"] = [
            {"prompt_tokens": r.usage.prompt_tokens, "cached_tokens": r.usage.cached_tokens}
            for r in results
        ]
    job.finish_reason = last.finish_reason
    job.upstream_model = next((r.model for r in results if r.model), None)
    job.ttft_ms = results[0].ttft_ms
    job.latency_ms = sum(r.latency_ms or 0 for r in results)


async def _fail(
    session: AsyncSession, job: TextJob, code: str, message: str, retryable: bool
) -> None:
    job.error_code = code
    job.error_msg = message[:2000]
    if retryable and job.retry_count < MAX_RETRIES:
        job.retry_count += 1
        job.status = "pending"
        job.worker_id = None
        job.claimed_at = None
        await session.commit()
        return
    job.status = "failed"
    job.finished_at = utcnow()
    await session.commit()
    await refresh_text_batch(session, job.batch_id)


async def _fail_call(
    session: AsyncSession,
    job: TextJob,
    item: ProbeItem,
    elapsed_s: float,
    code: str,
    message: str,
    retryable: bool,
) -> None:
    """一次调用失败：跑到中转时长上限才断的记成上游超时（0 分、不重试），其他照旧。"""
    if not hit_limit(elapsed_s, retryable=retryable, code=code):
        await _fail(session, job, code, message, retryable)
        return
    job.score = 0.0 if item.category in SCORED else None
    job.grade_json = timeout_grade(item)
    job.latency_ms = int(elapsed_s * 1000)
    reason = f"跑了 {elapsed_s:.0f} 秒被上游断开，按没做出来记 0 分。上游返回：{message}"
    await _fail(session, job, UPSTREAM_TIMEOUT, reason, False)


async def run_text_job(
    claim: TextClaim,
    http: httpx.AsyncClient,
    sem: asyncio.Semaphore,
    suites: dict[tuple[str, str], Suite] | None = None,
) -> None:
    async with sem, SessionLocal() as session:
        job = await session.get(TextJob, claim.job_id)
        if job is None or job.status not in ("queued", "pending"):
            return
        batch = await session.get(Batch, job.batch_id)
        provider = await session.get(Provider, job.provider_id)
        model = await session.get(ProviderModel, job.provider_model_id)
        if batch is None or provider is None or model is None:
            await _fail(session, job, "INTERNAL", "批次、平台或模型记录不存在", False)
            return
        if batch.status == "cancelled":
            job.status = "cancelled"
            job.finished_at = utcnow()
            await session.commit()
            return

        try:
            suite = _load_suite(batch, suites)
        except SuiteError as exc:
            await _fail(session, job, "SUITE_CHANGED", str(exc), False)
            return
        item = _find_item(suite, job.probe_id)
        if item is None:
            await _fail(session, job, "SUITE_CHANGED", f"题库里已没有题目 {job.probe_id}", False)
            return

        job.status = "running"
        await session.commit()

        adapter = build_text_adapter(to_config(provider), http)
        probe = get_probe(job.category)
        request = request_from_json(job.request_json)
        prepare = getattr(probe, "prepare", None)
        if prepare is not None:
            # 长上下文题的长文本不存库，发送前按题目重新生成（内容是确定的）
            request = prepare(item, request)
        follow_up = getattr(probe, "follow_up", None)
        results: list[ChatResult] = []
        started = time.monotonic()
        try:
            while request is not None:
                # 时长上限是按单次请求算的，多轮题每一轮重新计时
                started = time.monotonic()
                results.append(await adapter.chat(request))
                request = follow_up(item, request, results) if follow_up else None
        except ProviderError as exc:
            elapsed = time.monotonic() - started
            await _fail_call(session, job, item, elapsed, exc.code, exc.message, exc.retryable)
            return
        except httpx.TimeoutException:
            elapsed = time.monotonic() - started
            message = f"超过 {provider.timeout_s} 秒没有返回"
            await _fail_call(session, job, item, elapsed, "TIMEOUT", message, True)
            return
        except httpx.HTTPError as exc:
            elapsed = time.monotonic() - started
            await _fail_call(session, job, item, elapsed, "NETWORK", f"网络错误：{exc}", True)
            return

        _store_result(job, results)
        grade_async = getattr(probe, "grade_async", None)
        grade_turns = getattr(probe, "grade_turns", None)
        if grade_async is not None:
            # 代码题要在沙箱里跑测试，放到线程里，不阻塞其他任务
            score, grade = await grade_async(item, results[-1])
        elif grade_turns is not None:
            score, grade = grade_turns(item, results)
        else:
            score, grade = probe.grade(item, results[-1])
        job.score = score
        job.grade_json = grade
        job.status = "succeeded"
        job.error_code = None
        job.error_msg = None
        job.finished_at = utcnow()
        await session.commit()
        await refresh_text_batch(session, job.batch_id)


def _load_suite(batch: Batch, cache: dict[tuple[str, str], Suite] | None) -> Suite:
    """按批次记录的题库加载；题库内容变了（版本不同）就不能继续跑，避免新旧题混在一起。"""
    key = (batch.suite_id or "", batch.suite_version or "")
    if cache is not None and key in cache:
        return cache[key]
    suite = get_suite(key[0])
    if suite.version != key[1]:
        raise SuiteError(
            f"题库 {key[0]} 在建批次之后被修改过（{key[1]} → {suite.version}），请重新建批次"
        )
    if cache is not None:
        cache[key] = suite
    return suite


def job_summary(job: TextJob) -> dict[str, Any]:
    return {
        "id": job.id,
        "probe_id": job.probe_id,
        "category": job.category,
        "sample_idx": job.sample_idx,
        "status": job.status,
        "latency_ms": job.latency_ms,
        "ttft_ms": job.ttft_ms,
        "error_code": job.error_code,
        "error_msg": job.error_msg,
    }
