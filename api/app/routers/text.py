"""代码生成模型测评接口（代码里统称 text）：题库、可测模型、建批次、报告。"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.db import get_session
from ..core.errors import AppError
from ..deps import get_current_user, require_admin
from ..models.orm import AuditLog, Batch, TextJob, User
from ..textbench import leaderboard, reviews, service, timeline
from ..textbench.suite import SuiteError, list_probes, list_suites

router = APIRouter()


class TextBatchCreate(BaseModel):
    name: str = Field(default="", max_length=128)
    model_ids: list[int] = Field(min_length=1, max_length=50)
    suite_id: str = Field(default="default", min_length=1, max_length=64)
    tier: str = Field(default="quick", min_length=1, max_length=16)
    # tier 为 picked 时指定要测的题
    probe_ids: list[str] = Field(default_factory=list, max_length=500)


@router.get("/suites")
async def get_suites(_user: User = Depends(get_current_user)) -> list[dict]:
    return list_suites()


@router.get("/suites/{suite_id}/probes")
async def get_probes(suite_id: str, _user: User = Depends(get_current_user)) -> list[dict]:
    try:
        return list_probes(suite_id)
    except SuiteError as exc:
        raise AppError("NOT_FOUND", str(exc), 404) from exc


@router.get("/targets")
async def get_targets(
    _user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> list[dict]:
    return await service.list_targets(session)


@router.post("/batches", status_code=201)
async def create_batch(
    payload: TextBatchCreate,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    result = await service.create_text_batch(
        session,
        user,
        name=payload.name,
        model_ids=payload.model_ids,
        suite_id=payload.suite_id,
        tier=payload.tier,
        probe_ids=payload.probe_ids,
    )
    session.add(
        AuditLog(
            user_id=user.id,
            action="create_text_batch",
            target=result["batch_id"],
            detail_json=payload.model_dump(),
        )
    )
    await session.commit()
    return result


@router.get("/batches")
async def list_batches(
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    _user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    where = Batch.modality == "text"
    total = int(await session.scalar(select(func.count()).select_from(Batch).where(where)) or 0)
    rows = (
        await session.execute(
            select(Batch, User.username)
            .join(User, Batch.created_by == User.id)
            .where(where)
            .order_by(Batch.created_at.desc())
            .offset((page - 1) * size)
            .limit(size)
        )
    ).all()
    return {
        "items": [
            {
                "id": b.id,
                "name": b.name,
                "status": b.status,
                "suite_id": b.suite_id,
                "tier": b.tier,
                "total_jobs": b.total_jobs,
                "created_by": username,
                "created_at": b.created_at.isoformat() if b.created_at else None,
            }
            for b, username in rows
        ],
        "total": total,
        "page": page,
        "size": size,
    }


async def _text_batch(session: AsyncSession, batch_id: str) -> Batch:
    batch = await session.get(Batch, batch_id)
    if batch is None or batch.modality != "text":
        raise AppError("NOT_FOUND", "测评批次不存在", 404)
    return batch


@router.get("/batches/{batch_id}")
async def get_batch(
    batch_id: str,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    return await service.batch_report(
        session, await _text_batch(session, batch_id), user_id=user.id
    )


@router.post("/batches/{batch_id}/cancel")
async def cancel_batch(
    batch_id: str,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """取消批次：还没发出的调用不再发；正在进行的调用会跑完。"""
    batch = await _text_batch(session, batch_id)
    result = await session.execute(
        update(TextJob)
        .where(TextJob.batch_id == batch_id, TextJob.status.in_(["pending", "queued"]))
        .values(status="cancelled", finished_at=datetime.now(UTC))
    )
    batch.status = "cancelled"
    session.add(AuditLog(user_id=user.id, action="cancel_text_batch", target=batch_id))
    await session.commit()
    return {"cancelled": int(result.rowcount or 0)}


# ---------------- 榜单 ----------------


@router.get("/leaderboard")
async def get_leaderboard(
    suite_id: str = Query(default="default", min_length=1, max_length=64),
    version: str | None = Query(default=None, max_length=16),
    tier: str = Query(default=leaderboard.DEFAULT_TIER, min_length=1, max_length=16),
    _user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    return await leaderboard.board(session, suite_id=suite_id, version=version, tier=tier)


@router.get("/leaderboard/timeline")
async def get_timeline(
    suite_id: str = Query(default="default", min_length=1, max_length=64),
    canonical_model: str = Query(default="", max_length=128),
    days: int = Query(default=90),
    _user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """完整档的历次成绩。canonical_model 不传时取最近测过的模型，传 __all__ 不限模型。"""
    return await timeline.timeline(
        session, suite_id=suite_id, canonical_model=canonical_model, days=days
    )


@router.get("/leaderboard/compare")
async def compare_scores(
    a: str = Query(min_length=1, max_length=32),
    b: str = Query(min_length=1, max_length=32),
    _user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    return await leaderboard.compare(session, a, b)


@router.get("/leaderboard/drawings")
async def leaderboard_drawings(
    suite_id: str = Query(default="default", min_length=1, max_length=64),
    version: str | None = Query(default=None, max_length=16),
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    return await leaderboard.drawings(
        session, suite_id=suite_id, version=version or None, user_id=user.id
    )


@router.delete("/leaderboard/scores")
async def delete_board_scores(
    suite_id: str = Query(min_length=1, max_length=64),
    version: str = Query(min_length=1, max_length=16),
    tier: str = Query(min_length=1, max_length=16),
    provider_model_id: int = Query(),
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """管理员从一张榜上删掉一个通道的成绩。"""
    removed = await leaderboard.remove_scores(
        session,
        suite_id=suite_id,
        version=version,
        tier=tier,
        provider_model_id=provider_model_id,
    )
    if removed == 0:
        raise AppError("NOT_FOUND", "这张榜上没有该通道的成绩", 404)
    session.add(
        AuditLog(
            user_id=admin.id,
            action="delete_board_scores",
            target=str(provider_model_id),
            detail_json={"suite_id": suite_id, "version": version, "tier": tier, "rows": removed},
        )
    )
    await session.commit()
    return {"removed": removed}


@router.delete("/leaderboard/drawings")
async def delete_board_drawings(
    suite_id: str = Query(min_length=1, max_length=64),
    provider_model_id: int = Query(),
    version: str | None = Query(default=None, max_length=16),
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """管理员从画廊删掉一个通道画过的图（给了 version 就只删这个题库版本的）。"""
    removed = await leaderboard.remove_drawings(
        session, suite_id=suite_id, provider_model_id=provider_model_id, version=version or None
    )
    if removed == 0:
        raise AppError("NOT_FOUND", "画廊里没有该通道的图", 404)
    session.add(
        AuditLog(
            user_id=admin.id,
            action="delete_board_drawings",
            target=str(provider_model_id),
            detail_json={"suite_id": suite_id, "version": version, "jobs": removed},
        )
    )
    await session.commit()
    return {"removed": removed}


class SvgReviewIn(BaseModel):
    # null 表示撤销自己的评分
    score: int | None = Field(default=None, ge=reviews.MIN_SCORE, le=reviews.MAX_SCORE)
    comment: str | None = Field(default=None, max_length=500)


@router.put("/jobs/{job_id}/review")
async def review_svg(
    job_id: str,
    payload: SvgReviewIn,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """给一张 SVG 图打 1 到 5 分（再打覆盖，score 为 null 撤销）。只给人看，不计入能力分。"""
    job = await session.get(TextJob, job_id)
    if job is None or job.category != "svg":
        raise AppError("NOT_FOUND", "图不存在", 404)
    if not (job.grade_json or {}).get("valid"):
        raise AppError("VALIDATION_ERROR", "这张图没画出来，不能评分", 422)
    await reviews.set_score(
        session, job_id=job_id, user_id=user.id, score=payload.score, comment=payload.comment
    )
    await session.commit()
    stat = (await reviews.job_stats(session, [job_id], user.id)).get(job_id, {})
    return {
        "job_id": job_id,
        "rating": stat.get("rating"),
        "rating_count": stat.get("rating_count", 0),
        "my_score": stat.get("my_score"),
    }


@router.get("/leaderboard/history")
async def score_history(
    provider_model_id: int,
    suite_id: str = Query(min_length=1, max_length=64),
    version: str = Query(min_length=1, max_length=16),
    tier: str = Query(default=leaderboard.DEFAULT_TIER, min_length=1, max_length=16),
    _user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
) -> list[dict]:
    return await leaderboard.history(
        session, provider_model_id=provider_model_id, suite_id=suite_id, version=version, tier=tier
    )
