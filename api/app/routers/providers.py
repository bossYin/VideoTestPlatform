from __future__ import annotations

from typing import Literal

import httpx
from fastapi import APIRouter, Depends, Query
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters.base import ProviderError
from ..adapters.registry import (
    PROTOCOLS,
    build_adapter,
    capabilities,
    modality_of,
    protocol_info,
)
from ..core.crypto import decrypt, encrypt, mask
from ..core.db import get_session
from ..core.errors import AppError
from ..deps import get_current_user, require_admin
from ..models.orm import AuditLog, Job, Provider, ProviderModel, TextScore, User
from ..schemas.providers import (
    EXTRA_FIELDS,
    ModelCreate,
    ModelUpdate,
    ProviderCreate,
    ProviderUpdate,
)
from ..services import purge
from ..services.provider_config import to_config
from ..textbench.adapters import build_text_adapter
from ..textbench.service import canonical_of

router = APIRouter()
models_router = APIRouter()


async def _p50_map(session: AsyncSession, provider_ids: list[int]) -> dict[int, tuple[int, float]]:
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


def _provider_out(provider: Provider, stats: tuple[int, float] | None = None) -> dict:
    key = decrypt(provider.api_key_enc)
    extra = dict(provider.extra_json or {})
    info = protocol_info(provider.protocol)
    caps = capabilities(provider.protocol, extra)
    return {
        "id": provider.id,
        "name": provider.name,
        "protocol": provider.protocol,
        "protocol_label": info["label"],
        "modality": modality_of(provider.protocol),
        "base_url": provider.base_url,
        "task_path": extra.get("task_path") or info["default_task_path"],
        "auth_header": extra.get("auth_header") or info["default_auth_header"],
        "auth_prefix": extra.get("auth_prefix", info["default_auth_prefix"]),
        "stream": extra.get("stream") is not False,
        "reasoning_on": extra.get("reasoning_on"),
        "reasoning_off": extra.get("reasoning_off"),
        "supports_image_ref": caps["supports_image_ref"],
        "supports_video_ref": caps["supports_video_ref"],
        "notice": caps["notice"],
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
        "canonical_model": model.canonical_model or model.upstream_model,
        "price_per_run": model.price_per_run,
        "price_unit": model.price_unit,
        "ratios": model.ratios_json,
        "durations": model.durations_json,
        "resolutions": model.resolutions_json,
        "param_style": model.param_style,
        "input_mode": model.input_mode or "any",
        "enabled": model.enabled,
        "modality": model.modality or "video",
        "is_reference": bool(model.is_reference),
        "reference_tier": model.reference_tier,
        "context_window": model.context_window,
        "supports_tools": bool(model.supports_tools),
        "supports_reasoning": bool(model.supports_reasoning),
        "reasoning_effort": model.reasoning_effort,
        "reasoning_budget": model.reasoning_budget,
        "price_input": model.price_input or 0.0,
        "price_output": model.price_output or 0.0,
    }


def _check_reasoning(model: ProviderModel) -> None:
    """没勾「支持思考」时不能设思考强度和预算。"""
    wants = (model.reasoning_effort or "none") != "none" or model.reasoning_budget
    if wants and not model.supports_reasoning:
        raise AppError("VALIDATION_ERROR", "设置思考强度或思考预算前，请先勾选支持思考", 422)


def _check_reference(model: ProviderModel) -> None:
    """参照只用于代码生成模型；标为参照时必须给出等级，取消参照时清空等级。"""
    if not model.is_reference:
        model.reference_tier = None
        return
    if model.modality != "text":
        raise AppError("VALIDATION_ERROR", "只有代码生成模型可以设为参照", 422)
    if model.reference_tier not in ("A", "B"):
        raise AppError("VALIDATION_ERROR", "设为参照时请选择等级：A 官方直连或 B 可信云厂商", 422)


async def _get_provider(session: AsyncSession, provider_id: int) -> Provider:
    provider = await session.get(Provider, provider_id)
    if provider is None:
        raise AppError("NOT_FOUND", "平台不存在", 404)
    return provider


def _apply_extra(provider: Provider, payload: ProviderCreate | ProviderUpdate) -> None:
    extra = dict(provider.extra_json or {})
    fields = payload.model_fields_set
    for key in EXTRA_FIELDS:
        if key not in fields:
            continue
        value = getattr(payload, key)
        if isinstance(value, str):
            value = value.strip()
            if key == "task_path" and value:
                value = "/" + value.strip("/")
        if value in (None, ""):
            # auth_prefix 允许显式设为空串（不加前缀）
            if key == "auth_prefix" and value == "":
                extra[key] = ""
            else:
                extra.pop(key, None)
        else:
            extra[key] = value
    if not protocol_info(provider.protocol)["task_path_editable"]:
        extra.pop("task_path", None)
    provider.extra_json = extra


@router.get("/protocols")
async def list_protocols(_user: User = Depends(get_current_user)) -> list[dict]:
    return PROTOCOLS


@router.get("")
async def list_providers(
    modality: Literal["video", "text"] | None = Query(default=None),
    _user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> list[dict]:
    rows = (await session.scalars(select(Provider).order_by(Provider.id))).all()
    if modality:
        rows = [p for p in rows if modality_of(p.protocol) == modality]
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
        extra_json={},
    )
    _apply_extra(provider, payload)
    session.add(provider)
    session.add(AuditLog(user_id=admin.id, action="create_provider", target=payload.name))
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
    if payload.protocol:
        if modality_of(payload.protocol) != modality_of(provider.protocol):
            raise AppError(
                "VALIDATION_ERROR", "视频生成平台和代码生成平台不能互相切换，请新建一个平台", 422
            )
        provider.protocol = payload.protocol
    if payload.base_url:
        provider.base_url = payload.base_url.rstrip("/")
    if payload.api_key:
        provider.api_key_enc = encrypt(payload.api_key)
    if payload.concurrency is not None:
        provider.concurrency = payload.concurrency
    if payload.timeout_s is not None:
        provider.timeout_s = payload.timeout_s
    if payload.enabled is not None:
        if payload.enabled and not decrypt(provider.api_key_enc):
            raise AppError("VALIDATION_ERROR", "请先点「编辑」填写 API Key，再启用该平台", 422)
        provider.enabled = payload.enabled
    _apply_extra(provider, payload)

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


@router.delete("/{provider_id}")
async def delete_provider(
    provider_id: int,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """彻底删除平台、它的所有模型和全部记录；只想暂时不用请改为停用（PATCH enabled=false）。"""
    provider = await _get_provider(session, provider_id)
    name = provider.name
    counts = await purge.purge_provider(session, provider)
    session.add(
        AuditLog(user_id=admin.id, action="delete_provider", target=name, detail_json=counts)
    )
    await session.commit()
    return counts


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

    config = to_config(provider)
    try:
        async with httpx.AsyncClient(timeout=20) as http:
            if modality_of(provider.protocol) == "text":
                # 列表接口不可用时，用第一个启用的模型发一条极小的对话
                model = next((m.upstream_model for m in provider.models if m.enabled), None)
                result = await build_text_adapter(config, http).probe(model=model)
            else:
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
        canonical_model=(payload.canonical_model or "").strip() or None,
        price_per_run=payload.price_per_run,
        price_unit=payload.price_unit,
        ratios_json=payload.ratios,
        durations_json=payload.durations,
        resolutions_json=payload.resolutions,
        param_style=payload.param_style,
        input_mode=payload.input_mode,
        enabled=payload.enabled,
        modality=modality_of(provider.protocol),
        is_reference=payload.is_reference,
        reference_tier=payload.reference_tier,
        context_window=payload.context_window,
        supports_tools=payload.supports_tools,
        supports_reasoning=payload.supports_reasoning,
        reasoning_effort=payload.reasoning_effort,
        reasoning_budget=payload.reasoning_budget,
        price_input=payload.price_input,
        price_output=payload.price_output,
    )
    _check_reference(model)
    _check_reasoning(model)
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
    canonical_before = canonical_of(model)

    for field in (
        "alias",
        "upstream_model",
        "price_per_run",
        "price_unit",
        "param_style",
        "input_mode",
        "enabled",
        "is_reference",
        "supports_tools",
        "supports_reasoning",
        "price_input",
        "price_output",
    ):
        value = getattr(payload, field)
        if value is not None:
            setattr(model, field, value)
    if "canonical_model" in payload.model_fields_set:
        model.canonical_model = (payload.canonical_model or "").strip() or None
    if payload.ratios is not None:
        model.ratios_json = payload.ratios
    if payload.durations is not None:
        model.durations_json = payload.durations
    if payload.resolutions is not None:
        model.resolutions_json = payload.resolutions
    # 这几项允许显式清空
    if "reference_tier" in payload.model_fields_set:
        model.reference_tier = payload.reference_tier
    if "context_window" in payload.model_fields_set:
        model.context_window = payload.context_window
    if "reasoning_effort" in payload.model_fields_set:
        model.reasoning_effort = payload.reasoning_effort
    if "reasoning_budget" in payload.model_fields_set:
        model.reasoning_budget = payload.reasoning_budget
    _check_reference(model)
    _check_reasoning(model)
    # 标准模型名变了（含清空后回落到上游模型名）：已存的榜单成绩跟着改，
    # 否则榜单按旧名、画廊按新名分组，同一个模型会拆成两张卡
    if canonical_of(model) != canonical_before:
        await session.execute(
            update(TextScore)
            .where(TextScore.provider_model_id == model.id)
            .values(canonical_model=canonical_of(model))
        )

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


@models_router.delete("/{model_id}")
async def delete_model(
    model_id: int,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """彻底删除模型和它的全部记录（任务、生成的文件、成绩），删空的批次一起删。"""
    model = await session.get(ProviderModel, model_id)
    if model is None:
        raise AppError("NOT_FOUND", "模型不存在", 404)
    target = f"{model.provider_id}/{model.alias}"
    counts = await purge.purge_models(session, [model.id])
    session.add(
        AuditLog(user_id=admin.id, action="delete_model", target=target, detail_json=counts)
    )
    await session.commit()
    return counts
