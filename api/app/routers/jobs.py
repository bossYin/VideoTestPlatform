from __future__ import annotations

import httpx
from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.db import get_session
from ..core.errors import AppError
from ..deps import get_current_user
from ..models.orm import Asset, Job, Provider, ProviderModel, User
from ..services.downloader import fetch_asset

router = APIRouter()


def _asset_out(asset: Asset) -> dict:
    return {
        "id": asset.id,
        "kind": asset.kind,
        "url": f"/api/assets/{asset.id}/file",
        "thumb_url": f"/api/assets/{asset.id}/thumb" if asset.kind == "cover" else None,
        "width": asset.width,
        "height": asset.height,
        "duration_ms": asset.duration_ms,
        "fps": asset.fps,
        "codec": asset.codec,
        "bit_rate": asset.bit_rate,
        "bytes": asset.bytes,
        "sha256": asset.sha256,
    }


@router.get("/{job_id}")
async def get_job(
    job_id: str,
    _user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    job = await session.get(Job, job_id)
    if job is None:
        raise AppError("NOT_FOUND", "任务不存在", 404)

    provider = await session.get(Provider, job.provider_id)
    model = await session.get(ProviderModel, job.provider_model_id)
    assets = (
        await session.scalars(
            select(Asset).where(Asset.job_id == job_id).order_by(Asset.kind)
        )
    ).all()

    return {
        "id": job.id,
        "batch_id": job.batch_id,
        "status": job.status,
        "provider": provider.name if provider else None,
        "model": model.alias if model else None,
        "prompt": job.prompt,
        "ratio": job.ratio,
        "duration": job.duration,
        "resolution": job.resolution,
        "seed": job.seed,
        "cost": job.cost,
        "latency_ms": job.latency_ms,
        "retry_count": job.retry_count,
        "error_code": job.error_code,
        "error_msg": job.error_msg,
        "provider_task_id": job.provider_task_id,
        "assets": [_asset_out(a) for a in assets],
    }


@router.post("/{job_id}/fetch-asset")
async def fetch_job_asset(
    job_id: str,
    _user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    job = await session.get(Job, job_id)
    if job is None:
        raise AppError("NOT_FOUND", "任务不存在", 404)

    raw = job.raw_response_json or {}
    video_url = (raw.get("content") or {}).get("video_url")
    if not video_url:
        raise AppError("VALIDATION_ERROR", "该任务没有可用的 video_url", 422)

    try:
        async with httpx.AsyncClient() as http:
            asset = await fetch_asset(http, session, job, video_url)
    except Exception as exc:  # noqa: BLE001
        raise AppError("ASSET_DOWNLOAD_FAILED", str(exc) or type(exc).__name__, 502) from exc

    return _asset_out(asset)