"""文本测评的建批次与报告。"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters.registry import protocol_info
from ..core.errors import AppError
from ..core.security import new_id
from ..models.orm import Batch, Provider, ProviderModel, TextJob, User
from . import calibrate, perf, scores
from .probes import code as code_probe
from .probes import fingerprint, get_probe
from .probes import long_context as long_probe
from .probes import svg as svg_probe
from .probes import tools as tools_probe
from .probes.base import request_to_json
from .suite import CALIBRATE_TIER, SuiteError, get_suite

TIER_ORDER = {"A": 0, "B": 1}


def canonical_of(model: ProviderModel) -> str:
    return (model.canonical_model or model.upstream_model).strip()


def _fail(message: str) -> AppError:
    return AppError("VALIDATION_ERROR", message, 422)


async def _text_models(session: AsyncSession) -> list[tuple[ProviderModel, Provider]]:
    rows = await session.execute(
        select(ProviderModel, Provider)
        .join(Provider, ProviderModel.provider_id == Provider.id)
        .where(ProviderModel.modality == "text")
        .order_by(ProviderModel.id)
    )
    return [(m, p) for m, p in rows.all()]


def _pick_reference(
    candidates: list[tuple[ProviderModel, Provider]],
) -> tuple[ProviderModel, Provider] | None:
    usable = [
        (m, p)
        for m, p in candidates
        if m.is_reference and m.enabled and p.enabled and m.reference_tier in TIER_ORDER
    ]
    if not usable:
        return None
    return min(usable, key=lambda mp: (TIER_ORDER[mp[0].reference_tier or "B"], mp[0].id))


async def list_targets(session: AsyncSession) -> list[dict[str, Any]]:
    """新建测评页：按标准模型分组列出文本模型，并标出每组会自动带上的参照。"""
    groups: dict[str, list[tuple[ProviderModel, Provider]]] = defaultdict(list)
    for model, provider in await _text_models(session):
        groups[canonical_of(model)].append((model, provider))
    result = []
    for canonical, members in sorted(groups.items()):
        reference = _pick_reference(members)
        result.append(
            {
                "canonical_model": canonical,
                "reference": None
                if reference is None
                else {
                    "provider_model_id": reference[0].id,
                    "label": f"{reference[1].name} / {reference[0].alias}",
                    "tier": reference[0].reference_tier,
                },
                "models": [
                    {
                        "id": m.id,
                        "alias": m.alias,
                        "upstream_model": m.upstream_model,
                        "provider_id": p.id,
                        "provider_name": p.name,
                        "protocol_label": protocol_info(p.protocol)["label"],
                        "enabled": m.enabled and p.enabled,
                        "is_reference": m.is_reference,
                        "reference_tier": m.reference_tier,
                        "price_input": m.price_input,
                        "price_output": m.price_output,
                    }
                    for m, p in members
                ],
            }
        )
    return result


# 费用预估里每次调用最多按这么多输出 token 算：代码题的 max_tokens 留了很大余量，按一半估会偏高很多
ESTIMATE_MAX_OUTPUT = 2000


def _estimate_tokens(request: dict[str, Any]) -> tuple[int, int]:
    """粗略估算：输入按字符数，输出按 max_tokens 的一半（不超过 ESTIMATE_MAX_OUTPUT）。只用于费用预估。"""
    text = request.get("system", "") + "".join(
        str(m.get("content") or "") for m in request.get("messages") or []
    )
    return len(text), min(int(request.get("max_tokens") or 0) // 2, ESTIMATE_MAX_OUTPUT)


async def create_text_batch(
    session: AsyncSession,
    user: User,
    *,
    name: str,
    model_ids: list[int],
    suite_id: str,
    tier: str,
) -> dict[str, Any]:
    if not model_ids:
        raise _fail("请至少选择一个代码生成模型")
    try:
        suite = get_suite(suite_id)
        selection = suite.select(tier)
    except SuiteError as exc:
        raise _fail(str(exc)) from exc
    if not selection:
        raise _fail(f"题库「{suite.name}」的 {tier} 档位没有可跑的题目")

    everything = await _text_models(session)
    by_id = {m.id: (m, p) for m, p in everything}
    channels: dict[int, tuple[ProviderModel, Provider, bool]] = {}
    for model_id in dict.fromkeys(model_ids):
        pair = by_id.get(model_id)
        if pair is None:
            raise _fail(f"模型 {model_id} 不存在或不是代码生成模型")
        model, provider = pair
        if not (model.enabled and provider.enabled):
            raise _fail(f"{provider.name} / {model.alias} 已停用")
        channels[model.id] = (model, provider, False)

    # 每个标准模型自动带上参照通道（已选中的也标记为参照）；校准批次只跑选中的通道
    canonicals = (
        set() if tier == CALIBRATE_TIER else {canonical_of(m) for m, _, _ in channels.values()}
    )
    for canonical in canonicals:
        reference = _pick_reference([mp for mp in everything if canonical_of(mp[0]) == canonical])
        if reference is not None:
            channels[reference[0].id] = (reference[0], reference[1], True)

    batch = Batch(
        id=new_id("tb"),
        name=name.strip() or f"模型测评 {suite.name}",
        created_by=user.id,
        status="running",
        modality="text",
        suite_id=suite.id,
        suite_version=suite.version,
        tier=tier,
    )
    session.add(batch)

    jobs: list[TextJob] = []
    cost = 0.0
    for model, provider, is_ref in channels.values():
        for item, samples in selection:
            probe = get_probe(item.category)
            request = probe.build(item, model)
            if request is None:
                continue
            payload = request_to_json(request)
            tokens_in, tokens_out = _estimate_tokens(payload)
            estimate_input = getattr(probe, "estimate_input_tokens", None)
            if estimate_input is not None:
                # 长上下文题的长文本发送时才生成，按目标长度估
                tokens_in = estimate_input(request)
            for sample_idx in range(samples):
                cost += (tokens_in * model.price_input + tokens_out * model.price_output) / 1e6
                jobs.append(
                    TextJob(
                        id=new_id("tj"),
                        batch_id=batch.id,
                        provider_id=provider.id,
                        provider_model_id=model.id,
                        is_reference=is_ref,
                        probe_id=item.probe_id,
                        category=item.category,
                        sample_idx=sample_idx,
                        request_json=payload,
                    )
                )
    batch.total_jobs = len(jobs)
    batch.stats_json = {"estimated_cost": round(cost, 4)}
    session.add_all(jobs)
    await session.commit()
    return {
        "batch_id": batch.id,
        "job_count": len(jobs),
        "channels": len(channels),
        "references": sum(1 for _, _, r in channels.values() if r),
        "estimated_cost": round(cost, 4),
        "suite_version": suite.version,
    }


# ---------------- 报告 ----------------


def _observation(job: TextJob) -> fingerprint.Observation:
    return fingerprint.Observation(
        probe_id=job.probe_id,
        sample_idx=job.sample_idx,
        ok=job.status == "succeeded",
        grade=job.grade_json or {},
        upstream_model=job.upstream_model,
    )


def _call_stat(job: TextJob) -> perf.CallStat:
    usage = job.usage_json or {}
    return perf.CallStat(
        ok=job.status == "succeeded",
        ttft_ms=job.ttft_ms,
        latency_ms=job.latency_ms,
        prompt_tokens=usage.get("prompt_tokens"),
        completion_tokens=usage.get("completion_tokens"),
        reasoning_tokens=usage.get("reasoning_tokens"),
        content_chars=len(job.content or ""),
        error_code=job.error_code if job.status == "failed" else None,
    )


def _long_row(job: TextJob, items: dict[str, dict[str, Any]]) -> dict[str, Any]:
    grade = job.grade_json or {}
    data = items.get(job.probe_id, {})
    ok = job.status == "succeeded"
    return {
        "probe_id": job.probe_id,
        # 调用失败的任务没有判分记录，长度和位置从题库里取
        "length": grade.get("length") or long_probe.length_label(data.get("length", 0)),
        "position": grade.get("position") or data.get("position") or "middle",
        "target": long_probe.request_target(job.request_json),
        "score": job.score if ok else None,
        "prompt_tokens": (job.usage_json or {}).get("prompt_tokens") if ok else None,
        "error_code": job.error_code if job.status == "failed" else None,
    }


def _suite_items(batch: Batch, category: str) -> dict[str, dict[str, Any]]:
    try:
        suite = get_suite(batch.suite_id or "")
    except SuiteError:
        return {}
    return {item.probe_id: item.data for item in suite.items.get(category, [])}


def _svg_gallery(batch: Batch, channels: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """SVG 画廊（鹈鹕测试）：按题分组，参照通道排在最前。"""
    entries = [
        {"key": str(c["provider_model_id"]), "jobs": [j for j in c["_rows"] if j.category == "svg"]}
        for c in sorted(channels, key=lambda c: not c["is_reference"])
    ]
    if not any(e["jobs"] for e in entries):
        return []
    try:
        items = get_suite(batch.suite_id or "").items.get("svg", [])
    except SuiteError:
        items = []
    return svg_probe.gallery(items, entries)


async def batch_report(session: AsyncSession, batch: Batch) -> dict[str, Any]:
    jobs = list(
        (
            await session.scalars(
                select(TextJob).where(TextJob.batch_id == batch.id).order_by(TextJob.created_at)
            )
        ).all()
    )
    model_ids = {j.provider_model_id for j in jobs}
    pairs = {
        m.id: (m, p)
        for m, p in (
            await session.execute(
                select(ProviderModel, Provider)
                .join(Provider, ProviderModel.provider_id == Provider.id)
                .where(ProviderModel.id.in_(model_ids))
            )
        ).all()
    }

    by_model: dict[int, list[TextJob]] = defaultdict(list)
    for job in jobs:
        by_model[job.provider_model_id].append(job)

    channels: list[dict[str, Any]] = []
    for model_id, rows in by_model.items():
        model, provider = pairs[model_id]
        counts: dict[str, int] = defaultdict(int)
        for job in rows:
            counts[job.status] += 1
        channels.append(
            {
                "provider_model_id": model_id,
                "provider_name": provider.name,
                "alias": model.alias,
                "upstream_model": model.upstream_model,
                "canonical_model": canonical_of(model),
                "protocol": provider.protocol,
                "protocol_label": protocol_info(provider.protocol)["label"],
                "is_reference": any(j.is_reference for j in rows),
                "reference_tier": model.reference_tier,
                "progress": {"total": len(rows), **counts},
                "perf": perf.summarize(
                    [_call_stat(j) for j in rows], model.price_input, model.price_output
                ),
                "_rows": rows,
                "_model": model,
            }
        )

    # 同一个标准模型内，目标通道和参照比较
    references = {c["canonical_model"]: c for c in channels if c["is_reference"]}
    long_items: dict[str, dict[str, Any]] | None = None
    for channel in channels:
        reference = references.get(channel["canonical_model"])
        compare_with = None if reference is None or reference is channel else reference
        fp_rows = [j for j in channel["_rows"] if j.category == "fingerprint"]
        if fp_rows:
            channel["fingerprint"] = fingerprint.compare(
                [_observation(j) for j in fp_rows],
                None
                if compare_with is None
                else [
                    _observation(j) for j in compare_with["_rows"] if j.category == "fingerprint"
                ],
                configured_model=channel["upstream_model"],
                same_protocol=compare_with is None
                or compare_with["protocol"] == channel["protocol"],
            )
        for category, summarize in (
            ("code", code_probe.summarize),
            ("tools", tools_probe.summarize),
        ):
            rows = [j for j in channel["_rows"] if j.category == category]
            if rows:
                channel[category] = summarize(
                    [
                        (j.probe_id, j.score if j.status == "succeeded" else None, j.grade_json)
                        for j in rows
                    ]
                )
        long_rows = [
            j
            for j in channel["_rows"]
            if j.category == "long_context" and j.status in ("succeeded", "failed")
        ]
        if long_rows:
            if long_items is None:
                long_items = _suite_items(batch, "long_context")
            channel["long_context"] = long_probe.summarize(
                [_long_row(j, long_items) for j in long_rows]
            )
        channel["compared_with"] = (
            None
            if compare_with is None
            else {
                "label": f"{compare_with['provider_name']} / {compare_with['alias']}",
                "tier": compare_with["reference_tier"],
            }
        )
        channel["usage_check"] = (
            perf.compare_usage(channel["perf"], compare_with["perf"]) if compare_with else None
        )

    svg_gallery = _svg_gallery(batch, channels)
    for channel in channels:
        channel.pop("_rows")
        channel.pop("_model")
    channels.sort(key=lambda c: (c["canonical_model"], not c["is_reference"], c["provider_name"]))

    # 能力分的置信区间随时可算；排名和配对比较要重抽样，批次结束后才算（进度页每 3 秒轮询一次）
    scores.add_intervals(channels)
    done = batch.status in scores.FINISHED
    for channel in channels:
        reference = references.get(channel["canonical_model"])
        channel["vs_reference"] = (
            scores.vs_reference(channel, reference)
            if done and reference is not None and reference is not channel
            else None
        )
    comparison = scores.comparison(channels) if done else None
    if done and not await scores.has_scores(session, batch.id):
        await scores.save_scores(session, batch, channels)

    finished = sum(1 for j in jobs if j.status in ("succeeded", "failed", "cancelled"))
    calibration = _calibration(jobs, channels) if batch.tier == CALIBRATE_TIER else None
    return {
        "id": batch.id,
        "name": batch.name,
        "status": batch.status,
        "suite_id": batch.suite_id,
        "suite_version": batch.suite_version,
        "tier": batch.tier,
        "created_at": batch.created_at.isoformat() if batch.created_at else None,
        "total_jobs": len(jobs),
        "finished_jobs": finished,
        "estimated_cost": (batch.stats_json or {}).get("estimated_cost"),
        "channels": channels,
        "calibration": calibration,
        "comparison": comparison,
        "svg_gallery": svg_gallery,
    }


def _calibration(jobs: list[TextJob], channels: list[dict[str, Any]]) -> dict[str, Any]:
    code_jobs = [j for j in jobs if j.category == "code"]
    meta: dict[str, dict[str, Any]] = {}
    for job in code_jobs:
        entry = meta.setdefault(job.probe_id, {})
        grade = job.grade_json or {}
        for key in ("type", "difficulty"):
            if grade.get(key) and not entry.get(key):
                entry[key] = grade[key]
    samples = [
        calibrate.Sample(
            probe_id=j.probe_id,
            channel=str(j.provider_model_id),
            score=j.score if j.status == "succeeded" else None,
        )
        for j in code_jobs
    ]
    return calibrate.analyze(
        samples,
        [
            {
                "key": str(c["provider_model_id"]),
                "label": f"{c['provider_name']} / {c['alias']}",
            }
            for c in channels
        ],
        meta,
    )
