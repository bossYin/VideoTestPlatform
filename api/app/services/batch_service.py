from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.errors import AppError
from ..core.security import new_id
from ..models.orm import Batch, Job, Provider, ProviderModel, User
from ..adapters.registry import capabilities
from ..schemas.batches import BatchCreate
from .references import normalize_refs

WAVE_SECONDS = 300
ESTIMATE_OVERHEAD = 60


@dataclass
class Plan:
    provider: Provider
    model: ProviderModel
    resolution: str
    unit_cost: float


def _prompt_hash(prompt: str, refs: list[dict] | None = None) -> str:
    text = prompt
    if refs:
        text += "\n" + "|".join(
            f"{r['kind']}:{r['role']}:{r.get('ref_id') or r.get('url')}" for r in refs
        )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _fail(message: str) -> AppError:
    return AppError("VALIDATION_ERROR", message, 422)


async def _p50_by_provider(
    session: AsyncSession, provider_ids: list[int]
) -> dict[int, tuple[int, float]]:
    if not provider_ids:
        return {}
    rows = (
        await session.execute(
            select(Job.provider_id, Job.latency_ms)
            .where(
                Job.provider_id.in_(provider_ids),
                Job.status == "succeeded",
                Job.latency_ms.is_not(None),
                Job.latency_ms >= 60000,
            )
            .order_by(Job.finished_at.desc())
            .limit(200)
        )
    ).all()

    buckets: dict[int, list[float]] = {}
    for provider_id, latency_ms in rows:
        buckets.setdefault(provider_id, []).append(latency_ms / 1000)

    result: dict[int, tuple[int, float]] = {}
    for provider_id, values in buckets.items():
        values.sort()
        mid = len(values) // 2
        p50 = values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) / 2
        result[provider_id] = (len(values), p50)
    return result


async def create_batch(
    session: AsyncSession, user: User, payload: BatchCreate
) -> dict:
    provider_ids = [t.provider_id for t in payload.targets]
    model_ids = [mid for t in payload.targets for mid in t.model_ids]

    providers = {
        p.id: p
        for p in (
            await session.scalars(select(Provider).where(Provider.id.in_(provider_ids)))
        ).all()
    }
    models = {
        m.id: m
        for m in (
            await session.scalars(
                select(ProviderModel).where(ProviderModel.id.in_(model_ids))
            )
        ).all()
    }

    refs = await normalize_refs(
        session, [r.model_dump(exclude_none=True) for r in payload.references]
    )
    need_image = any(r["kind"] == "image" for r in refs)
    need_video = any(r["kind"] == "video" for r in refs)

    plans: list[Plan] = []
    seen: set[tuple[int, int]] = set()

    for target in payload.targets:
        provider = providers.get(target.provider_id)
        if provider is None:
            raise _fail(f"平台 {target.provider_id} 不存在")
        if not provider.enabled:
            raise _fail(f"平台 {provider.name} 已停用")
        caps = capabilities(provider.protocol, provider.extra_json)
        if need_image and not caps["supports_image_ref"]:
            raise _fail(f"平台 {provider.name} 不支持参考图，请取消勾选该平台或去掉参考图")
        if need_video and not caps["supports_video_ref"]:
            raise _fail(f"平台 {provider.name} 不支持参考视频，请取消勾选该平台或去掉参考视频")

        for model_id in dict.fromkeys(target.model_ids):
            if (target.provider_id, model_id) in seen:
                continue
            seen.add((target.provider_id, model_id))

            model = models.get(model_id)
            if model is None:
                raise _fail(f"模型 {model_id} 不存在")
            if model.provider_id != target.provider_id:
                raise _fail(f"模型 {model.alias} 不属于平台 {provider.name}")
            if not model.enabled:
                raise _fail(f"模型 {model.alias} 已停用")

            ratios = model.ratios_json or []
            if ratios and payload.ratio not in ratios:
                raise _fail(f"模型 {model.alias} 不支持比例 {payload.ratio}")

            durations = model.durations_json or []
            if durations and payload.duration not in durations:
                raise _fail(
                    f"模型 {model.alias} 不支持时长 {payload.duration}s，可选 {durations}"
                )

            resolutions = model.resolutions_json or []
            if payload.resolution:
                if resolutions and payload.resolution not in resolutions:
                    raise _fail(
                        f"模型 {model.alias} 不支持分辨率 {payload.resolution}"
                    )
                resolution = payload.resolution
            else:
                resolution = resolutions[0] if resolutions else ""

            unit_cost = (
                model.price_per_run
                if model.price_unit == "run"
                else model.price_per_run * payload.duration
            )
            plans.append(Plan(provider, model, resolution, unit_cost))

    batch_id = new_id("b")
    prompt_hash = _prompt_hash(payload.prompt, refs)
    total_cost = 0.0
    index = 0

    batch = Batch(
        id=batch_id,
        name=payload.name,
        created_by=user.id,
        status="running",
        total_jobs=0,
    )
    session.add(batch)

    for plan in plans:
        # 同一轮重复在各平台用同一个种子，不同轮用不同种子：既能横向对比，又保留多条的意义
        for repeat in range(payload.count):
            session.add(
                Job(
                    id=new_id("j"),
                    batch_id=batch_id,
                    provider_id=plan.provider.id,
                    provider_model_id=plan.model.id,
                    prompt=payload.prompt,
                    prompt_hash=prompt_hash,
                    ratio=payload.ratio,
                    duration=payload.duration,
                    resolution=plan.resolution,
                    seed=(payload.seed + repeat) if payload.seed is not None else None,
                    refs_json=refs or None,
                    idx=index,
                    status="pending",
                    cost=round(plan.unit_cost, 2),
                )
            )
            total_cost += plan.unit_cost
            index += 1

    batch.total_jobs = index
    batch.stats_json = {"estimated_cost": round(total_cost, 2)}
    await session.commit()

    per_provider: dict[int, int] = {}
    for plan in plans:
        per_provider[plan.provider.id] = (
            per_provider.get(plan.provider.id, 0) + payload.count
        )
    stats = await _p50_by_provider(session, list(per_provider.keys()))
    estimated_seconds = 0.0
    samples = 0
    history_ok = True
    for pid, count in per_provider.items():
        sample_count, p50 = stats.get(pid, (0, 0.0))
        samples += sample_count
        if sample_count >= 3 and p50 > 0:
            base = p50
        else:
            base = WAVE_SECONDS
            history_ok = False
        waves = math.ceil(count / max(providers[pid].concurrency, 1))
        estimated_seconds = max(estimated_seconds, waves * base)

    return {
        "batch_id": batch_id,
        "job_count": index,
        "estimated_cost": round(total_cost, 2),
        "estimated_seconds": int(estimated_seconds + ESTIMATE_OVERHEAD),
        "estimate_basis": "history" if history_ok else "default",
        "estimate_samples": samples,
    }