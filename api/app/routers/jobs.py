from __future__ import annotations

import httpx
from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.db import get_session
from ..core.errors import AppError
from ..core.security import new_id
from ..deps import get_current_user
from ..inspector.pipeline import run_inspection
from ..models.orm import (
    AuditLog,
    Asset,
    Batch,
    Inspection,
    Job,
    Provider,
    ProviderModel,
    Review,
    User,
)
from ..schemas.jobs import ReviewIn
from ..adapters.registry import build_adapter
from ..services.downloader import fetch_asset
from ..services.provider_config import to_config

router = APIRouter()

DIMENSIONS = ("quality", "motion", "consistency", "usable")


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
        "phash": asset.phash,
    }


def _inspection_out(inspection: Inspection | None) -> dict | None:
    if inspection is None:
        return None
    return {
        "verdict": inspection.verdict,
        "score": inspection.score,
        "checks": inspection.checks_json,
        "engine_version": inspection.engine_version,
    }


def _review_out(review: Review | None) -> dict | None:
    if review is None:
        return None
    return {"dims": review.dims_json, "comment": review.comment}


@router.get("/{job_id}")
async def get_job(
    job_id: str,
    user: User = Depends(get_current_user),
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
    inspection = await session.scalar(
        select(Inspection).where(Inspection.job_id == job_id)
    )
    review = await session.scalar(
        select(Review).where(Review.job_id == job_id, Review.user_id == user.id)
    )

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
        "references": [
            {k: v for k, v in ref.items() if k != "ref_id"}
            | ({"url": f"/api/references/{ref['ref_id']}/file"} if ref.get("ref_id") else {})
            for ref in (job.refs_json or [])
        ],
        "assets": [_asset_out(asset) for asset in assets],
        "inspection": _inspection_out(inspection),
        "review": _review_out(review),
    }


RETRYABLE = {"failed", "timeout", "cancelled"}


@router.post("/{job_id}/retry")
async def retry_job(
    job_id: str,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """失败 / 超时 / 已取消的任务重新提交一次（会重新计费）。"""
    job = await session.get(Job, job_id)
    if job is None:
        raise AppError("NOT_FOUND", "任务不存在", 404)
    if job.status not in RETRYABLE:
        raise AppError("VALIDATION_ERROR", "只有失败、超时或已取消的任务可以重试", 422)

    job.status = "pending"
    job.provider_task_id = None
    job.idem_key = None
    job.error_code = None
    job.error_msg = None
    job.worker_id = None
    job.claimed_at = None
    job.submitted_at = None
    job.generated_at = None
    job.finished_at = None
    job.latency_ms = None
    job.retry_count = 0
    batch = await session.get(Batch, job.batch_id)
    if batch is not None:
        batch.status = "running"
    session.add(AuditLog(user_id=user.id, action="retry_job", target=job.id))
    await session.commit()
    return {"id": job.id, "status": job.status}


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
    provider = await session.get(Provider, job.provider_id)
    if provider is None:
        raise AppError("NOT_FOUND", "平台不存在", 404)

    try:
        async with httpx.AsyncClient() as http:
            adapter = build_adapter(to_config(provider), http)
            video_url = adapter.result_url(job.provider_task_id or "", raw)
            if not video_url:
                raise AppError("VALIDATION_ERROR", "该任务没有可用的视频地址", 422)
            asset = await fetch_asset(
                http, session, job, video_url, adapter.download_headers()
            )
    except AppError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise AppError("ASSET_DOWNLOAD_FAILED", str(exc) or type(exc).__name__, 502) from exc

    return _asset_out(asset)


@router.post("/{job_id}/inspect")
async def inspect_job(
    job_id: str,
    _user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    job = await session.get(Job, job_id)
    if job is None:
        raise AppError("NOT_FOUND", "任务不存在", 404)

    asset = await session.scalar(
        select(Asset)
        .where(Asset.job_id == job_id, Asset.kind == "video")
        .order_by(Asset.created_at.desc())
        .limit(1)
    )
    if asset is None:
        raise AppError("VALIDATION_ERROR", "该任务还没有视频文件", 422)

    try:
        inspection = await run_inspection(session, job, asset)
    except Exception as exc:  # noqa: BLE001
        raise AppError("INSPECTION_FAILED", str(exc) or type(exc).__name__, 500) from exc
    return _inspection_out(inspection) or {}


@router.post("/{job_id}/review")
async def review_job(
    job_id: str,
    payload: ReviewIn,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    job = await session.get(Job, job_id)
    if job is None:
        raise AppError("NOT_FOUND", "任务不存在", 404)

    dims: dict[str, int] = {}
    for key in DIMENSIONS:
        value = payload.dims.get(key)
        if not isinstance(value, int) or value < 1 or value > 5:
            raise AppError("VALIDATION_ERROR", f"{key} 必须是 1 到 5 的整数", 422)
        dims[key] = value

    review = await session.scalar(
        select(Review).where(Review.job_id == job_id, Review.user_id == user.id)
    )
    if review is None:
        review = Review(
            id=new_id("r"),
            job_id=job_id,
            user_id=user.id,
            dims_json=dims,
            comment=payload.comment,
        )
        session.add(review)
    else:
        review.dims_json = dims
        review.comment = payload.comment

    await session.commit()
    await session.refresh(review)
    return _review_out(review) or {}