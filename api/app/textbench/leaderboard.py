"""长期榜单（docs/11 · 11.6「长期榜单」）。

榜单 = 同一题库、同一版本、同一档位下，每个通道最新的一条成绩（text_scores）。
新加一个通道只跑它自己，跑完就和已有成绩一起出现在这里。
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters.registry import protocol_info
from ..core.errors import AppError
from ..models.orm import Provider, ProviderModel, TextScore
from . import stats
from .scores import CATEGORIES, stored_rates

# 成绩超过这么久标灰，提示可能已经过时
STALE_DAYS = 30
DEFAULT_TIER = "full"


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


async def versions(session: AsyncSession, suite_id: str, tier: str) -> list[dict[str, Any]]:
    """某个题库在某个档位下出现过的版本，最新的在前。"""
    rows = await session.execute(
        select(
            TextScore.suite_version,
            func.count(TextScore.id),
            func.count(func.distinct(TextScore.provider_model_id)),
            func.max(TextScore.created_at),
        )
        .where(TextScore.suite_id == suite_id, TextScore.tier == tier)
        .group_by(TextScore.suite_version)
        .order_by(func.max(TextScore.created_at).desc())
    )
    return [
        {"version": v, "scores": n, "channels": c, "latest": _iso(latest)}
        for v, n, c, latest in rows.all()
    ]


async def _scores(
    session: AsyncSession, suite_id: str, version: str, tier: str
) -> list[tuple[TextScore, ProviderModel, Provider]]:
    rows = await session.execute(
        select(TextScore, ProviderModel, Provider)
        .join(ProviderModel, TextScore.provider_model_id == ProviderModel.id)
        .join(Provider, ProviderModel.provider_id == Provider.id)
        .where(
            TextScore.suite_id == suite_id,
            TextScore.suite_version == version,
            TextScore.tier == tier,
        )
        .order_by(TextScore.created_at.desc())
    )
    return list(rows.all())


def _category(row: TextScore, category: str) -> dict[str, Any] | None:
    data = (row.scores_json or {}).get(category)
    if not data:
        return None
    return {
        "score": data.get("score"),
        "ci": data.get("ci"),
        "items": data.get("items"),
        **({"effective": data["effective"]} if data.get("effective") else {}),
        **({"truncation": data["truncation"]} if data.get("truncation") else {}),
    }


async def board(
    session: AsyncSession,
    *,
    suite_id: str,
    version: str | None = None,
    tier: str = DEFAULT_TIER,
) -> dict[str, Any]:
    """一张榜：每个通道最新一条成绩，各类别的排名和梯队，以及和原厂基准的差距。"""
    known = await versions(session, suite_id, tier)
    if version is None:
        version = known[0]["version"] if known else None
    if version is None:
        return {
            "suite_id": suite_id,
            "version": None,
            "tier": tier,
            "versions": known,
            "rows": [],
            "rankings": {},
        }

    latest: dict[int, tuple[TextScore, ProviderModel, Provider]] = {}
    history: dict[int, int] = defaultdict(int)
    for score, model, provider in await _scores(session, suite_id, version, tier):
        history[score.provider_model_id] += 1
        latest.setdefault(score.provider_model_id, (score, model, provider))

    # 每个标准模型的原厂基准：A 级优先，同级取最新
    baselines: dict[str, tuple[TextScore, ProviderModel]] = {}
    for score, model, _ in latest.values():
        if not score.is_reference:
            continue
        current = baselines.get(score.canonical_model)
        rank = model.reference_tier or "C"
        if current is None or rank < (current[1].reference_tier or "C"):
            baselines[score.canonical_model] = (score, model)

    now = datetime.now(UTC)
    rows = []
    rates_by_key: dict[str, dict[str, stats.Rates]] = {}
    for score, model, provider in latest.values():
        key = str(score.provider_model_id)
        rates_by_key[key] = stored_rates(score)
        baseline = baselines.get(score.canonical_model)
        vs_reference = None
        if baseline is not None and baseline[0].id != score.id:
            theirs = stored_rates(baseline[0])
            vs_reference = {
                c: stats.paired(rates_by_key[key][c], theirs[c])
                for c in CATEGORIES
                if rates_by_key[key].get(c) and theirs.get(c)
            }
        created = _aware(score.created_at) if score.created_at else None
        evidence = score.evidence_json or {}
        rows.append(
            {
                "key": key,
                "score_id": score.id,
                "batch_id": score.batch_id,
                "provider_model_id": score.provider_model_id,
                "provider_id": provider.id,
                "provider_name": provider.name,
                "alias": model.alias,
                "canonical_model": score.canonical_model,
                "protocol_label": protocol_info(provider.protocol)["label"],
                "is_reference": score.is_reference,
                "reference_tier": model.reference_tier if score.is_reference else None,
                "categories": {c: _category(score, c) for c in CATEGORIES},
                "perf": score.perf_json or {},
                "verdict": score.verdict,
                "verdict_label": evidence.get("label"),
                "verdict_level": evidence.get("level"),
                "verdict_evidence": evidence.get("evidence") or [],
                "vs_reference": vs_reference,
                "created_at": _iso(score.created_at),
                "stale": bool(created and now - created > timedelta(days=STALE_DAYS)),
                "runs": history[score.provider_model_id],
            }
        )

    rankings = {}
    for category in CATEGORIES:
        entries = [(k, r[category]) for k, r in rates_by_key.items() if r.get(category)]
        if entries:
            rankings[category] = stats.rank(entries)
    rows.sort(key=lambda r: (-((r["categories"]["code"] or {}).get("score") or -1), r["key"]))
    return {
        "suite_id": suite_id,
        "version": version,
        "tier": tier,
        "versions": known,
        "rows": rows,
        "rankings": rankings,
    }


async def _score(session: AsyncSession, score_id: str) -> TextScore:
    row = await session.get(TextScore, score_id)
    if row is None:
        raise AppError("NOT_FOUND", "成绩不存在", 404)
    return row


async def compare(session: AsyncSession, a: str, b: str) -> dict[str, Any]:
    """榜单上任选两条成绩，逐类配对比较。两条成绩必须来自同一题库版本。"""
    first, second = await _score(session, a), await _score(session, b)
    if (first.suite_id, first.suite_version) != (second.suite_id, second.suite_version):
        raise AppError("VALIDATION_ERROR", "两条成绩来自不同的题库版本，不能比较", 422)
    mine, theirs = stored_rates(first), stored_rates(second)
    return {
        "a": a,
        "b": b,
        "categories": {
            c: stats.paired(mine[c], theirs[c]) for c in CATEGORIES if mine.get(c) and theirs.get(c)
        },
    }


async def history(
    session: AsyncSession, *, provider_model_id: int, suite_id: str, version: str, tier: str
) -> list[dict[str, Any]]:
    """同一通道在同一张榜下的历次成绩，用来发现间歇性降智或中转偷偷换了上游。"""
    rows = await session.scalars(
        select(TextScore)
        .where(
            TextScore.provider_model_id == provider_model_id,
            TextScore.suite_id == suite_id,
            TextScore.suite_version == version,
            TextScore.tier == tier,
        )
        .order_by(TextScore.created_at.desc())
    )
    return [
        {
            "score_id": r.id,
            "batch_id": r.batch_id,
            "created_at": _iso(r.created_at),
            "categories": {c: _category(r, c) for c in CATEGORIES},
            "verdict": r.verdict,
            "verdict_label": (r.evidence_json or {}).get("label"),
        }
        for r in rows
    ]
