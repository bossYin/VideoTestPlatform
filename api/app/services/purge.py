"""彻底删除：平台、模型，以及它们的全部记录（仅管理员）。

删模型时一并删掉：视频任务（含生成的文件、质检、评审）、文本任务（含 SVG 评分）、榜单成绩；
删完后没有任何任务的批次也一起删掉。有任务还在跑时拒绝删除，先取消批次。
"""

from __future__ import annotations

import logging

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.errors import AppError
from ..models.orm import Asset, Batch, Job, Provider, ProviderModel, TextJob, TextScore
from .runner import TERMINAL
from .storage import abs_path

log = logging.getLogger(__name__)


async def _check_idle(session: AsyncSession, model_ids: list[int]) -> None:
    busy = 0
    for table in (Job, TextJob):
        busy += (
            await session.scalar(
                select(func.count())
                .select_from(table)
                .where(table.provider_model_id.in_(model_ids), table.status.not_in(TERMINAL))
            )
            or 0
        )
    if busy:
        raise AppError("CONFLICT", f"还有 {busy} 个任务在运行，先取消相关批次再删除", 409)


async def purge_models(session: AsyncSession, model_ids: list[int]) -> dict[str, int]:
    """删除这些模型的全部记录和模型本身。返回各类删除数量。调用方负责 commit。"""
    if not model_ids:
        return {"jobs": 0, "text_jobs": 0, "scores": 0, "batches": 0, "files": 0}
    await _check_idle(session, model_ids)

    batch_ids: set[str] = set()
    for table in (Job, TextJob, TextScore):
        batch_ids.update(
            await session.scalars(
                select(table.batch_id).where(table.provider_model_id.in_(model_ids)).distinct()
            )
        )
    paths = list(
        await session.scalars(
            select(Asset.rel_path)
            .join(Job, Asset.job_id == Job.id)
            .where(Job.provider_model_id.in_(model_ids))
        )
    )

    # 资源、质检、评审随视频任务级联删除；SVG 评分随文本任务级联删除
    jobs = await session.execute(delete(Job).where(Job.provider_model_id.in_(model_ids)))
    text_jobs = await session.execute(
        delete(TextJob).where(TextJob.provider_model_id.in_(model_ids))
    )
    scores = await session.execute(
        delete(TextScore).where(TextScore.provider_model_id.in_(model_ids))
    )
    await session.execute(delete(ProviderModel).where(ProviderModel.id.in_(model_ids)))

    # 删空的批次一起删
    emptied = 0
    for batch_id in batch_ids:
        left = 0
        for table in (Job, TextJob, TextScore):
            left += (
                await session.scalar(
                    select(func.count()).select_from(table).where(table.batch_id == batch_id)
                )
                or 0
            )
        if left == 0:
            await session.execute(delete(Batch).where(Batch.id == batch_id))
            emptied += 1

    files = 0
    for rel in paths:
        try:
            path = abs_path(rel)
            if path.is_file():
                path.unlink()
                files += 1
        except (OSError, ValueError):
            log.warning("删除文件失败：%s", rel)
    return {
        "jobs": int(jobs.rowcount or 0),
        "text_jobs": int(text_jobs.rowcount or 0),
        "scores": int(scores.rowcount or 0),
        "batches": emptied,
        "files": files,
    }


async def purge_provider(session: AsyncSession, provider: Provider) -> dict[str, int]:
    model_ids = list(
        await session.scalars(
            select(ProviderModel.id).where(ProviderModel.provider_id == provider.id)
        )
    )
    counts = await purge_models(session, model_ids)
    await session.execute(delete(Provider).where(Provider.id == provider.id))
    return counts
