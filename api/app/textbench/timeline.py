"""榜单的历史趋势和模型对比（docs/11 · 11.6）。

只看完整档。题库改一个字版本号就变，所以这里跨版本取成绩，再按「计分题有没有变」划分改题：
变了才算一次改题，图上画竖线，前后的分数不连线；只改指纹题、画图题或说明不算。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.errors import AppError
from ..models.orm import Batch, Provider, ProviderModel, TextScore
from . import stats
from .leaderboard import DEFAULT_TIER, _aware, _category
from .scores import CATEGORIES, stored_rates
from .suite import SuiteError, discover, get_suite

# 不限标准模型，用来把不同模型放在一张图里
ALL_MODELS = "__all__"
DAYS = (30, 90, 180, 0)
MAX_POINTS = 300


def _current(suite_id: str) -> tuple[str, str, datetime] | None:
    """题库现在的版本、计分题标识和最后修改时间；题库不在了返回 None。"""
    try:
        suite = get_suite(suite_id)
        root = discover()[suite_id][0]
    except (SuiteError, KeyError):
        return None
    changed = max(p.stat().st_mtime for p in root.rglob("*") if p.is_file())
    return suite.version, suite.scored_hash(), datetime.fromtimestamp(changed, UTC)


async def _revisions(
    session: AsyncSession, suite_id: str
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """历次改题的时间，以及每个批次用的是第几次改题后的题目（0 为最初的题目）。

    以前的批次没记计分题标识，用题库版本代替；同一版本后来记过标识的，按那个标识算。
    """
    batches = (
        await session.scalars(
            select(Batch)
            .where(
                Batch.id.in_(
                    select(TextScore.batch_id).where(
                        TextScore.suite_id == suite_id, TextScore.tier == DEFAULT_TIER
                    )
                )
            )
            .order_by(Batch.created_at)
        )
    ).all()
    now = _current(suite_id)
    known = {now[0]: now[1]} if now else {}
    for b in batches:
        recorded = (b.stats_json or {}).get("scored_hash")
        if recorded:
            known[b.suite_version or ""] = recorded

    revisions: list[dict[str, Any]] = []
    used: dict[str, int] = {}
    last: str | None = None
    for b in batches:
        mark = known.get(b.suite_version or "", b.suite_version or "")
        if last is not None and mark != last:
            at = _aware(b.created_at).isoformat()
            revisions.append({"no": len(revisions) + 1, "at": at})
        last = mark
        used[b.id] = len(revisions)
    # 改完还没测过：按题库文件的修改时间标出来
    if now and last is not None and now[1] != last:
        revisions.append({"no": len(revisions) + 1, "at": now[2].isoformat()})
    return revisions, used


async def timeline(
    session: AsyncSession, *, suite_id: str, canonical_model: str = "", days: int = 90
) -> dict[str, Any]:
    if days not in DAYS:
        raise AppError("VALIDATION_ERROR", "时间范围只支持近 30、90、180 天或全部", 422)
    query = (
        select(TextScore, ProviderModel, Provider, Batch)
        .join(ProviderModel, TextScore.provider_model_id == ProviderModel.id)
        .join(Provider, ProviderModel.provider_id == Provider.id)
        .join(Batch, TextScore.batch_id == Batch.id)
        .where(TextScore.suite_id == suite_id, TextScore.tier == DEFAULT_TIER)
        .order_by(TextScore.created_at.desc())
    )
    if days:
        query = query.where(TextScore.created_at >= datetime.now(UTC) - timedelta(days=days))
    rows = list((await session.execute(query)).all())
    # 最近测过的排前面
    models = list(dict.fromkeys(score.canonical_model for score, *_ in rows))
    selected = canonical_model or (models[0] if models else "")
    if selected != ALL_MODELS:
        rows = [r for r in rows if r[0].canonical_model == selected]
    rows = rows[:MAX_POINTS]
    revisions, used = await _revisions(session, suite_id)

    rates = {score.id: stored_rates(score) for score, *_ in rows}
    weights = stats.weights_for([c for c in CATEGORIES if any(r.get(c) for r in rates.values())])
    series: dict[str, dict[str, Any]] = {}
    for score, model, provider, batch in reversed(rows):
        perf = score.perf_json or {}
        effort = perf.get("reasoning_effort") or ""
        key = f"{model.id}:{effort}"
        entry = series.setdefault(
            key,
            {
                "key": key,
                "provider_model_id": model.id,
                "provider_name": provider.name,
                "alias": model.alias,
                "canonical_model": score.canonical_model,
                "reference_tier": model.reference_tier if score.is_reference else None,
                "reasoning_effort": effort,
                "points": [],
            },
        )
        entry["points"].append(
            {
                "score_id": score.id,
                "batch_id": score.batch_id,
                "batch_name": batch.name,
                "tested_at": _aware(score.created_at).isoformat(),
                "revision": used.get(score.batch_id, 0),
                "composite": stats.composite_score(rates[score.id], weights),
                "categories": {c: _category(score, c) for c in CATEGORIES},
                "perf": perf,
            }
        )
    return {
        "suite_id": suite_id,
        "days": days,
        "models": models,
        "selected": selected,
        "weights": weights,
        "revisions": revisions,
        "series": sorted(
            series.values(),
            key=lambda s: (s["canonical_model"], s["reference_tier"] or "Z", s["provider_name"]),
        ),
    }
