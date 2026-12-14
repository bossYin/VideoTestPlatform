from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.errors import AppError
from ..core.security import new_id
from ..models.orm import Batch, Job, Provider, ProviderModel, User
from ..schemas.batches import BatchCreate

WAVE_SECONDS = 300
ESTIMATE_OVERHEAD = 60


@dataclass
class Plan:
    provider: Provider
    model: ProviderModel
    resolution: str
    unit_cost: float


def _prompt_hash(prompt: str) -> str:
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()


def _fail(message: str) -> AppError:
    return AppError("VALIDATION_ERROR", message, 422)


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

    plans: list[Plan] = []
    seen: set[tuple[int, int]] = set()

    for target in payload.targets:
        provider = providers.get(target.provider_id)
        if provider is None:
            raise _fail(f"平台 {target.provider_id} 不存在")
        if not provider.enabled:
            raise _fail(f"平台 {provider.name} 已停用")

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
    prompt_hash = _prompt_hash(payload.prompt)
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
        for _ in range(payload.count):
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
                    seed=payload.seed,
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
    waves = max(
        math.ceil(count / max(providers[pid].concurrency, 1))
        for pid, count in per_provider.items()
    ) if per_provider else 0

    return {
        "batch_id": batch_id,
        "job_count": index,
        "estimated_cost": round(total_cost, 2),
        "estimated_seconds": waves * WAVE_SECONDS + ESTIMATE_OVERHEAD,
    }