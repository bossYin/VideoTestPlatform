"""能力分、通道之间的比较和榜单成绩（docs/11 · 11.6）。

报告里每个通道各类别的汇总（code / tools / long_context）都带 items（每道题的通过率），
这里在此基础上加置信区间、做排名和配对比较，批次结束时把成绩写入 text_scores。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.security import new_id
from ..models.orm import Batch, TextScore
from . import stats

# 计入能力分的类别（指纹、性能不计分）
CATEGORIES = ("code", "tools", "long_context")
FINISHED = ("done", "partial")


def item_rates(summary: dict[str, Any] | None) -> stats.Rates:
    if not summary:
        return {}
    return {
        item["probe_id"]: item["rate"]
        for item in summary.get("items") or []
        if item.get("rate") is not None
    }


def channel_key(channel: dict[str, Any]) -> str:
    return str(channel["provider_model_id"])


def add_intervals(channels: list[dict[str, Any]]) -> None:
    """给每个通道每个类别的汇总加上 95% 置信区间 ci（0 到 100）。"""
    for channel in channels:
        for category in CATEGORIES:
            summary = channel.get(category)
            if summary:
                summary["ci"] = stats.category_score(item_rates(summary))["ci"]


def comparison(channels: list[dict[str, Any]]) -> dict[str, Any]:
    """每个类别：排名和梯队，以及所有通道两两的配对比较。"""
    out: dict[str, Any] = {}
    for category in CATEGORIES:
        entries = [
            (channel_key(c), item_rates(c.get(category))) for c in channels if c.get(category)
        ]
        if not entries:
            continue
        out[category] = {"ranking": stats.rank(entries), "pairs": stats.all_pairs(entries)}
    return out


def vs_reference(channel: dict[str, Any], reference: dict[str, Any]) -> dict[str, Any]:
    """目标通道对比同一标准模型的参照（原厂），每个类别一条配对比较。"""
    out = {}
    for category in CATEGORIES:
        mine, theirs = channel.get(category), reference.get(category)
        if mine and theirs:
            out[category] = stats.paired(item_rates(mine), item_rates(theirs))
    return out


def _category_json(category: str, summary: dict[str, Any]) -> dict[str, Any]:
    rates = item_rates(summary)
    data: dict[str, Any] = {**stats.category_score(rates), "rates": rates}
    for key in ("by_type", "by_difficulty", "effective", "truncation", "failed_checks"):
        if summary.get(key) is not None:
            data[key] = summary[key]
    return data


def score_json(channel: dict[str, Any]) -> dict[str, Any]:
    return {
        category: _category_json(category, channel[category])
        for category in CATEGORIES
        if channel.get(category)
    }


def perf_json(channel: dict[str, Any]) -> dict[str, Any]:
    perf = channel.get("perf") or {}
    items = sum(len(item_rates(channel.get(c))) for c in CATEGORIES)
    cost = perf.get("cost")
    return {
        "ttft_p50_ms": perf.get("ttft_p50_ms"),
        "ttft_p90_ms": perf.get("ttft_p90_ms"),
        "speed_p50_tps": perf.get("speed_p50_tps"),
        "error_rate": perf.get("error_rate"),
        "cost": cost,
        # 每道能力题平均花多少钱（含采样次数）
        "cost_per_item": round(cost / items, 6) if cost is not None and items else None,
    }


async def save_scores(session: AsyncSession, batch: Batch, channels: list[dict[str, Any]]) -> int:
    """批次结束后写入（或覆盖）每个通道的榜单成绩。返回写入的行数。"""
    if batch.status not in FINISHED:
        return 0
    existing = {
        row.provider_model_id: row
        for row in await session.scalars(select(TextScore).where(TextScore.batch_id == batch.id))
    }
    written = 0
    for channel in channels:
        scores = score_json(channel)
        if not scores:
            continue
        row = existing.get(channel["provider_model_id"])
        if row is None:
            row = TextScore(
                id=new_id("ts"),
                batch_id=batch.id,
                provider_model_id=channel["provider_model_id"],
            )
            session.add(row)
        row.canonical_model = channel["canonical_model"]
        row.suite_id = batch.suite_id or ""
        row.suite_version = batch.suite_version or ""
        row.tier = batch.tier or ""
        row.is_reference = bool(channel["is_reference"])
        row.scores_json = scores
        row.perf_json = perf_json(channel)
        written += 1
    await session.commit()
    return written


async def has_scores(session: AsyncSession, batch_id: str) -> bool:
    found = await session.scalar(
        select(TextScore.id).where(TextScore.batch_id == batch_id).limit(1)
    )
    return found is not None
