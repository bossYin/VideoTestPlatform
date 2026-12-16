"""指纹探针（docs/11 · 11.5 第 1 类）：分词指纹、提示词注入、思考过程、缓存、模型名。

指纹不逐题判对错，而是提取特征、和参照逐项比较，证据最强。
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from ..adapters.base import ChatRequest, ChatResult
from ..suite import ProbeItem
from .base import ModelInfo, simple_request

CATEGORY = "fingerprint"
# 分词题只看 prompt_tokens，输出越短越省钱；Responses 协议要求至少 16
TOKENIZER_MAX_TOKENS = 16


class FingerprintProbe:
    category = CATEGORY

    def build(self, item: ProbeItem, model: ModelInfo) -> ChatRequest | None:
        kind = item.data.get("kind")
        if kind == "tokenizer":
            return simple_request(item, model, max_tokens=TOKENIZER_MAX_TOKENS, temperature=0)
        if kind == "reasoning":
            if not model.supports_reasoning:
                return None
            return simple_request(item, model, reasoning=True)
        if kind == "cache":
            return simple_request(item, model)
        raise ValueError(f"未知的指纹题类型：{kind}")

    def grade(self, item: ProbeItem, result: ChatResult) -> tuple[float | None, dict[str, Any]]:
        content = result.content.strip()
        return None, {
            "kind": item.data.get("kind"),
            "prompt_tokens": result.usage.prompt_tokens,
            "has_reasoning": bool(result.reasoning.strip()) or bool(result.usage.reasoning_tokens),
            "reasoning_tokens": result.usage.reasoning_tokens,
            "content_hash": hashlib.sha256(content.encode()).hexdigest()[:16] if content else None,
        }


# ---------------- 和参照比较 ----------------


@dataclass
class Observation:
    """一个通道在一道题上的一次回答（来自 text_jobs）。"""

    probe_id: str
    sample_idx: int
    ok: bool
    grade: dict[str, Any] = field(default_factory=dict)
    upstream_model: str | None = None


def _tokens_by_probe(obs: Iterable[Observation]) -> dict[str, int | None]:
    result: dict[str, int | None] = {}
    for o in obs:
        if o.ok and o.grade.get("kind") == "tokenizer" and o.probe_id not in result:
            result[o.probe_id] = o.grade.get("prompt_tokens")
    return result


def compare_tokenizer(
    target: list[Observation], reference: list[Observation] | None, same_protocol: bool = True
) -> dict[str, Any]:
    mine = _tokens_by_probe(target)
    if not mine:
        return {"status": "unknown", "note": "没有成功的分词题回答", "items": []}
    if any(v is None for v in mine.values()):
        return {
            "status": "unknown",
            "note": "上游没有返回 prompt_tokens，无法比对分词",
            "items": [{"probe_id": k, "target": v} for k, v in sorted(mine.items())],
        }
    if reference is None:
        return {
            "status": "no_reference",
            "note": "没有参照，只记录本通道的分词结果",
            "items": [{"probe_id": k, "target": v} for k, v in sorted(mine.items())],
        }

    theirs = _tokens_by_probe(reference)
    common = sorted(k for k in mine if theirs.get(k) is not None)
    if not common:
        return {"status": "unknown", "note": "参照没有可用的分词数据", "items": []}

    items = []
    for key in common:
        a, b = mine[key], theirs[key]
        assert a is not None and b is not None
        items.append({"probe_id": key, "target": a, "reference": b, "diff": a - b})
    diffs = {item["diff"] for item in items}

    if diffs == {0}:
        return {"status": "match", "note": "各段输入的 token 数与参照完全一致", "items": items}
    if len(diffs) == 1:
        offset = diffs.pop()
        note = f"每段都比参照多 {offset} 个 token，疑似被注入了系统提示词"
        if offset < 0:
            note = f"每段都比参照少 {-offset} 个 token，可能是计费口径不同"
        if not same_protocol:
            note += "；两边协议不同，固定差值也可能来自协议本身的开销"
        return {"status": "offset", "offset": offset, "note": note, "items": items}
    return {
        "status": "mismatch",
        "note": "各段差值不固定，分词器与参照不同，疑似换成了别家模型",
        "items": items,
    }


def _reasoning_seen(obs: Iterable[Observation]) -> bool | None:
    seen = [
        o.grade.get("has_reasoning") for o in obs if o.ok and o.grade.get("kind") == "reasoning"
    ]
    if not seen:
        return None
    return any(seen)


def compare_reasoning(
    target: list[Observation], reference: list[Observation] | None
) -> dict[str, Any]:
    mine = _reasoning_seen(target)
    if mine is None:
        return {"status": "skipped", "note": "该模型未标记支持思考，或思考题没有成功回答"}
    theirs = _reasoning_seen(reference) if reference is not None else None
    if theirs and not mine:
        return {
            "status": "stripped",
            "target": False,
            "reference": True,
            "note": "参照返回了思考过程，本通道没有，疑似去掉了思考或换成了非思考模型",
        }
    note = "返回了思考过程" if mine else "没有返回思考过程"
    return {"status": "ok", "target": mine, "reference": theirs, "note": note}


def check_cache(target: list[Observation]) -> dict[str, Any]:
    by_probe: dict[str, list[str | None]] = {}
    for o in target:
        if o.ok and o.grade.get("kind") == "cache":
            by_probe.setdefault(o.probe_id, []).append(o.grade.get("content_hash"))
    groups = [hashes for hashes in by_probe.values() if len(hashes) >= 2]
    if not groups:
        return {"status": "unknown", "note": "开放题成功采样不足 2 次"}
    suspicious = [hashes for hashes in groups if len(set(hashes)) == 1 and hashes[0]]
    if suspicious:
        return {
            "status": "suspect",
            "note": f"同一道开放题以 temperature=1 采样 {len(suspicious[0])} 次，回答完全相同，疑似返回缓存",
        }
    return {"status": "ok", "note": "多次采样的回答各不相同"}


def check_model_name(target: list[Observation], configured: str) -> dict[str, Any]:
    names = sorted({o.upstream_model for o in target if o.ok and o.upstream_model})
    if not names:
        return {"status": "unknown", "returned": [], "note": "上游没有返回模型名"}
    if names == [configured]:
        return {"status": "ok", "returned": names, "note": "返回的模型名与配置一致"}
    return {
        "status": "different",
        "returned": names,
        "note": "返回的模型名与配置不同（很多中转会改写这个字段，只做提示）",
    }


SEVERITY = {"mismatch": 3, "stripped": 3, "offset": 2, "suspect": 2, "different": 1}


def compare(
    target: list[Observation],
    reference: list[Observation] | None,
    *,
    configured_model: str,
    same_protocol: bool = True,
) -> dict[str, Any]:
    """一个目标通道的指纹报告。reference 为 None 表示没有参照（D 级或参照自身）。"""
    report = {
        "tokenizer": compare_tokenizer(target, reference, same_protocol),
        "reasoning": compare_reasoning(target, reference),
        "cache": check_cache(target),
        "model_name": check_model_name(target, configured_model),
    }
    worst = max((SEVERITY.get(part["status"], 0) for part in report.values()), default=0)
    report["level"] = {3: "bad", 2: "warn", 1: "info"}.get(worst, "ok")
    return report
