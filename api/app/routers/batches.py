from __future__ import annotations

from datetime import UTC, datetime
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.db import get_session
from ..core.errors import AppError
from ..deps import get_current_user
from ..models.orm import (
    Asset,
    AuditLog,
    Batch,
    Inspection,
    Job,
    Provider,
    ProviderModel,
    User,
)
from ..schemas.batches import BatchCreate
from ..services.batch_service import create_batch
from ..services.export import build_batch_xlsx
from ..services.references import refs_out

router = APIRouter()

STATUSES = [
    "pending",
    "queued",
    "submitted",
    "running",
    "downloading",
    "succeeded",
    "failed",
    "timeout",
    "cancelled",
]


def _iso(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def _checks_out(inspection: Inspection | None) -> list[dict]:
    if inspection is None:
        return []
    return [
        {
            "key": c.get("key"),
            "level": c.get("level"),
            "title": c.get("title"),
            "detail": c.get("detail"),
        }
        for c in (inspection.checks_json or [])
    ]


def _batch_out(batch: Batch, created_by: str | None = None) -> dict:
    return {
        "id": batch.id,
        "name": batch.name,
        "status": batch.status,
        "total_jobs": batch.total_jobs,
        "created_by": created_by,
        "stats": batch.stats_json,
        "created_at": _iso(batch.created_at),
        "updated_at": _iso(batch.updated_at),
    }


@router.post("", status_code=201)
async def post_batch(
    payload: BatchCreate,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    return await create_batch(session, user, payload)


@router.get("")
async def list_batches(
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    _user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    video = Batch.modality == "video"
    total = int(await session.scalar(select(func.count()).select_from(Batch).where(video)) or 0)
    rows = (
        await session.execute(
            select(Batch, User.username)
            .join(User, Batch.created_by == User.id)
            .where(video)
            .order_by(Batch.created_at.desc())
            .offset((page - 1) * size)
            .limit(size)
        )
    ).all()
    return {
        "items": [_batch_out(batch, username) for batch, username in rows],
        "total": total,
        "page": page,
        "size": size,
    }


@router.post("/{batch_id}/cancel")
async def cancel_batch(
    batch_id: str,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """取消批次：未完成的任务全部标为已取消，worker 不再提交或轮询它们。

    已提交到上游的任务上游可能仍会继续生成并计费，这里无法撤回。
    """
    batch = await session.get(Batch, batch_id)
    if batch is None:
        raise AppError("NOT_FOUND", "批次不存在", 404)
    now = datetime.now(UTC)
    result = await session.execute(
        update(Job)
        .where(
            Job.batch_id == batch_id,
            Job.status.in_(["pending", "queued", "submitted", "running", "downloading"]),
        )
        .values(status="cancelled", finished_at=now, updated_at=now)
    )
    batch.status = "cancelled"
    session.add(
        AuditLog(
            user_id=user.id,
            action="cancel_batch",
            target=batch_id,
            detail_json={"cancelled_jobs": int(result.rowcount or 0)},
        )
    )
    await session.commit()
    return {"batch_id": batch_id, "cancelled_jobs": int(result.rowcount or 0)}


@router.get("/{batch_id}")
async def get_batch(
    batch_id: str,
    _user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    batch = await session.get(Batch, batch_id)
    if batch is None or batch.modality == "text":
        raise AppError("NOT_FOUND", "批次不存在", 404)

    counts = dict(
        (
            await session.execute(
                select(Job.status, func.count())
                .where(Job.batch_id == batch_id)
                .group_by(Job.status)
            )
        ).all()
    )
    summary = {status: int(counts.get(status, 0)) for status in STATUSES}
    summary["total"] = sum(summary.values())
    summary["cost"] = round(
        float(
            await session.scalar(
                select(func.coalesce(func.sum(Job.cost), 0)).where(Job.batch_id == batch_id)
            )
            or 0
        ),
        2,
    )

    rows = (
        await session.execute(
            select(Job, Provider.name, ProviderModel.alias, ProviderModel.price_unit)
            .join(Provider, Job.provider_id == Provider.id)
            .join(ProviderModel, Job.provider_model_id == ProviderModel.id)
            .where(Job.batch_id == batch_id)
            .order_by(Job.idx)
        )
    ).all()

    job_ids = [job.id for job, _provider, _model, _unit in rows]
    asset_rows = (
        (await session.scalars(select(Asset).where(Asset.job_id.in_(job_ids)))).all()
        if job_ids
        else []
    )
    assets_by_job: dict[str, dict[str, Asset]] = {}
    for asset in asset_rows:
        assets_by_job.setdefault(asset.job_id, {})[asset.kind] = asset

    inspection_rows = (
        (await session.scalars(select(Inspection).where(Inspection.job_id.in_(job_ids)))).all()
        if job_ids
        else []
    )
    inspections_by_job = {row.job_id: row for row in inspection_rows}

    # 从提示词库挑了几条测时，每条的标题按提示词和素材对应回任务
    questions = (batch.stats_json or {}).get("questions") or []
    titles = {q["hash"]: q["title"] for q in questions}

    jobs = [
        {
            "id": job.id,
            "status": job.status,
            "provider": provider_name,
            "model": model_alias,
            "ratio": job.ratio,
            "duration": job.duration,
            "resolution": job.resolution,
            "seed": job.seed,
            "has_refs": bool(job.refs_json),
            "refs": refs_out(job.refs_json),
            "question": titles.get(job.prompt_hash),
            "checks": _checks_out(inspections_by_job.get(job.id)),
            "cost": job.cost,
            "billing": price_unit,
            "latency_ms": job.latency_ms,
            "submitted_at": _iso(job.submitted_at) if job.submitted_at else None,
            "finished_at": _iso(job.finished_at) if job.finished_at else None,
            "created_at": _iso(job.created_at),
            "verdict": inspections_by_job[job.id].verdict if job.id in inspections_by_job else None,
            "score": inspections_by_job[job.id].score if job.id in inspections_by_job else None,
            "error_code": job.error_code,
            "error_msg": job.error_msg,
            "video_url": (
                f"/api/assets/{assets_by_job[job.id]['video'].id}/file"
                if "video" in assets_by_job.get(job.id, {})
                else None
            ),
            "thumb_url": (
                f"/api/assets/{assets_by_job[job.id]['cover'].id}/thumb"
                if "cover" in assets_by_job.get(job.id, {})
                else None
            ),
        }
        for job, provider_name, model_alias, price_unit in rows
    ]

    batch_refs: dict[str, dict] = {}
    for job in jobs:
        for ref in job["refs"]:
            batch_refs.setdefault(ref["key"] + "|" + str(ref["role"]), ref)

    creator = await session.get(User, batch.created_by)
    return {
        "prompt": rows[0][0].prompt if rows and not questions else "",
        "questions": [
            {"title": q["title"], "prompt": q["prompt"], "refs": refs_out(q.get("refs"))}
            for q in questions
        ],
        "refs": [] if questions else list(batch_refs.values()),
        "batch": _batch_out(batch, creator.username if creator else None),
        "summary": summary,
        "jobs": jobs,
    }


@router.get("/{batch_id}/export.xlsx")
async def export_batch(
    batch_id: str,
    _user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> Response:
    batch = await session.get(Batch, batch_id)
    if batch is None:
        raise AppError("NOT_FOUND", "批次不存在", 404)
    data = await build_batch_xlsx(session, batch)
    safe = "".join(ch for ch in batch.name if ch not in '\\/:*?"<>|').strip() or batch.id
    filename = f"{safe}.xlsx"
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f"attachment; filename=\"{batch.id}.xlsx\"; filename*=UTF-8''{quote(filename)}"
        },
    )
