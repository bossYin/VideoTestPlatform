"""能力分、通道之间的比较和榜单成绩（docs/11 · 11.6）。

报告里每个通道各类别的汇总（code / contest / tools / long_context）都带 items（每道题的通过率），
这里在此基础上加置信区间、做排名和配对比较，批次结束时把成绩写入 text_scores。
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.security import new_id
from ..models.orm import Batch, Provider, ProviderModel, TextScore
from . import stats, verdict
from .probes import fingerprint
from .suite import PICK_TIER, SCORED_CATEGORIES

# 计入能力分的类别（指纹、性能不计分）
CATEGORIES = SCORED_CATEGORIES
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


def channel_rates(channel: dict[str, Any]) -> dict[str, stats.Rates]:
    """报告里一个通道各类别每道题的通过率。"""
    return {c: item_rates(channel.get(c)) for c in CATEGORIES if channel.get(c)}


def stored_rates(row: TextScore) -> dict[str, stats.Rates]:
    return {
        c: (row.scores_json or {})[c].get("rates") or {}
        for c in CATEGORIES
        if (row.scores_json or {}).get(c)
    }


def vs_reference(mine: dict[str, stats.Rates], theirs: dict[str, stats.Rates]) -> dict[str, Any]:
    """目标通道对比同一标准模型的参照（原厂），每个类别一条配对比较。"""
    return {
        c: stats.paired(mine[c], theirs[c]) for c in CATEGORIES if mine.get(c) and theirs.get(c)
    }


# ---------------- 原厂基准 ----------------


def fingerprint_json(protocol: str, observations: list[fingerprint.Observation]) -> dict[str, Any]:
    """存进成绩的指纹观测：以后别的批次可以直接拿这条基准比对分词指纹，不用重新调用参照。"""
    return {"protocol": protocol, "observations": [asdict(o) for o in observations]}


def stored_observations(row: TextScore) -> list[fingerprint.Observation] | None:
    data = (row.scores_json or {}).get("fingerprint")
    if not data:
        return None
    return [fingerprint.Observation(**o) for o in data.get("observations") or []]


def _cache_suspect(observations: list[fingerprint.Observation] | None) -> bool:
    return bool(observations) and fingerprint.check_cache(observations)["status"] == "suspect"


async def _latest_scores(
    session: AsyncSession, batch: Batch, canonicals: set[str], *, reference: bool
) -> list[tuple[TextScore, ProviderModel, Provider]]:
    """同一题库版本下（不含本批次）每个通道最新的一条成绩，完整档优先。"""
    if not canonicals:
        return []
    rows = await session.execute(
        select(TextScore, ProviderModel, Provider)
        .join(ProviderModel, TextScore.provider_model_id == ProviderModel.id)
        .join(Provider, ProviderModel.provider_id == Provider.id)
        .where(
            TextScore.suite_id == (batch.suite_id or ""),
            TextScore.suite_version == (batch.suite_version or ""),
            TextScore.batch_id != batch.id,
            # 只挑了几道题的成绩不当基准
            TextScore.tier != PICK_TIER,
            TextScore.canonical_model.in_(canonicals),
            TextScore.is_reference.is_(reference),
        )
        .order_by(TextScore.created_at.desc())
    )
    best: dict[int, tuple[TextScore, ProviderModel, Provider]] = {}
    for score, model, provider in rows.all():
        current = best.get(score.provider_model_id)
        # 同一通道：完整档优先，同档取最新（已按时间倒序）
        if current is None or (current[0].tier != "full" and score.tier == "full"):
            best[score.provider_model_id] = (score, model, provider)
    return list(best.values())


async def stored_baselines(
    session: AsyncSession, batch: Batch, canonicals: set[str]
) -> dict[str, dict[str, Any]]:
    """本批次没带参照的标准模型：取库里最新的原厂基准（A 级优先，其次 B、C）。"""
    found: dict[str, dict[str, Any]] = {}
    for score, model, provider in await _latest_scores(session, batch, canonicals, reference=True):
        level = model.reference_tier or "C"
        key = (verdict.LEVELS.index(level) if level in verdict.LEVELS else 9, score.tier != "full")
        current = found.get(score.canonical_model)
        if current is not None and current["_rank"] <= key:
            continue
        found[score.canonical_model] = {
            "_rank": key,
            "source": "stored",
            "score_id": score.id,
            "batch_id": score.batch_id,
            "label": f"{provider.name} / {model.alias}",
            "tier": level,
            "suite_tier": score.tier,
            "created_at": score.created_at.isoformat() if score.created_at else None,
            "protocol": ((score.scores_json or {}).get("fingerprint") or {}).get("protocol"),
            "observations": stored_observations(score),
            "cache_suspect": _cache_suspect(stored_observations(score)),
            "rates": stored_rates(score),
            "reasoning_effort": (score.perf_json or {}).get("reasoning_effort") or "",
        }
    for value in found.values():
        value.pop("_rank")
    return found


async def cross_rates(
    session: AsyncSession, batch: Batch, channels: list[dict[str, Any]], canonical: str, me: int
) -> list[dict[str, stats.Rates]]:
    """D 级交叉对比：同一标准模型的其他通道（本批次的和库里的），每个通道一份通过率。"""
    others = {
        c["provider_model_id"]: channel_rates(c)
        for c in channels
        if c["canonical_model"] == canonical and c["provider_model_id"] != me
    }
    for score, _, _ in await _latest_scores(session, batch, {canonical}, reference=False):
        if score.provider_model_id != me and score.provider_model_id not in others:
            others[score.provider_model_id] = stored_rates(score)
    return [r for r in others.values() if r]


async def judge(
    session: AsyncSession,
    batch: Batch,
    channels: list[dict[str, Any]],
    baselines: dict[str, dict[str, Any]],
) -> None:
    """给每个非参照通道算真伪结论，放在 channel["verdict"]；参照自身和无从比较的为 None。"""
    for channel in channels:
        channel["verdict"] = None
        if channel["is_reference"]:
            continue
        mine = channel_rates(channel)
        truncation = (channel.get("long_context") or {}).get("truncation")
        baseline = baselines.get(channel["canonical_model"])
        if baseline is not None:
            channel["verdict"] = verdict.decide(
                target_rates=mine,
                baseline_rates=baseline["rates"],
                level=baseline["tier"] if baseline["tier"] in verdict.LEVELS else "C",
                baseline_label=baseline["label"],
                fingerprint=channel.get("fingerprint"),
                truncation=truncation,
                baseline_cache=bool(baseline.get("cache_suspect")),
            )
            mine_effort, theirs = channel["reasoning_effort"], baseline.get("reasoning_effort", "")
            if channel["verdict"] and mine_effort != theirs:
                channel["verdict"]["evidence"].append(
                    f"思考强度不一致（当前{mine_effort or '默认'}，"
                    f"参照{theirs or '默认'}），分数差距可能来自强度不同"
                )
            continue
        others = await cross_rates(
            session, batch, channels, channel["canonical_model"], channel["provider_model_id"]
        )
        if len(others) < 2:
            continue
        pooled = {c: verdict.pool([o[c] for o in others if o.get(c)]) for c in CATEGORIES}
        channel["verdict"] = verdict.decide(
            target_rates=mine,
            baseline_rates={c: r for c, r in pooled.items() if r},
            level="D",
            baseline_label=f"同模型其他 {len(others)} 个通道的平均",
            fingerprint=channel.get("fingerprint"),
            truncation=truncation,
        )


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
        "solve_p50_ms": perf.get("solve_p50_ms"),
        "error_rate": perf.get("error_rate"),
        "session_cache_rate": perf.get("session_cache_rate"),
        "reasoning_effort": channel.get("reasoning_effort") or "",
        "cost": cost,
        # 每道能力题平均花多少钱（含采样次数）
        "cost_per_item": round(cost / items, 6) if cost is not None and items else None,
    }


async def save_scores(
    session: AsyncSession,
    batch: Batch,
    channels: list[dict[str, Any]],
    baselines: dict[str, dict[str, Any]] | None = None,
) -> int:
    """批次结束后写入（或覆盖）每个通道的榜单成绩和真伪结论。返回写入的行数。

    channel 里的 _fingerprint（指纹观测）一并存下，以后这条成绩当作原厂基准时用来比对分词指纹。
    """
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
        if channel.get("_fingerprint"):
            scores["fingerprint"] = channel["_fingerprint"]
        row.scores_json = scores
        row.perf_json = perf_json(channel)
        result = channel.get("verdict")
        row.verdict = result["verdict"] if result else None
        row.evidence_json = result
        baseline = (baselines or {}).get(channel["canonical_model"])
        row.verdict_ref_id = (
            baseline.get("score_id") if result and baseline and result["level"] != "D" else None
        )
        written += 1
    await session.flush()
    # 本批次带的参照：结论指向它刚写入的那条成绩
    by_model = {r.provider_model_id: r for r in existing.values()}
    for row in await session.scalars(select(TextScore).where(TextScore.batch_id == batch.id)):
        by_model[row.provider_model_id] = row
    for channel in channels:
        baseline = (baselines or {}).get(channel["canonical_model"])
        row = by_model.get(channel["provider_model_id"])
        if row is None or not row.verdict or not baseline or baseline.get("source") != "batch":
            continue
        ref_row = by_model.get(baseline["provider_model_id"])
        row.verdict_ref_id = ref_row.id if ref_row else None
    await session.commit()
    return written


async def saved_verdicts(session: AsyncSession, batch_id: str) -> dict[int, dict[str, Any] | None]:
    rows = await session.scalars(select(TextScore).where(TextScore.batch_id == batch_id))
    return {row.provider_model_id: row.evidence_json for row in rows}


async def has_scores(session: AsyncSession, batch_id: str) -> bool:
    found = await session.scalar(
        select(TextScore.id).where(TextScore.batch_id == batch_id).limit(1)
    )
    return found is not None
