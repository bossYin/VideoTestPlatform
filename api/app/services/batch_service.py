from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters.registry import adapter_class, capabilities, modality_of
from ..core.config import settings
from ..core.errors import AppError
from ..core.security import new_id
from ..models.orm import Batch, Job, Prompt, Provider, ProviderModel, User
from ..schemas.batches import BatchCreate
from .pricing import unit_cost
from .references import has_uploaded_video, normalize_refs

MODE_LABELS = {"text": "文生视频", "image": "图生视频", "reference": "参考生视频"}


def _check_mode(alias: str, mode: str, refs: list[dict]) -> None:
    """按模型的输入方式校验参考素材。"""
    if mode == "text" and refs:
        raise _fail(f"模型 {alias} 是文生视频模型，不能带参考素材；请换参考生 / 图生模型或去掉素材")
    if mode == "image":
        frames = [r for r in refs if r["role"] in ("first_frame", "last_frame")]
        if not frames or len(frames) != len(refs):
            raise _fail(f"模型 {alias} 是图生视频模型：需要且只能用首帧 / 尾帧图")
    if mode == "reference":
        if not refs:
            raise _fail(f"模型 {alias} 是参考生视频模型，需要至少一个参考图或参考视频")
        if any(r["role"] in ("first_frame", "last_frame") for r in refs):
            raise _fail(f"模型 {alias} 是参考生视频模型，素材用途请选「参考图」")


WAVE_SECONDS = 300
ESTIMATE_OVERHEAD = 60


@dataclass
class Topic:
    """要生成的一条：手写的只有一条、没有标题；从提示词库挑的每条各带自己的素材。"""

    prompt: str
    refs: list[dict]
    title: str = ""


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


async def _topics(session: AsyncSession, payload: BatchCreate) -> list[Topic]:
    if payload.prompt_ids:
        if payload.prompt.strip() or payload.references:
            raise _fail("挑了提示词库里的提示词，就不能再另写提示词或加素材")
        found = {
            p.id: p
            for p in await session.scalars(select(Prompt).where(Prompt.id.in_(payload.prompt_ids)))
        }
        chosen = [found.get(i) for i in dict.fromkeys(payload.prompt_ids)]
        if None in chosen:
            raise _fail("有提示词已经被删除，请刷新后重选")
        # 重新校验一遍，素材文件可能已经清理
        return [
            Topic(p.body, await normalize_refs(session, p.refs_json or []), p.title) for p in chosen
        ]
    if not payload.prompt.strip():
        raise _fail("请填写提示词")
    refs = await normalize_refs(
        session, [r.model_dump(exclude_none=True) for r in payload.references]
    )
    return [Topic(payload.prompt, refs)]


async def create_batch(session: AsyncSession, user: User, payload: BatchCreate) -> dict:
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
            await session.scalars(select(ProviderModel).where(ProviderModel.id.in_(model_ids)))
        ).all()
    }

    topics = await _topics(session, payload)
    all_refs = [r for t in topics for r in t.refs]
    need_image = any(r["kind"] == "image" for r in all_refs)
    need_video = any(r["kind"] == "video" for r in all_refs)

    plans: list[Plan] = []
    seen: set[tuple[int, int]] = set()

    for target in payload.targets:
        provider = providers.get(target.provider_id)
        if provider is None:
            raise _fail(f"平台 {target.provider_id} 不存在")
        if not provider.enabled:
            raise _fail(f"平台 {provider.name} 已停用")
        if modality_of(provider.protocol) != "video":
            raise _fail(f"平台 {provider.name} 是代码生成平台，不能用于视频测试")
        caps = capabilities(provider.protocol, provider.extra_json)
        if need_image and not caps["supports_image_ref"]:
            raise _fail(f"平台 {provider.name} 不支持参考图，请取消勾选该平台或去掉参考图")
        if need_video and not caps["supports_video_ref"]:
            raise _fail(f"平台 {provider.name} 不支持参考视频，请取消勾选该平台或去掉参考视频")
        if (
            has_uploaded_video(all_refs)
            and adapter_class(provider.protocol).video_ref_transport == "public_url"
            and not settings.public_base_url.strip()
        ):
            raise _fail(
                f"平台 {provider.name} 需要能从公网下载参考视频：请管理员配置 PUBLIC_BASE_URL，"
                "或改为粘贴视频的公网链接"
            )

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
            for topic in topics:
                try:
                    _check_mode(model.alias, model.input_mode or "any", topic.refs)
                except AppError as exc:
                    if not topic.title:
                        raise
                    raise _fail(f"「{topic.title}」{exc.message}") from exc

            ratios = model.ratios_json or []
            if ratios and payload.ratio not in ratios:
                raise _fail(f"模型 {model.alias} 不支持比例 {payload.ratio}")

            durations = model.durations_json or []
            if durations and payload.duration not in durations:
                raise _fail(f"模型 {model.alias} 不支持时长 {payload.duration}s，可选 {durations}")

            resolutions = model.resolutions_json or []
            if payload.resolution:
                if resolutions and payload.resolution not in resolutions:
                    raise _fail(f"模型 {model.alias} 不支持分辨率 {payload.resolution}")
                resolution = payload.resolution
            else:
                resolution = resolutions[0] if resolutions else ""

            cost = unit_cost(model.price_per_run, model.price_unit, payload.duration, resolution)
            plans.append(Plan(provider, model, resolution, cost))

    batch_id = new_id("b")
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
        for topic, repeat in [(t, n) for t in topics for n in range(payload.count)]:
            session.add(
                Job(
                    id=new_id("j"),
                    batch_id=batch_id,
                    provider_id=plan.provider.id,
                    provider_model_id=plan.model.id,
                    prompt=topic.prompt,
                    prompt_hash=_prompt_hash(topic.prompt, topic.refs),
                    ratio=payload.ratio,
                    duration=payload.duration,
                    resolution=plan.resolution,
                    seed=(payload.seed + repeat) if payload.seed is not None else None,
                    refs_json=topic.refs or None,
                    idx=index,
                    status="pending",
                    cost=round(plan.unit_cost, 2),
                )
            )
            total_cost += plan.unit_cost
            index += 1

    batch.total_jobs = index
    batch.stats_json = {"estimated_cost": round(total_cost, 2)}
    if payload.prompt_ids:
        batch.stats_json["questions"] = [
            {
                "title": t.title,
                "prompt": t.prompt,
                "refs": t.refs,
                "hash": _prompt_hash(t.prompt, t.refs),
            }
            for t in topics
        ]
    await session.commit()

    per_provider: dict[int, int] = {}
    for plan in plans:
        per_provider[plan.provider.id] = per_provider.get(
            plan.provider.id, 0
        ) + payload.count * len(topics)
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
