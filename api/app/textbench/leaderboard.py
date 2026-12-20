"""长期榜单（docs/11 · 11.6「长期榜单」）。

榜单 = 同一题库、同一版本、同一档位下，每个通道最新的一条成绩（text_scores）。
新加一个通道只跑它自己，跑完就和已有成绩一起出现在这里。
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters.registry import protocol_info
from ..core.errors import AppError
from ..models.orm import Batch, Provider, ProviderModel, TextJob, TextScore
from . import reviews, stats
from .probes import svg as svg_probe
from .scores import CATEGORIES, stored_rates
from .service import canonical_of
from .suite import SuiteError, get_suite

# 成绩超过这么久标灰，提示可能已经过时
STALE_DAYS = 30
DEFAULT_TIER = "full"
# 综合排名在 rankings、vs_reference、compare 里用的键
OVERALL = "overall"


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _paired_all(
    mine: dict[str, stats.Rates], theirs: dict[str, stats.Rates], weights: dict[str, float]
) -> dict[str, Any]:
    """逐类配对比较，再加一条综合分的配对比较（两边都有全部类别时才有意义）。"""
    out: dict[str, Any] = {}
    if weights:
        out[OVERALL] = stats.composite_paired(mine, theirs, weights)
    for c in CATEGORIES:
        if mine.get(c) and theirs.get(c):
            out[c] = stats.paired(mine[c], theirs[c])
    return out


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
            "weights": {},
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
    rates_by_key = {str(s.provider_model_id): stored_rates(s) for s, _, _ in latest.values()}
    # 综合分的权重只在这张榜实际出现的类别里归一
    weights = stats.weights_for(
        [c for c in CATEGORIES if any(r.get(c) for r in rates_by_key.values())]
    )
    for score, model, provider in latest.values():
        key = str(score.provider_model_id)
        baseline = baselines.get(score.canonical_model)
        vs_reference = None
        if baseline is not None and baseline[0].id != score.id:
            theirs = stored_rates(baseline[0])
            vs_reference = _paired_all(rates_by_key[key], theirs, weights)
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
                "composite": stats.composite_score(rates_by_key[key], weights),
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
    if weights:
        rankings[OVERALL] = stats.rank_composite(list(rates_by_key.items()), weights)

    def order(row: dict[str, Any]) -> tuple[float, float, str]:
        overall = row["composite"]["score"]
        code = (row["categories"]["code"] or {}).get("score")
        return (
            -(overall if overall is not None else -1),
            -(code if code is not None else -1),
            row["key"],
        )

    rows.sort(key=order)
    return {
        "suite_id": suite_id,
        "version": version,
        "tier": tier,
        "versions": known,
        "weights": weights,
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
    weights = stats.weights_for([c for c in CATEGORIES if mine.get(c) or theirs.get(c)])
    return {"a": a, "b": b, "categories": _paired_all(mine, theirs, weights)}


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


async def drawings(
    session: AsyncSession,
    *,
    suite_id: str,
    version: str | None = None,
    user_id: int | None = None,
) -> dict[str, Any]:
    """榜单的画廊：每个通道在这个题库版本里最近一次画的 SVG（任何档位都算，包括「绘图」档）。

    version 不传时用题库当前版本；换了题库版本，旧版本画的图不再出现（和成绩一样按版本分开）。

    返回 {"channels": [通道信息], "items": 画廊（按题分组，同报告里的 svg_gallery）, "by_rating": [通道]}。
    channels 里标出每个标准模型当前的原厂通道（参照，A 级优先），榜单顶部用它；
    每个通道带人工评分（T7b），by_rating 是按评分从高到低的通道顺序，没评过的排在最后。
    """
    if not version:
        try:
            version = get_suite(suite_id).version
        except SuiteError:
            version = None
    finished = await session.execute(
        select(TextJob.provider_model_id, TextJob.batch_id, func.max(Batch.created_at))
        .join(Batch, TextJob.batch_id == Batch.id)
        .where(
            Batch.suite_id == suite_id,
            Batch.suite_version == version,
            TextJob.category == "svg",
            TextJob.status.in_(("succeeded", "failed")),
        )
        .group_by(TextJob.provider_model_id, TextJob.batch_id)
    )
    # 每个通道取最近的一个批次
    latest: dict[int, tuple[str, datetime | None]] = {}
    for model_id, batch_id, created in finished.all():
        current = latest.get(model_id)
        if current is None or (created and (current[1] is None or created > current[1])):
            latest[model_id] = (batch_id, created)
    if not latest:
        return {"channels": [], "items": [], "by_rating": []}

    pairs = await session.execute(
        select(ProviderModel, Provider)
        .join(Provider, ProviderModel.provider_id == Provider.id)
        .where(ProviderModel.id.in_(latest))
    )
    info = {m.id: (m, p) for m, p in pairs.all()}
    jobs = await session.scalars(
        select(TextJob).where(
            TextJob.category == "svg",
            TextJob.batch_id.in_({b for b, _ in latest.values()}),
            TextJob.provider_model_id.in_(latest),
        )
    )
    by_model: dict[int, list[TextJob]] = defaultdict(list)
    for job in jobs:
        if latest[job.provider_model_id][0] == job.batch_id:
            by_model[job.provider_model_id].append(job)

    # 每个标准模型的原厂通道：当前标了参照的，A 级优先。
    # 标准模型没填的通道按上游模型名归组，和批次页一致，也避免排序时拿 None 比较
    canonical = {model_id: canonical_of(model) for model_id, (model, _) in info.items()}
    originals: dict[str, ProviderModel] = {}
    for model_id, (model, _) in info.items():
        if not (model.is_reference and model.reference_tier in ("A", "B")):
            continue
        current = originals.get(canonical[model_id])
        if current is None or model.reference_tier < (current.reference_tier or "C"):
            originals[canonical[model_id]] = model

    channels = []
    for model_id, (model, provider) in info.items():
        channels.append(
            {
                "key": str(model_id),
                "provider_model_id": model_id,
                "provider_name": provider.name,
                "alias": model.alias,
                "canonical_model": canonical[model_id],
                "is_reference": bool(model.is_reference),
                "reference_tier": model.reference_tier if model.is_reference else None,
                "original": originals.get(canonical[model_id]) is model,
                "batch_id": latest[model_id][0],
                "created_at": _iso(latest[model_id][1]),
            }
        )
    channels.sort(key=lambda c: (c["canonical_model"], not c["original"], c["provider_name"]))
    try:
        items = get_suite(suite_id).items.get("svg", [])
    except SuiteError:
        items = []
    entries = [{"key": c["key"], "jobs": by_model[c["provider_model_id"]]} for c in channels]
    gallery = svg_probe.gallery(items, entries)
    await reviews.attach(session, gallery, user_id)
    ratings = reviews.channel_ratings(gallery)
    for channel in channels:
        rating = ratings.get(channel["key"], {})
        channel["rating"] = rating.get("rating")
        channel["rated"] = rating.get("rated", 0)
        channel["reviews"] = rating.get("reviews", 0)
    by_rating = sorted(
        channels,
        key=lambda c: (
            c["rating"] is None,
            -(c["rating"] or 0),
            -c["reviews"],
            c["canonical_model"],
            c["provider_name"],
        ),
    )
    return {"channels": channels, "items": gallery, "by_rating": [c["key"] for c in by_rating]}


async def remove_scores(
    session: AsyncSession, *, suite_id: str, version: str, tier: str, provider_model_id: int
) -> int:
    """从一张榜上删掉一个通道：删它在这张榜（题库、版本、档位）的全部成绩，旧成绩不会顶上来。

    涉及的批次记下 scores_removed，之后打开旧报告不会把成绩重新写回榜单。调用方负责 commit。
    """
    rows = list(
        await session.scalars(
            select(TextScore).where(
                TextScore.suite_id == suite_id,
                TextScore.suite_version == version,
                TextScore.tier == tier,
                TextScore.provider_model_id == provider_model_id,
            )
        )
    )
    for batch_id in {r.batch_id for r in rows}:
        batch = await session.get(Batch, batch_id)
        if batch is not None:
            batch.stats_json = {**(batch.stats_json or {}), "scores_removed": True}
    for row in rows:
        await session.delete(row)
    return len(rows)


async def remove_drawings(
    session: AsyncSession, *, suite_id: str, provider_model_id: int, version: str | None = None
) -> int:
    """从画廊删掉一个通道：删它在这个题库（给了 version 就只删这个版本）画过的全部 SVG（含评分），
    旧图不会顶上来。调用方负责 commit。"""
    batch_ids = select(Batch.id).where(Batch.suite_id == suite_id)
    if version:
        batch_ids = batch_ids.where(Batch.suite_version == version)
    result = await session.execute(
        delete(TextJob).where(
            TextJob.category == "svg",
            TextJob.provider_model_id == provider_model_id,
            TextJob.batch_id.in_(batch_ids),
            TextJob.status.in_(("succeeded", "failed", "cancelled")),
        )
    )
    return int(result.rowcount or 0)
