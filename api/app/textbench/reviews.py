"""SVG 图的人工评分（T7b，docs/11 · 11.5 第 5 类）：1 到 5 分，只给人看，不计入能力分。

一张图的分数是所有人评分的平均；一个通道的分数是它各张图平均分的平均（每张图权重相同，
不会因为某张图评的人多就被拉偏）。
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.orm import TextReview

MIN_SCORE = 1
MAX_SCORE = 5


def _round(value: float) -> float:
    return round(value, 2)


async def job_stats(
    session: AsyncSession, job_ids: list[str], user_id: int | None = None
) -> dict[str, dict[str, Any]]:
    """每张图的评分：{job_id: {"rating": 平均分, "rating_count": 人数, "my_score": 当前用户的分}}。"""
    if not job_ids:
        return {}
    rows = await session.scalars(select(TextReview).where(TextReview.text_job_id.in_(job_ids)))
    scores: dict[str, list[int]] = defaultdict(list)
    mine: dict[str, int] = {}
    for review in rows:
        scores[review.text_job_id].append(review.score)
        if user_id is not None and review.user_id == user_id:
            mine[review.text_job_id] = review.score
    return {
        job_id: {
            "rating": _round(sum(values) / len(values)),
            "rating_count": len(values),
            "my_score": mine.get(job_id),
        }
        for job_id, values in scores.items()
    }


async def attach(
    session: AsyncSession, gallery: list[dict[str, Any]], user_id: int | None = None
) -> None:
    """给画廊里每张图补上 rating / rating_count / my_score（没人评过的为 null / 0 / null）。"""
    job_ids = [e["job_id"] for item in gallery for e in item["entries"] if e.get("job_id")]
    stats = await job_stats(session, job_ids, user_id)
    for item in gallery:
        for entry in item["entries"]:
            stat = stats.get(entry.get("job_id") or "", {})
            entry["rating"] = stat.get("rating")
            entry["rating_count"] = stat.get("rating_count", 0)
            entry["my_score"] = stat.get("my_score")


def channel_ratings(gallery: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """每个通道的评分：画廊里每题第一张图的平均分再取平均（和画廊显示的图一致）。

    返回 {通道: {"rating": 平均分或 None, "rated": 评过的图数, "reviews": 评分总人次}}。
    """
    per_channel: dict[str, list[float]] = defaultdict(list)
    reviews: dict[str, int] = defaultdict(int)
    channels: set[str] = set()
    for item in gallery:
        first: dict[str, dict[str, Any]] = {}
        for entry in sorted(item["entries"], key=lambda e: e["sample_idx"]):
            first.setdefault(entry["channel"], entry)
        for channel, entry in first.items():
            channels.add(channel)
            if entry.get("rating") is not None:
                per_channel[channel].append(entry["rating"])
                reviews[channel] += entry.get("rating_count", 0)
    return {
        channel: {
            "rating": _round(sum(per_channel[channel]) / len(per_channel[channel]))
            if per_channel[channel]
            else None,
            "rated": len(per_channel[channel]),
            "reviews": reviews[channel],
        }
        for channel in channels
    }


async def set_score(
    session: AsyncSession,
    *,
    job_id: str,
    user_id: int,
    score: int | None,
    comment: str | None = None,
) -> None:
    """打分或改分；score 为 None 时撤销自己的评分。调用方负责校验图和提交事务。"""
    review = await session.scalar(
        select(TextReview).where(TextReview.text_job_id == job_id, TextReview.user_id == user_id)
    )
    if score is None:
        if review is not None:
            await session.delete(review)
        return
    if review is None:
        session.add(TextReview(text_job_id=job_id, user_id=user_id, score=score, comment=comment))
    else:
        review.score = score
        review.comment = comment
