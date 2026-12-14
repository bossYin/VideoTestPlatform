from __future__ import annotations

import httpx
from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters.base import ProviderConfig, ProviderError
from ..adapters.registry import build_adapter
from ..core.crypto import decrypt, encrypt, mask
from ..core.db import get_session
from ..core.errors import AppError
from ..deps import get_current_user, require_admin
from ..models.orm import AuditLog, Job, Provider, ProviderModel, User
from ..schemas.providers import ModelCreate, ModelUpdate, ProviderCreate, ProviderUpdate

router = APIRouter()
models_router = APIRouter()


async def _p50_map(
    session: AsyncSession, provider_ids: list[int]
) -> dict[int, tuple[int, float]]:
    if not provider_ids:
        return {}
    rows = (
        await session.execute(
            select(Job.provider_id, Job.submitted_at, Job.finished_at)
            .where(
                Job.provider_id.in_(provider_ids),
                Job.status == "succeeded",
                Job.latency_ms.is_not(None),
                Job.latency_ms >= 60000,
                Job.submitted_at.is_not(None),
                Job.finished_at.is_not(None),
            )
            .order_by(Job.finished_at.desc())
            .limit(200)
        )
    ).all()
    buckets: dict[int, list[float]] = {}
    for provider_id, submitted, finished in rows:
        buckets.setdefault(provider_id, []).append((finished - submitted).total_seconds())
    result: dict[int, tuple[int, float]] = {}
    for provider_id, values in buckets.items():
        values.sort()
        mid = len(values) // 2
        p50 = values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) / 2
        result[provider_id] = (len(values), p50)
    return result


def _provider_out(
    provider: Provider, stats: tuple[int, float] | None = None
) -> dict:
    key = decrypt(provider.api_key_enc)
    return {
        "id": provider.id,
        "name": provider.name,
        "protocol": provider.protocol,
        "base_url": provider.base_url,
        "api_key_tail": mask(key),
        "has_key": bool(key),
        "concurrency": provider.concurrency,
        "timeout_s": provider.timeout_s,
        "enabled": provider.enabled,
        "model_count": len(provider.models),
        "p50_ms": int(stats[1] * 1000) if stats else None,
        "sample_count": stats[0] if stats else 0,
    }


def _model_out(model: ProviderModel) -> dict:
    return {
        "id": model.id,
        "provider_id": model.provider_id,
        "alias": model.alias,
        "upstream_model": model.upstream_model,
        "price_per_run": model.price_per_run,
        "price_unit": model.price_unit,
        "ratios": model.ratios_json,
        "durations": model.durations_json,
        "resolutions": model.resolutions_json,
        "param_style": model.param_style,
        "enabled": model.enabled,
    }


async def _get_provider(session: AsyncSession, provider_id: int) -> Provider:
    provider = await session.get(Provider, provider_id)
    if provider is None:
        raise AppError("NOT_FOUND", "平台不存在", 404)
    return provider


@router.get("")
async def list_providers(
    _user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> list[dict]:
    rows = (await session.scalars(select(Provider).order_by(Provider.id))).all()
    stats = await _p50_map(session, [p.id for p in rows])
    return [_provider_out(p, stats.get(p.id)) for p in rows]


@router.post("", status_code=201)
async def create_provider(
    payload: ProviderCreate,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> dict:
    exists = await session.scalar(select(Provider).where(Provider.name == payload.name))
    if exists is not None:
        raise AppError("VALIDATION_ERROR", "平台名称已存在", 422)

    provider = Provider(
        name=payload.name,
        protocol=payload.protocol,
        base_url=payload.base_url.rstrip("/"),
        api_key_enc=encrypt(payload.api_key),
        concurrency=payload.concurrency,
        timeout_s=payload.timeout_s,
        enabled=payload.enabled,
    )
    session.add(provider)
    session.add(
        AuditLog(user_id=admin.id, action="create_provider", target=payload.name)
    )
    await session.commit()
    await session.refresh(provider)
    return _provider_out(provider)


@router.patch("/{provider_id}")
async def update_provider(
    provider_id: int,
    payload: ProviderUpdate,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> dict:
    provider = await _get_provider(session, provider_id)

    if payload.name and payload.name != provider.name:
        exists = await session.scalar(select(Provider).where(Provider.name == payload.name))
        if exists is not None:
            raise AppError("VALIDATION_ERROR", "平台名称已存在", 422)
        provider.name = payload.name
    if payload.base_url:
        provider.base_url = payload.base_url.rstrip("/")
    if payload.api_key:
        provider.api_key_enc = encrypt(payload.api_key)
    if payload.concurrency is not None:
        provider.concurrency = payload.concurrency
    if payload.timeout_s is not None:
        provider.timeout_s = payload.timeout_s
    if payload.enabled is not None:
        provider.enabled = payload.enabled

    session.add(
        AuditLog(
            user_id=admin.id,
            action="update_provider",
            target=provider.name,
            detail_json=payload.model_dump(exclude_none=True, exclude={"api_key"}),
        )
    )
    await session.commit()
    await session.refresh(provider)
    return _provider_out(provider)


@router.delete("/{provider_id}", status_code=204)
async def disable_provider(
    provider_id: int,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> None:
    provider = await _get_provider(session, provider_id)
    provider.enabled = False
    session.add(
        AuditLog(user_id=admin.id, action="disable_provider", target=provider.name)
    )
    await session.commit()


@router.post("/{provider_id}/probe")
async def probe_provider(
    provider_id: int,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> dict:
    provider = await _get_provider(session, provider_id)
    api_key = decrypt(provider.api_key_enc)
    if not api_key:
        raise AppError("VALIDATION_ERROR", "该平台未配置有效密钥", 422)

    config = ProviderConfig(
        id=provider.id,
        name=provider.name,
        base_url=provider.base_url,
        api_key=api_key,
        protocol=provider.protocol,
        timeout_s=provider.timeout_s,
        concurrency=provider.concurrency,
    )
    try:
        async with httpx.AsyncClient(timeout=20) as http:
            result = await build_adapter(config, http).probe()
    except ProviderError as exc:
        raise AppError(exc.code, exc.message, 502) from exc
    except httpx.HTTPError as exc:
        raise AppError("PROVIDER_ERROR", f"网络错误：{exc}", 502) from exc

    session.add(
        AuditLog(
            user_id=admin.id,
            action="probe_provider",
            target=provider.name,
            detail_json=result,
        )
    )
    await session.commit()
    return result


@router.get("/{provider_id}/models")
async def list_models(
    provider_id: int,
    _user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> list[dict]:
    provider = await _get_provider(session, provider_id)
    return [_model_out(m) for m in provider.models]


@router.post("/{provider_id}/models", status_code=201)
async def create_model(
    provider_id: int,
    payload: ModelCreate,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> dict:
    provider = await _get_provider(session, provider_id)
    exists = await session.scalar(
        select(ProviderModel).where(
            ProviderModel.provider_id == provider_id, ProviderModel.alias == payload.alias
        )
    )
    if exists is not None:
        raise AppError("VALIDATION_ERROR", "该平台下模型别名已存在", 422)

    model = ProviderModel(
        provider_id=provider_id,
        alias=payload.alias,
        upstream_model=payload.upstream_model,
        price_per_run=payload.price_per_run,
        price_unit=payload.price_unit,
        ratios_json=payload.ratios,
        durations_json=payload.durations,
        resolutions_json=payload.resolutions,
        param_style=payload.param_style,
        enabled=payload.enabled,
    )
    session.add(model)
    session.add(
        AuditLog(
            user_id=admin.id,
            action="create_model",
            target=f"{provider.name}/{payload.alias}",
        )
    )
    await session.commit()
    await session.refresh(model)
    return _model_out(model)


@models_router.patch("/{model_id}")
async def update_model(
    model_id: int,
    payload: ModelUpdate,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> dict:
    model = await session.get(ProviderModel, model_id)
    if model is None:
        raise AppError("NOT_FOUND", "模型不存在", 404)

    for field in (
        "alias",
        "upstream_model",
        "price_per_run",
        "price_unit",
        "param_style",
        "enabled",
    ):
        value = getattr(payload, field)
        if value is not None:
            setattr(model, field, value)
    if payload.ratios is not None:
        model.ratios_json = payload.ratios
    if payload.durations is not None:
        model.durations_json = payload.durations
    if payload.resolutions is not None:
        model.resolutions_json = payload.resolutions

    session.add(
        AuditLog(
            user_id=admin.id,
            action="update_model",
            target=f"{model.provider_id}/{model.alias}",
            detail_json=payload.model_dump(exclude_none=True),
        )
    )
    await session.commit()
    await session.refresh(model)
    return _model_out(model)


@models_router.delete("/{model_id}", status_code=204)
async def disable_model(
    model_id: int,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> None:
    model = await session.get(ProviderModel, model_id)
    if model is None:
        raise AppError("NOT_FOUND", "模型不存在", 404)
    model.enabled = False
    session.add(
        AuditLog(
            user_id=admin.id,
            action="disable_model",
            target=f"{model.provider_id}/{model.alias}",
        )
    )
    await session.commit()